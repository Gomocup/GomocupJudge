import argparse
import base64
import hashlib
import logging
from logging.handlers import RotatingFileHandler
import os
import platform
import shutil
import socket
import time
import zipfile

from ai_match import ai_match
from engine_selector import detect_cpu_isa, select_executable
from utility import *


def _summarize_wire_msg(msg):
    """Redact huge base64 payloads so client debug logs never bloat to gigabytes."""
    if not msg:
        return ""
    low = msg.lower()
    if low.startswith("engine send "):
        parts = msg.split(" ", 3)
        b64_len = len(parts[3]) if len(parts) >= 4 else len(msg)
        return f"engine send <redacted {b64_len} base64 chars>"
    if low.startswith("match finished "):
        parts = msg.split(" ")
        res = parts[4] if len(parts) > 4 else "?"
        endby = parts[5] if len(parts) > 5 else "?"
        psq_len = len(parts[2]) if len(parts) > 2 else 0
        msg_len = len(parts[3]) if len(parts) > 3 else 0
        return f"match finished <psq:{psq_len}b64> <msg:{msg_len}b64> result={res} endby={endby}"
    if len(msg) > 400:
        return f"{msg[:200]}... <truncated {len(msg)} chars>"
    return msg


class client(object):
    def __init__(self, host, port, working_dir, debug, special_rule, blacklist):
        self.host = host
        self.port = port
        self.working_dir = working_dir
        self.debug = bool(debug)
        self.special_rule = special_rule
        self.blacklist = blacklist
        self._buf_bytes = bytearray()
        self._logger = None

        self.client_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.client_socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.client_socket.connect((self.host, self.port))

        self.engine_dir = os.path.join(self.working_dir, "engine")
        self.match_dir = os.path.join(self.working_dir, "match")
        self.folder_dir = os.path.join(self.match_dir, "folder")
        os.makedirs(self.engine_dir, exist_ok=True)
        os.makedirs(self.match_dir, exist_ok=True)
        os.makedirs(self.folder_dir, exist_ok=True)

        self.engine = []
        for fname in os.listdir(self.engine_dir):
            if fname.lower().endswith(".zip") or fname.lower().endswith(".exe"):
                self.engine.append((fname, self.md5(os.path.join(self.engine_dir, fname))))
        self.is_os_64bit = platform.machine().endswith("64")
        self.supported_isa = detect_cpu_isa()

        self.settings = {
            "real_time_pos": 0,
            "real_time_message": 0,
            "send": self.send,
            "recv": self.recv,
        }
        self.display_info()

    def close(self):
        try:
            self.client_socket.close()
        except Exception:
            pass

    def display_info(self):
        print("System is " + ("64" if self.is_os_64bit else "32") + "bit", flush=True)
        isa_str = ", ".join(sorted(self.supported_isa)) if self.supported_isa else "generic only"
        print("Supported CPU ISA: " + isa_str, flush=True)
        for engine in self.engine:
            print(engine[0], engine[1], flush=True)

    def md5(self, fname):
        hash_md5 = hashlib.md5()
        with open(fname, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                hash_md5.update(chunk)
        return hash_md5.hexdigest()

    def debug_log(self, log):
        if not self.debug:
            return
        if self._logger is None:
            logger_name = f"gomocup_client_{os.path.abspath(self.working_dir)}"
            logger = logging.getLogger(logger_name)
            logger.setLevel(logging.INFO)
            logger.propagate = False
            if not logger.handlers:
                handler = RotatingFileHandler(
                    os.path.join(self.working_dir, "log.txt"),
                    maxBytes=10 * 1024 * 1024,
                    backupCount=3,
                    encoding="utf-8",
                )
                handler.setFormatter(logging.Formatter("[%(asctime)s] %(message)s"))
                logger.addHandler(handler)
            self._logger = logger
        self._logger.info(log.rstrip("\r\n"))

    def send(self, msg):
        msg = msg.replace("\r", "").replace("\n", "")
        if self.debug:
            self.debug_log("send: " + _summarize_wire_msg(msg))
        self.client_socket.sendall((msg + "\n").encode("utf-8"))

    def recv(self, size=65536):
        """Read one complete UTF-8 line safely without split-character decode errors or EOF spin."""
        while True:
            nl_idx = self._buf_bytes.find(b"\n")
            if nl_idx != -1:
                raw_line = bytes(self._buf_bytes[:nl_idx])
                del self._buf_bytes[: nl_idx + 1]
                line = raw_line.decode("utf-8", errors="replace").rstrip("\r")
                if self.debug:
                    self.debug_log("recv: " + _summarize_wire_msg(line))
                return line

            chunk = self.client_socket.recv(max(4096, min(size, 4 * 1024 * 1024)))
            if not chunk:
                raise ConnectionResetError("Server closed connection")
            self._buf_bytes.extend(chunk)

    def _extract_engine_atomic(self, fname, md5_hash):
        target_dir = os.path.join(self.match_dir, md5_hash)
        folder_dir = os.path.join(self.folder_dir, md5_hash)
        os.makedirs(folder_dir, exist_ok=True)
        if os.path.isdir(target_dir) and os.listdir(target_dir):
            return

        src_path = os.path.join(self.engine_dir, fname)
        tmp_dir = f"{target_dir}.tmp_{os.getpid()}_{int(time.time() * 1000)}"
        os.makedirs(tmp_dir, exist_ok=True)
        try:
            if fname.lower().endswith(".zip"):
                with zipfile.ZipFile(src_path, "r") as zip_ref:
                    zip_ref.extractall(tmp_dir)
            else:
                shutil.copy2(src_path, tmp_dir)
            try:
                os.replace(tmp_dir, target_dir)
            except OSError:
                # Another local client finished extracting the exact same md5 concurrently
                if os.path.isdir(target_dir) and os.listdir(target_dir):
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                else:
                    shutil.rmtree(target_dir, ignore_errors=True)
                    shutil.move(tmp_dir, target_dir)
        except Exception:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            raise

    def listen(self):
        while True:
            buf = self.recv(1024 * 1024)
            low = buf.lower()
            if low == "end":
                print("Server signaled tournament end.", flush=True)
                return True
            elif low.startswith("blacklist"):
                self.send("blacklist " + self.blacklist)
            elif low.startswith("engine exist"):
                md5 = buf.strip().split()[-1]
                exist = any(engine[1] == md5 for engine in self.engine)
                self.send("yes" if exist else "no")
            elif low.startswith("engine send"):
                parts = buf.strip().split(" ")
                base64fname, base64engine = parts[-2], parts[-1]
                fname = os.path.basename(base64.b64decode(base64fname.encode()).decode("utf-8"))
                engine_bytes = base64.b64decode(base64engine.encode())
                dst = os.path.join(self.engine_dir, fname)
                tmp_dst = f"{dst}.tmp_{os.getpid()}"
                with open(tmp_dst, "wb") as f:
                    f.write(engine_bytes)
                os.replace(tmp_dst, dst)
                self.engine.append((fname, self.md5(dst)))
                self.send("received")
            elif low.startswith("match new"):
                parts = buf.strip().split(" ")[2:]
                md5_1 = parts[0]
                md5_2 = parts[1]
                timeout_turn = int(parts[2])
                timeout_match = int(parts[3])
                rule = int(parts[4])
                tolerance = int(parts[5])
                opening = parts[6]
                board_size = int(parts[7])
                max_memory = int(parts[8])
                game_type = int(parts[9]) if len(parts) >= 10 else 3
                self.send("ok")

                for engine in self.engine:
                    if engine[1] == md5_1 or engine[1] == md5_2:
                        self._extract_engine_atomic(engine[0], engine[1])

                def get_cmd_protocol(md5):
                    match_dir = os.path.join(self.match_dir, md5)
                    exe_path, protocol, sel_info = select_executable(
                        match_dir,
                        rule,
                        board_size,
                        self.is_os_64bit,
                        supported_isa=self.supported_isa,
                    )
                    if not exe_path:
                        raise FileNotFoundError(
                            sel_info["error"] or "No executable found in engine directory"
                        )
                    return exe_path.replace("\\", "/"), protocol

                cmd_1, protocol_1 = get_cmd_protocol(md5_1)
                cmd_2, protocol_2 = get_cmd_protocol(md5_2)

                print(cmd_1, protocol_1, flush=True)
                print(cmd_2, protocol_2, flush=True)

                game = ai_match(
                    board_size=board_size,
                    opening=str_to_pos(opening),
                    cmd_1=cmd_1,
                    cmd_2=cmd_2,
                    protocol_1=protocol_1,
                    protocol_2=protocol_2,
                    timeout_turn_1=timeout_turn,
                    timeout_turn_2=timeout_turn,
                    timeout_match_1=timeout_match,
                    timeout_match_2=timeout_match,
                    max_memory_1=max_memory,
                    max_memory_2=max_memory,
                    game_type=game_type,
                    rule=rule,
                    folder_1=os.path.join(self.folder_dir, md5_1),
                    folder_2=os.path.join(self.folder_dir, md5_2),
                    working_dir_1=os.path.join(self.match_dir, md5_1),
                    working_dir_2=os.path.join(self.match_dir, md5_2),
                    tolerance=tolerance,
                    settings=self.settings,
                    special_rule=self.special_rule,
                )
                msg, psq, result, endby = game.play()
                print(result, endby, flush=True)

                self.send(
                    "match finished "
                    + base64.b64encode(psq_to_psq(psq, board_size).encode())
                    .decode()
                    .replace("\n", "")
                    .replace("\r", "")
                    + " "
                    + base64.b64encode(msg.encode())
                    .decode()
                    .replace("\n", "")
                    .replace("\r", "")
                    + " "
                    + str(result)
                    + " "
                    + str(endby)
                )
                self.recv(64)  # ok / received

            elif low.startswith("set real_time_pos"):
                self.settings["real_time_pos"] = int(buf.strip().split()[-1])
                self.send("ok")
            elif low.startswith("set real_time_message"):
                self.settings["real_time_message"] = int(buf.strip().split()[-1])
                self.send("ok")
            elif low.startswith("pause"):
                self.send("ok")
            elif low.startswith("continue"):
                self.send("ok")
            elif low.startswith("terminate"):
                self.send("ok")
            else:
                self.send("unknown command")


def main():
    parser = argparse.ArgumentParser(description="GomocupJudge Client")
    parser.add_argument("--host", dest="host", action="store", required=True)
    parser.add_argument("--port", dest="port", action="store", required=True)
    parser.add_argument("--dir", dest="working_dir", action="store", required=True)
    parser.add_argument("--debug", dest="debug", action="store_true", default=False)
    parser.add_argument("--rule", dest="special_rule", action="store", default="")
    parser.add_argument("--blacklist", dest="blacklist", action="store", default="None")
    parser.add_argument(
        "--no-reconnect",
        action="store_true",
        help="Exit immediately on disconnect instead of automatically reconnecting",
    )

    args = parser.parse_args()
    backoff = 2.0
    while True:
        cli = None
        try:
            cli = client(
                host=args.host,
                port=int(args.port),
                working_dir=args.working_dir,
                debug=args.debug,
                special_rule=args.special_rule,
                blacklist=args.blacklist,
            )
            backoff = 2.0
            ended_cleanly = cli.listen()
            if ended_cleanly or args.no_reconnect:
                break
        except (ConnectionResetError, ConnectionRefusedError, BrokenPipeError, OSError) as exc:
            print(f"Connection lost ({exc}).", flush=True)
            if args.no_reconnect:
                break
            print(f"Reconnecting in {backoff:.1f}s...", flush=True)
            time.sleep(backoff)
            backoff = min(30.0, backoff * 1.5)
        except KeyboardInterrupt:
            print("\nClient stopped by user.", flush=True)
            break
        finally:
            if cli is not None:
                cli.close()


if __name__ == "__main__":
    main()
