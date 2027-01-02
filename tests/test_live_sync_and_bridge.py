"""Unit tests for LiveSyncClient (SQLite Outbox + Gzip batching), RenjuCaffeBridge, and netlog redaction."""

import gzip
import http.server
import json
import os
import sys
import threading

import pytest

from gomocup.bridge.renjucaffe import RenjuCaffeBridge, parse_engine_action
from gomocup.judge.live_sync import LiveSyncClient

SERVER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "server"))
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

import server  # noqa: E402


class _MockLiveHandler(http.server.BaseHTTPRequestHandler):
    received = []
    fail_next = 0
    expected_token = "gcl_secret_test_token"

    def log_message(self, fmt, *args):
        return

    def do_POST(self):
        auth = self.headers.get("Authorization", "")
        if auth != f"Bearer {self.expected_token}":
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b'{"ok":false,"error":"forbidden"}')
            return

        if _MockLiveHandler.fail_next > 0:
            _MockLiveHandler.fail_next -= 1
            self.send_response(503)
            self.end_headers()
            self.wfile.write(b'{"ok":false,"error":"temporarily unavailable"}')
            return

        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        if "gzip" in (self.headers.get("Content-Encoding") or "").lower():
            raw = gzip.decompress(raw)
        data = json.loads(raw.decode("utf-8"))
        _MockLiveHandler.received.append((self.path, data))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok":true}')


def test_live_sync_outbox_retry_and_backfill(tmp_path):
    _MockLiveHandler.received = []
    _MockLiveHandler.fail_next = 1  # Force first batch upload to fail & retry!

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockLiveHandler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()

    try:
        outbox = str(tmp_path / "live_sync.sqlite3")
        psq_dir = tmp_path / "psqs"
        psq_dir.mkdir()
        (psq_dir / "0_0_1_1.psq").write_text(
            "Piskvorky 15x15, 11:11, 0\n8,8,0\nA.zip\nB.zip\n-1\n1,Renju\n",
            encoding="utf-8",
        )

        sync = LiveSyncClient(
            live_url=f"http://127.0.0.1:{port}",
            token=_MockLiveHandler.expected_token,
            division="Renju",
            season_year=2027,
            rule=4,
            board_size=15,
            outbox_db_path=outbox,
            server_id="test-srv",
            live_interval_sec=0.1,
            batch_size=10,
        )
        assert sync.backfill_result_dir(str(psq_dir)) == 1
        sync.enqueue_match("0_1_0_2.psq", "Piskvorky 15x15, 11:11, 0\n8,8,0\nB.zip\nA.zip\n-1\n2,Renju\n", result=2)
        sync.enqueue_standings("<table><tr><td>A</td></tr></table>", is_finished=False)
        sync.update_live_board("127.0.0.1:5000", "A", "B", 15, "Piskvorky 15x15, 11:11, 0\n8,8,0\nA.zip\nB.zip\n-1\n")

        # First pass fails on matches (503) -> stays unsynced in SQLite outbox!
        assert sync.sync_once() is False
        assert sync.pending_count() >= 2

        # Second pass succeeds and flushes all 2 matches in 1 batch + standings + live board
        sync._last_live_push = 0.0
        assert sync.sync_once() is True
        assert sync.pending_count() == 0

        match_calls = [d for p, d in _MockLiveHandler.received if p == "/api/ingest/matches/"]
        assert len(match_calls) == 1
        assert len(match_calls[0]["matches"]) == 2
        assert match_calls[0]["season_year"] == 2027
        assert match_calls[0]["division"] == "Renju"

        # Simulating server restart with same outbox DB: nothing re-queued
        sync.stop(flush_timeout=1.0)
        sync2 = LiveSyncClient(
            live_url=f"http://127.0.0.1:{port}",
            token=_MockLiveHandler.expected_token,
            division="Renju",
            outbox_db_path=outbox,
        )
        assert sync2.backfill_result_dir(str(psq_dir)) == 0
        assert sync2.pending_count() == 0
        sync2.stop(flush_timeout=1.0)
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_netlog_redaction():
    huge = "engine send " + "QUJD " + ("A" * 50000)
    summary = server._summarize_net_msg(huge)
    assert "redacted" in summary
    assert len(summary) < 120

    fin = "match finished " + ("B" * 4000) + " " + ("C" * 4000) + " 1 0"
    fin_sum = server._summarize_net_msg(fin)
    assert "match finished" in fin_sum and "result=1" in fin_sum and len(fin_sum) < 120


def test_parse_match_finished_and_config_comments():
    assert server.parse_match_finished_command("match finished MjAsOSw= TVNH 1 0") == (
        "MjAsOSw=",
        "TVNH",
        "1",
        "0",
    )
    # Empty pos and/or empty msg (e.g. engine timed out/crashed before move 1)
    assert server.parse_match_finished_command("match finished   2 2") == ("", "", "2", "2")
    assert server.parse_match_finished_command("match finished MjAsOSw=  1 0") == (
        "MjAsOSw=",
        "",
        "1",
        "0",
    )
    assert server.parse_match_finished_command("match finished  TVNH 2 4") == (
        "",
        "TVNH",
        "2",
        "4",
    )
    assert server.parse_match_finished_command("match new foo") is None

    # Config parser ignores comments and splits only on first '='
    assert server.parse_line_tournament("# live_url = https://ignored.example") is None
    assert server.parse_line_tournament("   ") is None
    assert server.parse_line_tournament("live_url = https://live.gomocup.org?a=1") == (
        "live_url",
        "https://live.gomocup.org?a=1",
    )


def test_renjucaffe_action_parsing_and_turn_logic():
    assert parse_engine_action("MESSAGE thinking...") is None
    assert parse_engine_action("DEBUG depth=10") is None
    assert parse_engine_action("OK") is None
    assert parse_engine_action("SWAP") == "swap"
    assert parse_engine_action("7,7") == "h8"
    assert parse_engine_action("7,7 8,8 6,7") == "h8,i9,g8"
    with pytest.raises(RuntimeError):
        parse_engine_action("ERROR unsupported rule")

    g = {
        "player_1": {"username": "my_bot", "time_turn_left": 12.5},
        "player_2": {"username": "opp_bot", "time_turn_left": 30.0},
        "swapped": False,
        "moves": [[7, 7], [8, 8]],
    }
    assert RenjuCaffeBridge._is_my_turn("my_bot", g) is True
    assert RenjuCaffeBridge._is_my_turn("opp_bot", g) is False
    assert RenjuCaffeBridge._my_time_left_ms("my_bot", g) == 12500

    g["swapped"] = True
    assert RenjuCaffeBridge._is_my_turn("my_bot", g) is False
    assert RenjuCaffeBridge._is_my_turn("opp_bot", g) is True
