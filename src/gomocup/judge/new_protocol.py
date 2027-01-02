import subprocess, shlex
import psutil
import copy
import os
import time
import sys
from gomocup.judge.sandbox import check_process_violations, hidden_window_popen_kwargs
from gomocup.protocol.utility import get_dir_size, pos_to_str, psq_to_psq, str_to_pos
from queue import Queue, Empty
from threading import Thread


class new_protocol(object):
    def __init__(
        self,
        cmd,
        board,
        timeout_turn=30 * 1000,
        timeout_match=180 * 1000,
        max_memory=1024 * 1024 * 1024,
        game_type=1,
        rule=0,
        folder="./",
        working_dir="./",
        tolerance=1000,
        enforce_sandbox=False,
        max_folder_bytes=70 * 1024 * 1024,
    ):
        self.cmd = cmd
        self.board = copy.deepcopy(board)
        self.timeout_turn = timeout_turn
        self.timeout_match = timeout_match
        self.max_memory = max_memory
        self.game_type = game_type
        self.rule = rule
        self.folder = folder
        self.working_dir = working_dir
        self.tolerance = tolerance
        self.enforce_sandbox = enforce_sandbox
        self.max_folder_bytes = max_folder_bytes
        self.violations = []
        self.timeused = 0
        self.endl = "\r\n"

        self.vms_memory = 0

        self.color = 1
        self.piece = {}
        for i in range(len(board)):
            for j in range(len(board[i])):
                if board[i][j][0] != 0:
                    self.piece[board[i][j][0]] = (i, j)

        popen_kwargs = hidden_window_popen_kwargs()
        popen_cmd = [cmd] if os.path.isfile(cmd) else shlex.split(cmd)
        self.process = subprocess.Popen(
            popen_cmd,
            shell=False,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            close_fds="posix" in sys.builtin_module_names,
            cwd=self.working_dir,
            **popen_kwargs,
        )

        def enqueue_output(out, queue):
            for line in iter(out.readline, b""):
                queue.put(line.decode(errors="ignore"))
            out.close()

        self.queue = Queue()
        queuethread = Thread(
            target=enqueue_output, args=(self.process.stdout, self.queue)
        )
        queuethread.daemon = True  # thread dies with the program
        queuethread.start()

        self.pp = psutil.Process(self.process.pid)
        self.write_to_process("START " + str(len(self.board)) + self.endl)
        self.write_to_process("INFO timeout_turn " + str(self.timeout_turn) + self.endl)
        self.write_to_process(
            "INFO timeout_match " + str(self.timeout_match) + self.endl
        )
        self.write_to_process("INFO max_memory " + str(self.max_memory) + self.endl)
        self.write_to_process("INFO game_type " + str(self.game_type) + self.endl)
        self.write_to_process("INFO rule " + str(self.rule) + self.endl)
        self.write_to_process("INFO folder " + str(self.folder) + self.endl)

        self.suspend()

    def init_board(self, board):
        self.board = copy.deepcopy(board)
        self.piece = {}
        for i in range(len(board)):
            for j in range(len(board[i])):
                if board[i][j][0] != 0:
                    self.piece[board[i][j][0]] = (i, j)

    def write_to_process(self, msg):
        if self.process.poll() is not None:
            raise RuntimeError(f"Engine exited unexpectedly (code {self.process.returncode})")
        try:
            self.process.stdin.write(msg.encode())
            self.process.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise RuntimeError(f"Engine pipe closed: {exc}")

    def suspend(self):
        try:
            self.pp.suspend()
        except:
            pass

    def resume(self):
        try:
            self.pp.resume()
        except:
            pass

    def update_vms(self):
        try:
            m = 0
            ds = list(self.pp.children(recursive=True))
            ds = ds + [self.pp]
            for d in ds:
                try:
                    m += d.memory_full_info().uss
                except:
                    pass
            self.vms_memory = max(self.vms_memory, m)
        except:
            pass

    def wait(self, special_rule=""):
        self.resume()

        msg = ""
        x, y = -1, -1
        timeout_sec = (
            self.tolerance
            + min((self.timeout_match - self.timeused), self.timeout_turn)
        ) / 1000.0
        start = time.monotonic()
        exit_detected_at = None
        while True:
            try:
                buf = self.queue.get_nowait()
            except Empty:
                if self.process.poll() is not None:
                    if exit_detected_at is None:
                        exit_detected_at = time.monotonic()
                    elif time.monotonic() - exit_detected_at >= 0.2:
                        raise RuntimeError(
                            f"Engine exited unexpectedly (code {self.process.returncode})"
                        )
                if time.monotonic() - start > timeout_sec:
                    break
                time.sleep(0.01)
            else:
                # print('<===', buf)
                # sys.stdout.flush()
                stripped = buf.strip()
                lower = stripped.lower()
                if lower.startswith("message"):
                    msg += buf
                elif lower.startswith("error"):
                    raise RuntimeError(f"Engine error: {stripped}")
                else:
                    try:
                        if special_rule == "swap2":
                            if buf.lower().startswith("swap"):
                                x = -1
                                y = []
                            else:
                                x = -1
                                y = []
                                buf = buf.split()
                                for xy in buf:
                                    xi, yi = xy.split(",")
                                    xi, yi = int(xi), int(yi)
                                    y += [(xi, yi)]
                                assert len(y) > 0
                        else:
                            x, y = buf.split(",")
                            x, y = int(x), int(y)
                        break
                    except:
                        pass
        end = time.monotonic()
        self.timeused += int(max(0, end - start - 0.01) * 1000)
        if end - start >= timeout_sec:
            raise RuntimeError("TLE")

        self.update_vms()
        found_violations = check_process_violations(self.process.pid)
        if found_violations:
            for item in found_violations:
                if item not in self.violations:
                    self.violations.append(item)
            if self.enforce_sandbox:
                raise RuntimeError("Sandbox violation: " + "; ".join(found_violations))
        self.suspend()

        if self.vms_memory > self.max_memory and self.max_memory != 0:
            raise RuntimeError("MLE")
        if self.max_folder_bytes and get_dir_size(self.folder) > self.max_folder_bytes:
            raise RuntimeError("FLE")

        if special_rule == "":
            self.piece[len(self.piece) + 1] = (x, y)
            if x >= 0 and x < len(self.board) and y >= 0 and y < len(self.board[0]):
                self.board[x][y] = (len(self.piece), self.color)
            else:
                raise RuntimeError("Invalid Move")
        return msg, x, y

    def turn(self, x, y):
        self.piece[len(self.piece) + 1] = (x, y)
        self.board[x][y] = (len(self.piece), 3 - self.color)

        self.write_to_process(
            "INFO time_left " + str(self.timeout_match - self.timeused) + self.endl
        )
        self.write_to_process("TURN " + str(x) + "," + str(y) + self.endl)

        return self.wait()

    def start(self):
        self.write_to_process(
            "INFO time_left " + str(self.timeout_match - self.timeused) + self.endl
        )
        self.write_to_process("BOARD" + self.endl)
        for i in range(1, len(self.piece) + 1):
            self.process.stdin.write(
                (
                    str(self.piece[i][0])
                    + ","
                    + str(self.piece[i][1])
                    + ","
                    + str(self.board[self.piece[i][0]][self.piece[i][1]][1])
                    + self.endl
                ).encode()
            )
        self.write_to_process("DONE" + self.endl)

        return self.wait()

    def swap2board(self):
        self.write_to_process(
            "INFO time_left " + str(self.timeout_match - self.timeused) + self.endl
        )
        self.write_to_process("SWAP2BOARD" + self.endl)
        for i in range(1, len(self.piece) + 1):
            self.process.stdin.write(
                (
                    str(self.piece[i][0]) + "," + str(self.piece[i][1]) + self.endl
                ).encode()
            )
        self.write_to_process("DONE" + self.endl)

        return self.wait(special_rule="swap2")

    def clean(self):
        self.resume()
        try:
            if self.process.poll() is None:
                self.write_to_process("END" + self.endl)
                time.sleep(0.5)
        except Exception:
            pass
        if self.process.poll() is None:
            try:
                for pp in self.pp.children(recursive=True):
                    try:
                        pp.kill()
                    except Exception:
                        pass
            except Exception:
                pass
            try:
                self.pp.kill()
            except Exception:
                pass
            try:
                self.process.wait(timeout=2)
            except Exception:
                pass


def main():
    engine = new_protocol(
        cmd="C:/Kai/git/GomocupJudge/engine/pbrain-yixin15.exe",
        board=[[(0, 0) for i in range(20)] for j in range(20)],
        timeout_turn=1000,
        timeout_match=100000,
        max_memory=350 * 1024 * 1024,
        game_type=1,
        rule=0,
        folder="C:/Kai/git/GomocupJudge/tmp",
        working_dir="C:/Kai/git/GomocupJudge/engine",
        tolerance=1000,
    )

    msg, x, y = engine.start()

    print(msg, x, y)

    engine.clean()


if __name__ == "__main__":
    main()
