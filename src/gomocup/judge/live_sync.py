"""Reliable HTTPS Gzip batch sync client with persistent SQLite Outbox for Gomocup Live v2.

Guarantees zero lost replays across network outages and server restarts:
- Completed matches are written to a local SQLite outbox (``live_sync.sqlite3``)
  before background upload and marked ``synced=1`` ONLY after HTTP 200 OK.
- Multiple matches are sent in gzip-compressed batches (up to 50 per POST).
- Active live boards are coalesced and throttled (~1.5s) as Last-Write-Wins
  snapshots; finished slots are removed immediately.
- Standings tables are uploaded idempotently and retried on failure.
- Pure Python stdlib (``urllib.request``, ``gzip``, ``sqlite3``); no extra deps.
"""

import gzip
import json
import os
import socket
import sqlite3
import threading
import time
import urllib.error
import urllib.request


class LiveSyncClient:
    """Background batch publisher from one GomocupJudge server to Gomocup Live v2."""

    def __init__(
        self,
        live_url,
        token,
        division,
        season_year=None,
        rule=None,
        board_size=None,
        outbox_db_path=None,
        server_id=None,
        live_interval_sec=1.5,
        batch_size=50,
        http_timeout=15.0,
        logger=None,
    ):
        self.live_url = (live_url or "").strip().rstrip("/")
        self.token = (token or "").strip()
        self.division = str(division).strip()
        self.season_year = int(season_year) if season_year else None
        self.rule = int(rule) if rule is not None else None
        self.board_size = int(board_size) if board_size is not None else None
        self.server_id = (server_id or f"{socket.gethostname()}-{os.getpid()}")[:48]
        self.live_interval_sec = max(0.3, float(live_interval_sec))
        self.batch_size = max(1, min(200, int(batch_size)))
        self.http_timeout = max(3.0, float(http_timeout))
        self._logger = logger

        self.outbox_db_path = outbox_db_path
        self._db_lock = threading.Lock()
        self._conn = None
        if self.outbox_db_path:
            parent = os.path.dirname(os.path.abspath(self.outbox_db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            self._conn = sqlite3.connect(self.outbox_db_path, check_same_thread=False)
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS match_outbox (
                    match_key TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    synced INTEGER NOT NULL DEFAULT 0,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS standings_outbox (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    table_html TEXT NOT NULL,
                    standings_json TEXT,
                    is_finished INTEGER NOT NULL DEFAULT 0,
                    synced INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL
                )
                """
            )
            self._conn.commit()

        self._state_lock = threading.Lock()
        self._live_boards = {}  # slot_key -> dict
        self._live_dirty = False
        self._last_live_push = 0.0
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._worker = None

    def _log(self, msg):
        if self._logger:
            try:
                self._logger(msg)
                return
            except Exception:
                pass
        print(f"[live-sync] {msg}", flush=True)

    def start(self):
        if self._worker is not None and self._worker.is_alive():
            return
        self._stop_event.clear()
        self._worker = threading.Thread(target=self._run_loop, name="gomocup-live-sync", daemon=True)
        self._worker.start()

    def stop(self, flush_timeout=15.0):
        self.flush(timeout=flush_timeout)
        self._stop_event.set()
        self._wake_event.set()
        if self._worker is not None:
            self._worker.join(timeout=5.0)
        with self._db_lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None

    def _base_payload(self):
        p = {
            "division": self.division,
            "server_id": self.server_id,
        }
        if self.season_year is not None:
            p["season_year"] = self.season_year
        if self.rule is not None:
            p["rule"] = self.rule
        if self.board_size is not None:
            p["board_size"] = self.board_size
        return p

    def _post_json(self, path, payload):
        url = self.live_url + path
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        gz = gzip.compress(raw)
        req = urllib.request.Request(
            url,
            data=gz,
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "Content-Encoding": "gzip",
                "Authorization": f"Bearer {self.token}",
                "User-Agent": "GomocupJudge-LiveSync/2.0",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.http_timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            if resp.status < 200 or resp.status >= 300:
                raise RuntimeError(f"HTTP {resp.status}: {body[:200]}")
            parsed = json.loads(body) if body else {}
            if not parsed.get("ok", False):
                raise RuntimeError(f"API rejected payload: {parsed}")
            return parsed

    # ---- Public producer methods (non-blocking, thread-safe) ----

    def update_live_board(self, slot_key, player1, player2, board_size, psq_text):
        with self._state_lock:
            self._live_boards[str(slot_key)] = {
                "slot_key": str(slot_key),
                "player1": str(player1),
                "player2": str(player2),
                "board_size": int(board_size),
                "psq": psq_text,
            }
            self._live_dirty = True
        self._wake_event.set()

    def remove_live_board(self, slot_key):
        with self._state_lock:
            if str(slot_key) in self._live_boards:
                del self._live_boards[str(slot_key)]
                self._live_dirty = True
        self._wake_event.set()

    def enqueue_match(
        self,
        match_key,
        psq_text,
        result=None,
        end_by=0,
        round_no=0,
        played_at=None,
        slot_key=None,
    ):
        item = {
            "match_key": str(match_key),
            "psq": psq_text,
            "end_by": int(end_by),
            "round_no": int(round_no),
            "played_at": float(played_at if played_at is not None else time.time()),
        }
        if result is not None:
            item["result"] = int(result)
        if slot_key:
            item["slot_key"] = str(slot_key)
            self.remove_live_board(slot_key)

        if self._conn is not None:
            with self._db_lock:
                self._conn.execute(
                    """
                    INSERT INTO match_outbox (match_key, payload_json, synced, attempts, updated_at)
                    VALUES (?, ?, 0, 0, ?)
                    ON CONFLICT(match_key) DO UPDATE SET
                        payload_json=excluded.payload_json,
                        synced=0,
                        updated_at=excluded.updated_at
                    """,
                    (str(match_key), json.dumps(item, separators=(",", ":")), time.time()),
                )
                self._conn.commit()
        self._wake_event.set()

    def backfill_result_dir(self, result_dir):
        """Ensure any finished local .psq files not yet recorded in outbox are queued for sync."""
        if not result_dir or not os.path.isdir(result_dir) or self._conn is None:
            return 0
        with self._db_lock:
            existing = {
                row[0] for row in self._conn.execute("SELECT match_key FROM match_outbox").fetchall()
            }
        added = 0
        now = time.time()
        rows = []
        with os.scandir(result_dir) as it:
            for entry in it:
                fn = entry.name
                if not fn.lower().endswith(".psq") or not entry.is_file():
                    continue
                if fn in existing:
                    continue
                try:
                    with open(entry.path, "r", encoding="utf-8", errors="replace") as f:
                        psq_text = f.read()
                    mtime = entry.stat().st_mtime
                except OSError:
                    continue
                round_no = 0
                fparts = fn[:-4].split("_")
                if fparts and fparts[0].isdigit():
                    round_no = int(fparts[0])
                item = {
                    "match_key": fn,
                    "psq": psq_text,
                    "round_no": round_no,
                    "played_at": mtime,
                }
                rows.append((fn, json.dumps(item, separators=(",", ":")), now))
                added += 1
        if rows:
            with self._db_lock:
                self._conn.executemany(
                    "INSERT OR IGNORE INTO match_outbox (match_key, payload_json, synced, attempts, updated_at) VALUES (?, ?, 0, 0, ?)",
                    rows,
                )
                self._conn.commit()
            self._log(f"Backfilled {added} unsynced local .psq match(es) into outbox.")
            self._wake_event.set()
        return added

    def enqueue_standings(self, table_html, standings_obj=None, is_finished=False):
        if self._conn is not None:
            with self._db_lock:
                self._conn.execute(
                    """
                    INSERT INTO standings_outbox (id, table_html, standings_json, is_finished, synced, updated_at)
                    VALUES (1, ?, ?, ?, 0, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        table_html=excluded.table_html,
                        standings_json=excluded.standings_json,
                        is_finished=excluded.is_finished,
                        synced=0,
                        updated_at=excluded.updated_at
                    """,
                    (
                        table_html or "",
                        json.dumps(standings_obj) if standings_obj is not None else None,
                        1 if is_finished else 0,
                        time.time(),
                    ),
                )
                self._conn.commit()
        self._wake_event.set()

    def pending_count(self):
        total = 0
        with self._state_lock:
            if self._live_dirty:
                total += 1
        if self._conn is not None:
            with self._db_lock:
                m_cnt = self._conn.execute("SELECT COUNT(*) FROM match_outbox WHERE synced=0").fetchone()[0]
                s_cnt = self._conn.execute("SELECT COUNT(*) FROM standings_outbox WHERE synced=0").fetchone()[0]
                total += int(m_cnt) + int(s_cnt)
        return total

    def flush(self, timeout=20.0):
        deadline = time.monotonic() + float(timeout)
        self._wake_event.set()
        while time.monotonic() < deadline:
            if self.pending_count() == 0:
                return True
            time.sleep(0.2)
        return self.pending_count() == 0

    # ---- Worker cycle ----

    def sync_once(self):
        """Execute one sync pass (matches -> standings -> live boards). Returns True if all succeeded."""
        all_ok = True

        # 1. Batch upload unsynced matches
        if self._conn is not None:
            while not self._stop_event.is_set():
                with self._db_lock:
                    rows = self._conn.execute(
                        "SELECT match_key, payload_json FROM match_outbox WHERE synced=0 ORDER BY updated_at ASC LIMIT ?",
                        (self.batch_size,),
                    ).fetchall()
                if not rows:
                    break
                keys = [r[0] for r in rows]
                matches = [json.loads(r[1]) for r in rows]
                payload = self._base_payload()
                payload["matches"] = matches
                try:
                    self._post_json("/api/ingest/matches/", payload)
                    with self._db_lock:
                        self._conn.executemany(
                            "UPDATE match_outbox SET synced=1 WHERE match_key=?",
                            [(k,) for k in keys],
                        )
                        self._conn.commit()
                except Exception as exc:
                    all_ok = False
                    self._log(f"Batch match upload ({len(keys)} games) failed: {exc}")
                    with self._db_lock:
                        self._conn.executemany(
                            "UPDATE match_outbox SET attempts=attempts+1 WHERE match_key=?",
                            [(k,) for k in keys],
                        )
                        self._conn.commit()
                    break

        # 2. Upload latest standings if dirty
        if self._conn is not None:
            with self._db_lock:
                srow = self._conn.execute(
                    "SELECT table_html, standings_json, is_finished, updated_at FROM standings_outbox WHERE id=1 AND synced=0"
                ).fetchone()
            if srow:
                t_html, s_json, is_fin, ts = srow
                payload = self._base_payload()
                payload["table_html"] = t_html
                payload["is_finished"] = bool(is_fin)
                if s_json:
                    try:
                        payload["standings"] = json.loads(s_json)
                    except Exception:
                        pass
                try:
                    self._post_json("/api/ingest/standings/", payload)
                    with self._db_lock:
                        self._conn.execute(
                            "UPDATE standings_outbox SET synced=1 WHERE id=1 AND updated_at=?",
                            (ts,),
                        )
                        self._conn.commit()
                except Exception as exc:
                    all_ok = False
                    self._log(f"Standings upload failed: {exc}")

        # 3. Upload coalesced live boards snapshot (throttled)
        now = time.monotonic()
        boards_snapshot = None
        with self._state_lock:
            if self._live_dirty and (now - self._last_live_push >= self.live_interval_sec or not self._live_boards):
                boards_snapshot = list(self._live_boards.values())
                self._live_dirty = False
                self._last_live_push = now

        if boards_snapshot is not None:
            payload = self._base_payload()
            payload["replace_server"] = True
            payload["boards"] = boards_snapshot
            try:
                self._post_json("/api/ingest/live-boards/", payload)
            except Exception as exc:
                all_ok = False
                with self._state_lock:
                    self._live_dirty = True
                self._log(f"Live boards sync failed: {exc}")

        return all_ok

    def _run_loop(self):
        backoff = 1.0
        while not self._stop_event.is_set():
            ok = self.sync_once()
            if ok:
                backoff = 1.0
                wait_sec = self.live_interval_sec if self.pending_count() > 0 else 2.0
            else:
                wait_sec = backoff
                backoff = min(30.0, backoff * 1.8)
            self._wake_event.wait(timeout=wait_sec)
            self._wake_event.clear()
