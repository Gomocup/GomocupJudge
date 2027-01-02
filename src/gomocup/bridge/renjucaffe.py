"""Renju Caffe HTTP bridge for Gomocup Unlimited (Swap2) tournaments.

Modernized, stdlib-only successor to the legacy ``wrapper21/client.py`` script.
Connects any Gomocup pipe-protocol engine (``pbrain-*``) to Renju Caffe's bot
HTTP API (``get_games_bot/`` and ``submit_move_bot/``).
"""

import argparse
import json
import os
import platform
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from queue import Empty, Queue
from threading import Thread

from gomocup.judge.sandbox import hidden_window_popen_kwargs


def _normalize_host(host):
    h = (host or "").strip()
    if not h:
        raise ValueError("host must not be empty")
    if not h.startswith(("http://", "https://")):
        h = "https://" + h
    if not h.endswith("/"):
        h += "/"
    return h


def _split_command(ai_cmd):
    if os.path.isfile(ai_cmd):
        return [ai_cmd]
    return shlex.split(ai_cmd, posix=(platform.system() != "Windows"))


def _resolve_cwd(ai_cmd, explicit_cwd=None):
    if explicit_cwd:
        return explicit_cwd
    if os.path.isfile(ai_cmd):
        return os.path.dirname(os.path.abspath(ai_cmd)) or "."
    parts = _split_command(ai_cmd)
    if parts and os.path.isfile(parts[0]):
        return os.path.dirname(os.path.abspath(parts[0])) or "."
    return "."


def parse_engine_action(line):
    """Parse an engine stdout line into a Renju Caffe action string, or None for info lines."""
    msg = (line or "").strip()
    if not msg:
        return None
    upper = msg.upper()
    for prefix in ("MESSAGE", "DEBUG", "SUGGEST", "UNKNOWN", "OK"):
        if upper.startswith(prefix):
            return None
    if upper.startswith("ERROR"):
        raise RuntimeError(f"Engine reported fatal error: {msg}")

    low = msg.lower()
    if low == "swap":
        return "swap"

    coords = []
    for token in low.split():
        if "," not in token:
            return None
        parts = token.split(",")
        if len(parts) != 2:
            return None
        try:
            x = int(parts[0].strip())
            y = int(parts[1].strip())
        except ValueError:
            return None
        if x < 0 or y < 0 or x > 25 or y > 99:
            raise ValueError(f"Engine move out of range: {token}")
        coords.append(chr(ord("a") + x) + str(y + 1))

    if not coords:
        return None
    return ",".join(coords)


class RenjuCaffeEngine:
    """Manages a single pipe-protocol engine process for one Renju Caffe game."""

    def __init__(
        self,
        ai_cmd,
        moves,
        can_do,
        time_left_ms,
        board_size=15,
        rule=1,
        timeout_turn_ms=5400000,
        timeout_match_ms=5400000,
        max_memory=0,
        cwd=None,
    ):
        self.ai_cmd = ai_cmd
        self.board_size = int(board_size)
        self.boarded = False
        self.cwd = _resolve_cwd(ai_cmd, cwd)
        popen_cmd = _split_command(ai_cmd)
        popen_kwargs = hidden_window_popen_kwargs()

        self.process = subprocess.Popen(
            popen_cmd,
            shell=False,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            bufsize=1,
            close_fds="posix" in sys.builtin_module_names,
            cwd=self.cwd,
            **popen_kwargs,
        )

        self.queue = Queue()

        def _reader(out, q):
            try:
                for raw in iter(out.readline, b""):
                    q.put(raw.decode("utf-8", errors="replace"))
            finally:
                try:
                    out.close()
                except Exception:
                    pass

        self._reader_thread = Thread(target=_reader, args=(self.process.stdout, self.queue), daemon=True)
        self._reader_thread.start()

        self.write(f"START {self.board_size}\n")
        self.write(f"INFO timeout_turn {int(timeout_turn_ms)}\n")
        self.write(f"INFO timeout_match {int(timeout_match_ms)}\n")
        self.write(f"INFO max_memory {int(max_memory)}\n")
        self.write("INFO game_type 1\n")
        self.write(f"INFO rule {int(rule)}\n")
        self.write(f"INFO folder {self.cwd}\n")
        self.write(f"INFO time_left {max(0, int(time_left_ms))}\n")
        self._send_position(moves, can_do, initial=True)

    def _send_position(self, moves, can_do, initial=False):
        can_do = can_do or []
        if "move-3" in can_do or "swap" in can_do:
            self.write("SWAP2BOARD\n")
            for m in moves:
                self.write(f"{int(m[0])},{int(m[1])}\n")
            self.write("DONE\n")
        elif not initial and self.boarded and moves:
            last = moves[-1]
            self.write(f"TURN {int(last[0])},{int(last[1])}\n")
        else:
            self.write("BOARD\n")
            total = len(moves)
            for idx, m in enumerate(moves):
                # 1 = own stone, 2 = opponent stone
                stone_owner = 1 + (total - idx) % 2
                self.write(f"{int(m[0])},{int(m[1])},{stone_owner}\n")
            self.boarded = True
            self.write("DONE\n")

    def move(self, moves, can_do, time_left_ms):
        self.write(f"INFO time_left {max(0, int(time_left_ms))}\n")
        self._send_position(moves, can_do, initial=False)

    def write(self, msg):
        if self.process.poll() is not None:
            raise RuntimeError(f"Engine exited unexpectedly (code {self.process.returncode})")
        self.process.stdin.write(msg.encode("utf-8"))
        self.process.stdin.flush()

    def wait_action(self, timeout_sec=None):
        """Block until the engine outputs a move/swap action or crashes/times out."""
        deadline = (time.monotonic() + timeout_sec) if timeout_sec else None
        exit_seen_at = None
        while True:
            try:
                line = self.queue.get(timeout=0.1)
            except Empty:
                if self.process.poll() is not None:
                    if exit_seen_at is None:
                        exit_seen_at = time.monotonic()
                    elif time.monotonic() - exit_seen_at >= 0.2:
                        raise RuntimeError(f"Engine exited unexpectedly (code {self.process.returncode})")
                if deadline is not None and time.monotonic() > deadline:
                    raise TimeoutError("Timed out waiting for engine move")
                continue

            stripped = line.strip()
            action = parse_engine_action(stripped)
            if action is None:
                if stripped:
                    print(f"[engine] {stripped}", flush=True)
                continue
            return action

    def stop(self):
        try:
            if self.process.poll() is None:
                self.write("END\n")
                self.process.wait(timeout=1.5)
        except Exception:
            pass
        if self.process.poll() is None:
            try:
                import psutil

                parent = psutil.Process(self.process.pid)
                for child in parent.children(recursive=True):
                    try:
                        child.kill()
                    except Exception:
                        pass
                parent.kill()
            except Exception:
                try:
                    self.process.kill()
                except Exception:
                    pass
            try:
                self.process.wait(timeout=2.0)
            except Exception:
                pass


class RenjuCaffeBridge:
    """Polls Renju Caffe bot API and drives local pipe-protocol engine instances."""

    def __init__(
        self,
        host,
        name,
        key,
        ai,
        board_size=15,
        rule=1,
        timeout_turn_ms=5400000,
        timeout_match_ms=5400000,
        max_memory=0,
        cwd=None,
        poll_interval=0.25,
        http_timeout=15.0,
    ):
        self.host = _normalize_host(host)
        self.name = str(name).strip()
        self.key = str(key).strip()
        self.ai = ai
        self.board_size = int(board_size)
        self.rule = int(rule)
        self.timeout_turn_ms = int(timeout_turn_ms)
        self.timeout_match_ms = int(timeout_match_ms)
        self.max_memory = int(max_memory)
        self.cwd = cwd
        self.poll_interval = max(0.05, float(poll_interval))
        self.http_timeout = max(2.0, float(http_timeout))
        self.engines = {}  # game_id -> RenjuCaffeEngine

    def _http_post_form(self, endpoint, fields):
        url = self.host + endpoint.lstrip("/")
        body = urllib.parse.urlencode(fields).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": "gomocup-renjucaffe-bridge/1.0",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.http_timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")

    def _get_games(self):
        backoff = 1.0
        while True:
            try:
                raw = self._http_post_form("get_games_bot/", {"bot_key": self.key})
                data = json.loads(raw)
                return data if isinstance(data, dict) else {}
            except (KeyboardInterrupt, SystemExit):
                raise
            except Exception as exc:
                print(f"[renjucaffe] get_games_bot failed ({exc}); retrying in {backoff:.1f}s...", flush=True)
                time.sleep(backoff)
                backoff = min(15.0, backoff * 1.7)

    def _submit_move(self, game_id, action):
        backoff = 1.0
        while True:
            try:
                resp_text = self._http_post_form(
                    "submit_move_bot/",
                    {"bot_key": self.key, "game_id": game_id, "action": action},
                )
                print(f"[renjucaffe] game={game_id} action={action} -> {resp_text.strip()}", flush=True)
                return resp_text
            except (KeyboardInterrupt, SystemExit):
                raise
            except Exception as exc:
                print(f"[renjucaffe] submit_move_bot failed ({exc}); retrying in {backoff:.1f}s...", flush=True)
                time.sleep(backoff)
                backoff = min(15.0, backoff * 1.7)

    @staticmethod
    def _is_my_turn(username, game_data):
        p1 = game_data.get("player_1", {}) or {}
        p2 = game_data.get("player_2", {}) or {}
        swapped = bool(game_data.get("swapped"))
        moves = game_data.get("moves") or []
        is_black = (username == p1.get("username") and not swapped) or (
            username == p2.get("username") and swapped
        )
        expected_parity = 0 if is_black else 1
        return (len(moves) % 2) == expected_parity

    @staticmethod
    def _my_time_left_ms(username, game_data):
        p1 = game_data.get("player_1", {}) or {}
        p2 = game_data.get("player_2", {}) or {}
        if username == p1.get("username"):
            sec = p1.get("time_turn_left", 0)
        else:
            sec = p2.get("time_turn_left", 0)
        return max(0, int(float(sec or 0) * 1000))

    def step_once(self):
        games = self._get_games()

        # Clean up finished games
        for gid in list(self.engines.keys()):
            if gid not in games:
                print(f"[renjucaffe] game={gid} finished; stopping engine.", flush=True)
                self.engines.pop(gid).stop()

        for gid, g in games.items():
            if not isinstance(g, dict):
                continue
            if not self._is_my_turn(self.name, g):
                continue

            moves = g.get("moves") or []
            can_do = g.get("can_do") or []
            time_left_ms = self._my_time_left_ms(self.name, g)

            eng = self.engines.get(gid)
            if eng is None:
                print(f"[renjucaffe] starting engine for game={gid} (moves={len(moves)}, can_do={can_do})", flush=True)
                eng = RenjuCaffeEngine(
                    ai_cmd=self.ai,
                    moves=moves,
                    can_do=can_do,
                    time_left_ms=time_left_ms,
                    board_size=self.board_size,
                    rule=self.rule,
                    timeout_turn_ms=self.timeout_turn_ms,
                    timeout_match_ms=self.timeout_match_ms,
                    max_memory=self.max_memory,
                    cwd=self.cwd,
                )
                self.engines[gid] = eng
            else:
                eng.move(moves, can_do, time_left_ms)

            action = eng.wait_action()
            self._submit_move(gid, action)

    def stop_all(self):
        for gid in list(self.engines.keys()):
            try:
                self.engines.pop(gid).stop()
            except Exception:
                pass

    def run_forever(self):
        print(
            f"[renjucaffe] connected bridge ready: host={self.host} bot={self.name} ai={self.ai} "
            f"(board={self.board_size}, rule={self.rule})",
            flush=True,
        )
        try:
            while True:
                try:
                    self.step_once()
                except (KeyboardInterrupt, SystemExit):
                    raise
                except Exception as exc:
                    print(f"[renjucaffe] error in game loop: {exc}; resetting active engines...", flush=True)
                    self.stop_all()
                    time.sleep(2.0)
                time.sleep(self.poll_interval)
        finally:
            self.stop_all()


def build_parser(parser=None):
    if parser is None:
        parser = argparse.ArgumentParser(description="Connect a Gomocup pipe-protocol AI to Renju Caffe (Unlimited).")
    parser.add_argument("--host", required=True, help="Renju Caffe API base URL (e.g. https://games.renjucaffe.com/)")
    parser.add_argument("--name", required=True, help="Bot username on Renju Caffe")
    parser.add_argument("--key", default=os.environ.get("RENJUCAFFE_BOT_KEY", ""), help="Bot API key (or set RENJUCAFFE_BOT_KEY)")
    parser.add_argument("--ai", required=True, help="Path or command line of the pipe-protocol AI executable")
    parser.add_argument("--board-size", type=int, default=15, help="Board size (default: 15)")
    parser.add_argument("--rule", type=int, default=1, help="Gomocup rule bitmask (default: 1 = Standard)")
    parser.add_argument("--timeout-turn", type=int, default=5400000, help="INFO timeout_turn in ms (default: 5400000)")
    parser.add_argument("--timeout-match", type=int, default=5400000, help="INFO timeout_match in ms (default: 5400000)")
    parser.add_argument("--max-memory", type=int, default=0, help="INFO max_memory in bytes (default: 0 = unlimited)")
    parser.add_argument("--cwd", default=None, help="Working directory for the engine process (default: exe directory)")
    parser.add_argument("--poll-interval", type=float, default=0.25, help="Seconds between API polls (default: 0.25)")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if not args.key:
        print("Error: --key (or RENJUCAFFE_BOT_KEY environment variable) is required.", file=sys.stderr)
        return 2
    bridge = RenjuCaffeBridge(
        host=args.host,
        name=args.name,
        key=args.key,
        ai=args.ai,
        board_size=args.board_size,
        rule=args.rule,
        timeout_turn_ms=args.timeout_turn,
        timeout_match_ms=args.timeout_match,
        max_memory=args.max_memory,
        cwd=args.cwd,
        poll_interval=args.poll_interval,
    )
    try:
        bridge.run_forever()
    except KeyboardInterrupt:
        print("\n[renjucaffe] stopped by user.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
