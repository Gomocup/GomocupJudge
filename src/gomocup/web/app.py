"""Pure-Python HTTP dashboard and visual launcher for GomocupJudge.

Serves a self-contained single-page web UI using only the Python standard library
plus `gomocup` helpers (`psutil` for CPU affinity and process cleanup):
- Live tournament viewer (orthodox yellow wooden Gomoku board with A.. / 1.. coords
  and 1-based move numbers on stones)
- Standings & crosstable (live in embedded mode, archived `_table.html` in viewer/studio)
- Paginated Replay browser (fast even on 15,000+ .psq game archives)
- Visual Server configurator & launcher (replaces hand-editing .txt configs)
- Visual Multi-Client launcher with CPU affinity & ISA display
"""

from collections import deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlparse

from gomocup.judge.engine_selector import ISA_RANK, detect_cpu_isa
from gomocup.judge.launcher import (
    _terminate_tree,
    apply_cpu_affinity,
    assign_cpu_affinities,
    get_available_cores,
    parse_core_list,
)

SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
PSQ_NAME_4_RE = re.compile(r"^(\d+)_(\d+)_(\d+)_(\d+)\.psq$", re.I)
PSQ_NAME_3_RE = re.compile(r"^(\d+)_(\d+)_(\d+)\.psq$", re.I)
RULE_LABELS = {
    0: "Freestyle",
    1: "Standard",
    4: "Renju",
    8: "Caro (no blocked-5)",
    9: "Caro",
}

_DASHBOARD_HTML_PATH = os.path.join(os.path.dirname(__file__), "dashboard.html")


def _safe_basename(name):
    if not name or "/" in name or "\\" in name or ".." in name:
        return None
    base = os.path.basename(name.strip())
    if not base or not SAFE_NAME_RE.match(base):
        return None
    return base


def _safe_config_stem(name):
    stem = (name or "").strip()
    if stem.lower().endswith(".txt"):
        stem = stem[:-4]
    if not stem or not SAFE_NAME_RE.match(stem):
        raise ValueError(
            "Config name may only contain letters, digits, '.', '_', and '-'."
        )
    return stem


def _is_within(child_path, parent_dir):
    try:
        parent = os.path.realpath(parent_dir)
        child = os.path.realpath(child_path)
        return os.path.commonpath([parent, child]) == parent
    except Exception:
        return False


def _parse_psq_filename(fn):
    """Parse (round, p1, p2, result_or_none) from either 4-part or 3-part PSQ filenames."""
    m4 = PSQ_NAME_4_RE.match(fn)
    if m4:
        return int(m4.group(1)), int(m4.group(2)), int(m4.group(3)), int(m4.group(4))
    m3 = PSQ_NAME_3_RE.match(fn)
    if m3:
        return int(m3.group(1)), int(m3.group(2)), int(m3.group(3)), None
    return 0, 0, 0, None


def parse_psq_moves(psq_text, default_board_size=15):
    """Parse a Gomocup .psq game record into board size, moves, players, and result."""
    board_size = default_board_size
    moves = []
    players = []
    result_line = ""
    result_code = None
    if not psq_text:
        return {
            "board_size": board_size,
            "moves": moves,
            "players": players,
            "result_line": result_line,
            "result": result_code,
        }

    lines = [ln.strip() for ln in psq_text.splitlines() if ln.strip()]
    idx = 0
    if lines and lines[0].lower().startswith("piskvork"):
        m = re.search(r"(\d+)\s*x\s*(\d+)", lines[0], re.I)
        if m:
            board_size = int(m.group(1))
        idx = 1

    for line in lines[idx:]:
        m_move = re.match(r"^(\d+)\s*,\s*(\d+)(?:\s*,\s*(-?\d+))?$", line)
        if m_move:
            x = int(m_move.group(1)) - 1
            y = int(m_move.group(2)) - 1
            tms = int(m_move.group(3)) if m_move.group(3) is not None else 0
            if 0 <= x < board_size and 0 <= y < board_size:
                moves.append({"n": len(moves) + 1, "x": x, "y": y, "time_ms": tms})
            continue
        m_res = re.match(r"^([012]),(.*)$", line)
        if m_res:
            result_line = line
            result_code = int(m_res.group(1))
            continue
        if line.lower().endswith(".zip") or line.lower().endswith(".exe"):
            players.append(line)

    return {
        "board_size": board_size,
        "moves": moves,
        "players": players,
        "result_line": result_line,
        "result": result_code,
    }


def read_kv_config(path):
    """Read a GomocupJudge key=value .txt config file."""
    cfg = {}
    if not os.path.isfile(path):
        return cfg
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip()
    return cfg


def list_server_assets(server_dir):
    """Scan server/ for engines, openings, configs, and remote upload profiles."""
    if not server_dir or not os.path.isdir(server_dir):
        return {
            "server_dir": server_dir or "",
            "engines": [],
            "openings": [],
            "tournaments": [],
            "remotes": [],
            "results": [],
        }

    def _list_dir(sub, exts):
        d = os.path.join(server_dir, sub)
        if not os.path.isdir(d):
            return []
        return [
            fn for fn in sorted(os.listdir(d)) if any(fn.lower().endswith(e) for e in exts)
        ]

    def _strip_txt(items):
        return [x[:-4] if x.lower().endswith(".txt") else x for x in items]

    result_root = os.path.join(server_dir, "result")
    results = []
    if os.path.isdir(result_root):
        for fn in sorted(os.listdir(result_root)):
            if fn == "tmp":
                continue
            if os.path.isdir(os.path.join(result_root, fn)):
                results.append(fn)

    return {
        "server_dir": os.path.abspath(server_dir),
        "engines": _list_dir("engine", (".zip", ".exe")),
        "openings": _strip_txt(_list_dir("opening", (".txt",))),
        "tournaments": _strip_txt(_list_dir("tournament", (".txt",))),
        "remotes": _strip_txt(_list_dir("remote", (".txt",))),
        "results": results,
    }


def save_tournament_config(server_dir, payload):
    """Validate and write `server/tournament/<name>.txt` safely."""
    if not server_dir:
        raise ValueError("Server directory is not configured.")
    stem = _safe_config_stem(payload.get("config_name") or payload.get("name"))
    tur_name = _safe_config_stem(payload.get("name") or stem)
    engines = payload.get("engines") or []
    if isinstance(engines, str):
        engines = [e.strip() for e in re.split(r"[\s,]+", engines) if e.strip()]
    if len(engines) < 2:
        raise ValueError("Please select at least 2 engines.")
    safe_engines = []
    for e in engines:
        b = _safe_basename(e)
        if not b:
            raise ValueError(f"Invalid engine filename: {e!r}")
        safe_engines.append(b)

    ratings = payload.get("engine_ratings") or []
    if isinstance(ratings, str):
        ratings = [r.strip() for r in re.split(r"[\s,]+", ratings) if r.strip()]
    if ratings and len(ratings) == len(safe_engines):
        rating_ints = [str(int(r)) for r in ratings]
    else:
        rating_ints = ["0"] * len(safe_engines)

    board = int(payload.get("board", 15))
    if board not in (15, 20):
        raise ValueError("Board size must be 15 or 20.")
    rule = int(payload.get("rule", 0))
    if rule not in (0, 1, 4, 8, 9):
        raise ValueError("Rule must be one of 0, 1, 4, 8, 9.")

    opening = _safe_config_stem(payload.get("opening") or f"openings_{board}")
    is_tour = 1 if int(payload.get("tournament", 1)) else 0
    time_turn = int(payload.get("time_turn", 30000))
    time_match = int(payload.get("time_match", 180000))
    tolerance = int(payload.get("tolerance", 1000))
    memory = int(payload.get("memory", 1024 * 1024 * 1024))
    real_time_pos = 1 if payload.get("real_time_pos", True) else 0
    real_time_message = 1 if payload.get("real_time_message", False) else 0
    remote = (payload.get("remote") or "").strip()
    if remote:
        remote = _safe_config_stem(remote)

    tdir = os.path.join(server_dir, "tournament")
    os.makedirs(tdir, exist_ok=True)
    out_path = os.path.join(tdir, f"{stem}.txt")
    if not _is_within(out_path, tdir):
        raise ValueError("Invalid configuration path.")

    lines = [
        f"name = {tur_name}",
        f"board = {board}",
        f"rule = {rule}",
        f"opening = {opening}",
        f"engines = {' '.join(safe_engines)}",
        f"engine_ratings = {' '.join(rating_ints)}",
        f"tournament = {is_tour}",
        f"time_turn = {time_turn}",
        f"time_match = {time_match}",
        f"tolerance = {tolerance}",
        f"memory = {memory}",
        f"real_time_pos = {real_time_pos}",
        f"real_time_message = {real_time_message}",
        f"remote = {remote}",
    ]
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return {"config_name": stem, "path": out_path}


class _GameArchiveCache:
    """TTL-cached directory index and per-file metadata cache for large PSQ archives."""

    def __init__(self, dir_ttl=3.0):
        self.dir_ttl = dir_ttl
        self._lock = threading.Lock()
        self._dir_cache = {}  # result_dir -> (ts, [(fn, rnd, p1, p2, res), ...])
        self._meta_cache = {}  # full_path -> (mtime, summary_dict)

    def list_index(self, result_dir):
        if not result_dir or not os.path.isdir(result_dir):
            return []
        now = time.time()
        with self._lock:
            cached = self._dir_cache.get(result_dir)
            if cached and (now - cached[0]) < self.dir_ttl:
                return cached[1]
        items = []
        try:
            with os.scandir(result_dir) as it:
                for entry in it:
                    if entry.is_file() and entry.name.lower().endswith(".psq"):
                        rnd, p1, p2, res = _parse_psq_filename(entry.name)
                        items.append((entry.name, rnd, p1, p2, res))
        except Exception:
            return []
        # Newest/highest round first, numeric order so round 10 precedes round 9
        items.sort(key=lambda t: (t[1], t[2], t[3], t[0]), reverse=True)
        with self._lock:
            self._dir_cache[result_dir] = (now, items)
        return items

    def read_meta(self, result_dir, entry_tuple, default_board_size=15):
        fn, rnd, p1, p2, fn_res = entry_tuple
        full = os.path.join(result_dir, fn)
        try:
            mtime = os.path.getmtime(full)
        except OSError:
            return None
        with self._lock:
            cached = self._meta_cache.get(full)
            if cached and cached[0] == mtime:
                return cached[1]
        try:
            with open(full, "r", encoding="utf-8", errors="ignore") as f:
                text = f.read()
        except Exception:
            return None
        parsed = parse_psq_moves(text, default_board_size=default_board_size)
        summary = {
            "file": fn,
            "round": rnd,
            "player1_idx": p1,
            "player2_idx": p2,
            "result": fn_res if fn_res is not None else parsed["result"],
            "players": parsed["players"],
            "move_count": len(parsed["moves"]),
            "board_size": parsed["board_size"],
        }
        with self._lock:
            # Keep memory bounded for very large archives
            if len(self._meta_cache) > 40000:
                self._meta_cache.clear()
            self._meta_cache[full] = (mtime, summary)
        return summary


def _scan_live_tmp_games(server_dir, tur_name=None, board_size=15, max_age_sec=1800):
    games = []
    if not server_dir:
        return games
    tmp_dir = os.path.join(server_dir, "result", "tmp")
    if not os.path.isdir(tmp_dir):
        return games
    now = time.time()
    try:
        entries = list(os.scandir(tmp_dir))
    except Exception:
        return games
    for entry in sorted(entries, key=lambda e: e.name):
        if not entry.is_file() or not entry.name.lower().endswith(".psq"):
            continue
        if tur_name and tur_name not in entry.name:
            continue
        try:
            stat = entry.stat()
            if max_age_sec is not None and (now - stat.st_mtime) > max_age_sec:
                continue
            with open(entry.path, "r", encoding="utf-8", errors="ignore") as f:
                text = f.read()
        except Exception:
            continue
        parsed = parse_psq_moves(text, default_board_size=board_size)
        games.append(
            {
                "id": entry.name,
                "file": entry.name,
                "player1": parsed["players"][0] if len(parsed["players"]) >= 1 else "Player 1",
                "player2": parsed["players"][1] if len(parsed["players"]) >= 2 else "Player 2",
                "board_size": parsed["board_size"],
                "moves": parsed["moves"],
                "move_count": len(parsed["moves"]),
            }
        )
    return games


class _LogBuffer:
    def __init__(self, max_lines=200):
        self._lines = deque(maxlen=max_lines)
        self._lock = threading.Lock()

    def append(self, line):
        with self._lock:
            self._lines.append(line.rstrip("\r\n"))

    def clear(self):
        with self._lock:
            self._lines.clear()

    def get(self):
        with self._lock:
            return list(self._lines)


class StudioProcessManager:
    """Manages child server.py and client.py processes launched from the Web UI."""

    def __init__(self, server_dir=None, client_script=None):
        self.server_dir = os.path.abspath(server_dir) if server_dir else os.path.abspath("server")
        self.client_script = (
            os.path.abspath(client_script)
            if client_script
            else os.path.abspath(os.path.join("client", "client.py"))
        )
        self._lock = threading.Lock()
        self.server_proc = None
        self.server_info = None
        self.server_log = _LogBuffer()
        self.client_procs = []
        self.client_info = []
        self.client_log = _LogBuffer()

    def _pipe_reader(self, stream, buf, prefix=""):
        try:
            for line in iter(stream.readline, ""):
                if not line:
                    break
                buf.append(f"{prefix}{line}")
        except Exception:
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass

    def start_server(self, config_name, port, no_web=True):
        with self._lock:
            if self.server_proc and self.server_proc.poll() is None:
                raise RuntimeError("Server is already running. Stop it first.")
            stem = _safe_config_stem(config_name)
            script = os.path.join(self.server_dir, "server.py")
            if not os.path.isfile(script):
                raise FileNotFoundError(f"server.py not found at {script}")
            cfg_path = os.path.join(self.server_dir, "tournament", f"{stem}.txt")
            if not os.path.isfile(cfg_path):
                raise FileNotFoundError(f"Tournament config not found: {cfg_path}")
            cmd = [sys.executable, "-u", "server.py", stem, str(int(port))]
            if no_web:
                cmd.append("--no-web")
            self.server_log.clear()
            self.server_log.append(f"$ {' '.join(cmd)}")
            proc = subprocess.Popen(
                cmd,
                cwd=self.server_dir,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                bufsize=1,
            )
            self.server_proc = proc
            cfg = read_kv_config(cfg_path)
            self.server_info = {
                "config_name": stem,
                "tur_name": cfg.get("name", stem),
                "port": int(port),
                "board_size": int(cfg.get("board", 15)),
                "rule": int(cfg.get("rule", 0)),
                "pid": proc.pid,
                "started_at": time.time(),
            }
            threading.Thread(
                target=self._pipe_reader,
                args=(proc.stdout, self.server_log),
                daemon=True,
            ).start()
            return dict(self.server_info)

    def stop_server(self):
        with self._lock:
            if self.server_proc is not None:
                _terminate_tree(self.server_proc)
                self.server_proc = None
            self.server_info = None
            self.server_log.append("[STOPPED]")

    def start_clients(
        self,
        host="127.0.0.1",
        port=50007,
        count=1,
        base_dir=None,
        affinity_mode="auto",
        cores_spec="",
        cores_per_client=1,
        allow_oversubscribe=False,
        debug=False,
        rule="",
        blacklist="",
    ):
        with self._lock:
            alive = [p for p in self.client_procs if p.poll() is None]
            if alive:
                raise RuntimeError("Clients are already running. Stop them first.")
            if not os.path.isfile(self.client_script):
                raise FileNotFoundError(f"client.py not found at {self.client_script}")
            count = int(count)
            port = int(port)
            cores = parse_core_list(cores_spec) if (cores_spec or "").strip() else None
            affinities = assign_cpu_affinities(
                count=count,
                cores=cores,
                cores_per_client=int(cores_per_client),
                affinity_mode=affinity_mode,
                allow_oversubscribe=bool(allow_oversubscribe),
            )
            script_dir = os.path.dirname(self.client_script)
            root_dir = (
                os.path.abspath(base_dir)
                if base_dir
                else os.path.join(script_dir, "clients")
            )
            self.client_procs = []
            self.client_info = []
            self.client_log.clear()
            for i in range(count):
                work_dir = root_dir if count == 1 else os.path.join(root_dir, f"client_{i}")
                os.makedirs(work_dir, exist_ok=True)
                cmd = [
                    sys.executable,
                    "-u",
                    self.client_script,
                    "--host",
                    str(host),
                    "--port",
                    str(port),
                    "--dir",
                    work_dir,
                ]
                if debug:
                    cmd.append("--debug")
                if rule:
                    cmd.extend(["--rule", rule])
                if blacklist:
                    cmd.extend(["--blacklist", blacklist])
                proc = subprocess.Popen(
                    cmd,
                    cwd=script_dir,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    universal_newlines=True,
                    bufsize=1,
                )
                cpus = affinities[i]
                applied = apply_cpu_affinity(proc.pid, cpus) if cpus else False
                self.client_procs.append(proc)
                self.client_info.append(
                    {
                        "index": i,
                        "pid": proc.pid,
                        "host": host,
                        "port": port,
                        "dir": work_dir,
                        "cores": cpus,
                        "affinity_applied": applied,
                    }
                )
                self.client_log.append(
                    f"[C{i}] started pid={proc.pid} cores={cpus or 'unrestricted'} -> {host}:{port}"
                )
                threading.Thread(
                    target=self._pipe_reader,
                    args=(proc.stdout, self.client_log, f"[C{i}] "),
                    daemon=True,
                ).start()
                if i < count - 1:
                    time.sleep(0.15)
            return list(self.client_info)

    def stop_clients(self):
        with self._lock:
            for proc in self.client_procs:
                _terminate_tree(proc)
            self.client_procs = []
            self.client_info = []
            self.client_log.append("[STOPPED]")

    def stop_all(self):
        self.stop_clients()
        self.stop_server()

    def status(self):
        with self._lock:
            srv_running = self.server_proc is not None and self.server_proc.poll() is None
            srv_rc = None if self.server_proc is None else self.server_proc.poll()
            clients_state = []
            for info, proc in zip(self.client_info, self.client_procs):
                rc = proc.poll()
                item = dict(info)
                item["running"] = rc is None
                item["returncode"] = rc
                clients_state.append(item)
            return {
                "server": {
                    "running": srv_running,
                    "returncode": srv_rc,
                    "info": dict(self.server_info) if self.server_info else None,
                    "log": self.server_log.get(),
                },
                "clients": {
                    "running": any(c["running"] for c in clients_state),
                    "items": clients_state,
                    "log": self.client_log.get(),
                },
            }


_ARCHIVED_TABLE_CSS = """<style>
html, body { margin: 0; padding: 0; overflow: hidden; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif; font-size: 12px; color: #0f172a; background: #fff; }
table.result { border-collapse: collapse; border: 1px solid #cbd5e1; margin: 0; }
table.result th { background: #f1f5f9; color: #334155; font-size: 11px; font-weight: 700; padding: 4px 5px; border: 1px solid #cbd5e1; white-space: nowrap; }
table.result td { padding: 3px 5px; border: 1px solid #e2e8f0; text-align: center; vertical-align: middle; white-space: nowrap; font-variant-numeric: tabular-nums; }
table.result td.win { background: #bae6fd; color: #0c4a6e; font-weight: 600; }
table.result td.loss { background: #fef08a; color: #713f12; font-weight: 600; }
table.result td.draw { background: #bbf7d0; color: #14532d; font-weight: 600; }
table.result td.dash { background: #f1f5f9; color: #94a3b8; }
table.result td.unplayed { background: #f8fafc; color: #cbd5e1; }
table.result name, table.result NAME { font-weight: 700; color: #15803d; }
table.result num, table.result NUM { font-weight: 600; color: #334155; }
table.result .score-main { display: block; line-height: 1.15; }
table.result .score-draw { display: block; font-size: 10px; line-height: 1.05; opacity: 0.78; font-weight: 600; }
table.result tfoot td { background: #f8fafc; color: #64748b; font-size: 11px; text-align: left; padding: 5px 8px; }
</style>"""


def _inject_table_css(html_text):
    # Remove broken relative piskvork.css link and inject self-contained styling
    cleaned = re.sub(
        r'<link[^>]+href=["\']?piskvork\.css["\']?[^>]*>',
        "",
        html_text,
        flags=re.I,
    )
    if re.search(r"</head>", cleaned, re.I):
        return re.sub(r"</head>", _ARCHIVED_TABLE_CSS + "\n</head>", cleaned, count=1, flags=re.I)
    return _ARCHIVED_TABLE_CSS + "\n" + cleaned


def _make_handler(dashboard):
    class DashboardHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _send_json(self, data, status=HTTPStatus.OK):
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, html_text, status=HTTPStatus.OK):
            raw = html_text.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json_body(self):
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0 or length > 2 * 1024 * 1024:
                return {}
            body = self.rfile.read(length).decode("utf-8")
            return json.loads(body)

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path in ("/", "/index.html"):
                with open(_DASHBOARD_HTML_PATH, "r", encoding="utf-8") as f:
                    self._send_html(f.read())
                return

            if path == "/api/state":
                tur_override = (qs.get("tournament") or [None])[0]
                self._send_json(dashboard.get_state(tur_override=tur_override))
                return

            if path == "/api/games":
                tur_override = (qs.get("tournament") or [None])[0]
                page = int((qs.get("page") or ["1"])[0] or 1)
                page_size = int((qs.get("page_size") or ["50"])[0] or 50)
                round_filter = (qs.get("round") or [""])[0].strip()
                result_filter = (qs.get("result") or [""])[0].strip()
                player_filter = (qs.get("player") or [""])[0].strip()
                self._send_json(
                    dashboard.get_games_page(
                        tur_override=tur_override,
                        page=page,
                        page_size=page_size,
                        round_filter=round_filter,
                        result_filter=result_filter,
                        player_filter=player_filter,
                    )
                )
                return

            if path == "/api/standings/table":
                tur_override = (qs.get("tournament") or [None])[0]
                html_table = dashboard.get_archived_table_html(tur_override=tur_override)
                if html_table is None:
                    self._send_html(
                        "<!doctype html><html><body style='font-family:sans-serif;color:#64748b;padding:16px;'>No _table.html available for this tournament.</body></html>",
                        HTTPStatus.NOT_FOUND,
                    )
                    return
                self._send_html(html_table)
                return

            if path == "/api/game":
                kind = (qs.get("kind") or ["finished"])[0]
                fname = _safe_basename((qs.get("file") or [""])[0])
                tur_override = (qs.get("tournament") or [None])[0]
                if not fname:
                    self._send_json({"error": "Invalid game filename."}, HTTPStatus.BAD_REQUEST)
                    return
                game = dashboard.get_game(kind=kind, filename=fname, tur_override=tur_override)
                if game is None:
                    self._send_json({"error": "Game not found."}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json(game)
                return

            if path == "/api/studio/assets":
                assets = list_server_assets(dashboard.server_dir)
                isa = sorted(
                    detect_cpu_isa(),
                    key=lambda x: ISA_RANK.get(x, 0),
                    reverse=True,
                )
                assets["cpu_cores"] = get_available_cores()
                assets["cpu_isa"] = isa
                assets["studio_enabled"] = dashboard.studio is not None
                assets["status"] = dashboard.studio.status() if dashboard.studio else None
                self._send_json(assets)
                return

            if path == "/api/studio/config":
                raw_name = (qs.get("name") or [""])[0]
                try:
                    stem = _safe_config_stem(raw_name)
                except ValueError as e:
                    self._send_json({"error": str(e)}, HTTPStatus.BAD_REQUEST)
                    return
                cfg_path = os.path.join(dashboard.server_dir, "tournament", f"{stem}.txt")
                if not os.path.isfile(cfg_path):
                    self._send_json({"error": "Config not found."}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json({"config_name": stem, "config": read_kv_config(cfg_path)})
                return

            self._send_json({"error": "Not found."}, HTTPStatus.NOT_FOUND)

        def do_POST(self):
            if dashboard.studio is None:
                self._send_json(
                    {
                        "error": "Process launcher is disabled in viewer-only mode. Run `gomocup ui` to configure and launch server/clients."
                    },
                    HTTPStatus.FORBIDDEN,
                )
                return
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json_body()
                if path == "/api/studio/config":
                    res = save_tournament_config(dashboard.server_dir, body)
                    self._send_json({"ok": True, **res})
                    return
                if path == "/api/studio/server/start":
                    info = dashboard.studio.start_server(
                        config_name=body.get("config_name", ""),
                        port=int(body.get("port", 50007)),
                        no_web=True,
                    )
                    self._send_json({"ok": True, "server": info})
                    return
                if path == "/api/studio/server/stop":
                    dashboard.studio.stop_server()
                    self._send_json({"ok": True})
                    return
                if path == "/api/studio/clients/start":
                    info = dashboard.studio.start_clients(
                        host=body.get("host", "127.0.0.1"),
                        port=int(body.get("port", 50007)),
                        count=int(body.get("count", 1)),
                        base_dir=body.get("base_dir") or None,
                        affinity_mode=body.get("affinity_mode", "auto"),
                        cores_spec=body.get("cores", ""),
                        cores_per_client=int(body.get("cores_per_client", 1)),
                        allow_oversubscribe=bool(body.get("allow_oversubscribe", False)),
                        debug=bool(body.get("debug", False)),
                        rule=body.get("rule", ""),
                        blacklist=body.get("blacklist", ""),
                    )
                    self._send_json({"ok": True, "clients": info})
                    return
                if path == "/api/studio/clients/stop":
                    dashboard.studio.stop_clients()
                    self._send_json({"ok": True})
                    return
                self._send_json({"error": "Not found."}, HTTPStatus.NOT_FOUND)
            except Exception as e:
                self._send_json({"error": str(e)}, HTTPStatus.BAD_REQUEST)

    return DashboardHandler


class WebDashboardServer:
    """Thread-safe embedded HTTP dashboard & optional studio launcher."""

    def __init__(
        self,
        host="127.0.0.1",
        port=8080,
        server_dir=None,
        state_provider=None,
        studio=None,
        port_fallback_tries=10,
    ):
        self.host = host
        self.requested_port = int(port)
        self.server_dir = os.path.abspath(server_dir) if server_dir else os.path.abspath("server")
        self.state_provider = state_provider
        self.studio = studio
        self.httpd = None
        self.port = None
        self._thread = None
        self._port_fallback_tries = port_fallback_tries
        self._cache = _GameArchiveCache(dir_ttl=3.0)

    def _active_tur_name(self, tur_override=None):
        if tur_override:
            return _safe_basename(tur_override)
        if self.studio and self.studio.server_info:
            return self.studio.server_info.get("tur_name")
        if self.state_provider is not None:
            snap = self.state_provider()
            return (snap.get("tournament") or {}).get("name")
        return None

    def get_state(self, tur_override=None):
        if self.state_provider is not None and not tur_override:
            snap = dict(self.state_provider())
            snap["mode"] = "embedded"
            snap["studio_enabled"] = self.studio is not None
            snap.setdefault("available_results", [])
            tname = (snap.get("tournament") or {}).get("name")
            rdir = os.path.join(self.server_dir, "result", tname) if tname else None
            snap["has_table_html"] = bool(rdir and os.path.isfile(os.path.join(rdir, "_table.html")))
            return snap

        tur_name = self._active_tur_name(tur_override)
        assets = list_server_assets(self.server_dir)
        if not tur_name and assets["results"]:
            tur_name = assets["results"][0]

        result_dir = os.path.join(self.server_dir, "result", tur_name) if tur_name else None
        index = self._cache.list_index(result_dir) if result_dir else []
        board_size = 15
        rule = 0
        if (
            self.studio
            and self.studio.server_info
            and self.studio.server_info.get("tur_name") == tur_name
        ):
            board_size = int(self.studio.server_info.get("board_size", 15))
            rule = int(self.studio.server_info.get("rule", 0))
        else:
            # Try reading matching tournament config if present
            cfg_path = os.path.join(self.server_dir, "tournament", f"{tur_name}.txt") if tur_name else ""
            if cfg_path and os.path.isfile(cfg_path):
                cfg = read_kv_config(cfg_path)
                try:
                    board_size = int(cfg.get("board", board_size))
                except ValueError:
                    pass
                try:
                    rule = int(cfg.get("rule", rule))
                except ValueError:
                    pass

        srv_running = bool(
            self.studio
            and self.studio.server_proc is not None
            and self.studio.server_proc.poll() is None
        )
        live_games = (
            _scan_live_tmp_games(
                self.server_dir,
                tur_name=tur_name,
                board_size=board_size,
                max_age_sec=None if srv_running else 1800,
            )
            if tur_name
            else []
        )
        has_table = bool(result_dir and os.path.isfile(os.path.join(result_dir, "_table.html")))
        return {
            "mode": "studio" if self.studio else "viewer",
            "studio_enabled": self.studio is not None,
            "tournament": {
                "name": tur_name or "(none)",
                "board_size": board_size,
                "rule": rule,
                "rule_label": RULE_LABELS.get(rule, str(rule)),
                "done_matches": len(index),
                "total_matches": 0,
            },
            "engines": [],
            "ratings": [],
            "lresult": [],
            "mresult": [],
            "has_table_html": has_table,
            "live_games": live_games,
            "clients": [],
            "available_results": assets["results"],
            "studio_status": self.studio.status() if self.studio else None,
        }

    def get_games_page(
        self,
        tur_override=None,
        page=1,
        page_size=50,
        round_filter="",
        result_filter="",
        player_filter="",
    ):
        page = max(1, int(page))
        page_size = max(10, min(200, int(page_size)))
        tur_name = self._active_tur_name(tur_override)
        assets = list_server_assets(self.server_dir)
        if not tur_name and assets["results"]:
            tur_name = assets["results"][0]
        if not tur_name:
            return {"tournament": "", "total": 0, "page": 1, "page_size": page_size, "total_pages": 1, "games": []}

        result_dir = os.path.join(self.server_dir, "result", tur_name)
        index = self._cache.list_index(result_dir)

        # Fast filename-only filtering first (O(N) string compare, no disk I/O)
        rnd_val = None
        if round_filter != "":
            try:
                rnd_val = int(round_filter)
            except ValueError:
                rnd_val = None
        res_val = None
        if result_filter != "":
            try:
                res_val = int(result_filter)
            except ValueError:
                res_val = None

        filtered = []
        for entry in index:
            if rnd_val is not None and entry[1] != rnd_val:
                continue
            if res_val is not None and entry[4] is not None and entry[4] != res_val:
                continue
            filtered.append(entry)

        p_query = player_filter.lower()
        if p_query or (res_val is not None and any(e[4] is None for e in filtered)):
            matched = []
            for entry in filtered:
                meta = self._cache.read_meta(result_dir, entry)
                if meta is None:
                    continue
                if res_val is not None and meta["result"] != res_val:
                    continue
                if p_query:
                    joined = " ".join(meta.get("players") or []).lower()
                    if p_query not in joined and p_query not in meta["file"].lower():
                        continue
                matched.append(meta)
            total = len(matched)
            total_pages = max(1, math.ceil(total / page_size))
            page = min(page, total_pages)
            start = (page - 1) * page_size
            games = matched[start : start + page_size]
        else:
            total = len(filtered)
            total_pages = max(1, math.ceil(total / page_size))
            page = min(page, total_pages)
            start = (page - 1) * page_size
            games = []
            for entry in filtered[start : start + page_size]:
                meta = self._cache.read_meta(result_dir, entry)
                if meta is not None:
                    games.append(meta)

        return {
            "tournament": tur_name,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "games": games,
        }

    def get_archived_table_html(self, tur_override=None):
        tur_name = self._active_tur_name(tur_override)
        assets = list_server_assets(self.server_dir)
        if not tur_name and assets["results"]:
            tur_name = assets["results"][0]
        if not tur_name:
            return None
        target_dir = os.path.join(self.server_dir, "result", tur_name)
        table_path = os.path.join(target_dir, "_table.html")
        if not _is_within(table_path, target_dir) or not os.path.isfile(table_path):
            return None
        with open(table_path, "r", encoding="utf-8", errors="ignore") as f:
            return _inject_table_css(f.read())

    def get_game(self, kind="finished", filename="", tur_override=None):
        fname = _safe_basename(filename)
        if not fname:
            return None
        if kind == "live":
            target_dir = os.path.join(self.server_dir, "result", "tmp")
        else:
            tur_name = self._active_tur_name(tur_override)
            if not tur_name:
                assets = list_server_assets(self.server_dir)
                tur_name = assets["results"][0] if assets["results"] else None
            if not tur_name:
                return None
            target_dir = os.path.join(self.server_dir, "result", tur_name)

        full = os.path.join(target_dir, fname)
        if not _is_within(full, target_dir) or not os.path.isfile(full):
            return None
        with open(full, "r", encoding="utf-8", errors="ignore") as f:
            text = f.read()
        parsed = parse_psq_moves(text, default_board_size=15)
        parsed["file"] = fname
        parsed["kind"] = kind
        return parsed

    @property
    def url(self):
        host = "127.0.0.1" if self.host == "0.0.0.0" else self.host
        return f"http://{host}:{self.port}/"

    def start(self):
        handler = _make_handler(self)
        last_err = None
        tries = 1 if self.requested_port == 0 else max(1, self._port_fallback_tries)
        for offset in range(tries):
            p = 0 if self.requested_port == 0 else self.requested_port + offset
            try:
                self.httpd = ThreadingHTTPServer((self.host, p), handler)
                self.port = self.httpd.server_address[1]
                break
            except OSError as e:
                last_err = e
        if self.httpd is None:
            raise OSError(f"Could not bind web dashboard on {self.host}:{self.requested_port}: {last_err}")
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()
        return self.url

    def stop(self):
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
            self.httpd = None
        if self.studio is not None:
            self.studio.stop_all()


def start_web_dashboard(
    host="127.0.0.1",
    port=8080,
    server_dir=None,
    state_provider=None,
    studio=None,
):
    """Convenience helper to create, start, and return a `WebDashboardServer`."""
    srv = WebDashboardServer(
        host=host,
        port=port,
        server_dir=server_dir,
        state_provider=state_provider,
        studio=studio,
    )
    srv.start()
    return srv
