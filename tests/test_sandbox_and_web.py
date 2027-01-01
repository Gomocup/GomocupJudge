import json
import os
import platform
import socket
import urllib.error
import urllib.request

import pytest

from gomocup.cli import main as cli_main
from gomocup.judge.sandbox import (
    check_process_violations,
    detect_network_connections,
    detect_visible_windows,
    hidden_window_popen_kwargs,
)
from gomocup.web.app import (
    StudioProcessManager,
    WebDashboardServer,
    list_server_assets,
    parse_psq_moves,
    save_tournament_config,
)


def test_hidden_window_popen_kwargs():
    kwargs = hidden_window_popen_kwargs()
    if platform.system() == "Windows":
        assert "creationflags" in kwargs
        assert "startupinfo" in kwargs
    else:
        assert kwargs == {}


def test_detect_network_connections_finds_open_socket():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = sock.getsockname()[1]
        found = detect_network_connections(os.getpid())
        assert any(f":{port}" in item for item in found), f"Expected port {port} in {found}"
    finally:
        sock.close()


def test_check_process_violations_smoke():
    wins = detect_visible_windows(os.getpid())
    assert isinstance(wins, list)
    viols = check_process_violations(os.getpid(), check_network=False, check_windows=True)
    assert isinstance(viols, list)


def test_parse_psq_moves_with_header_and_metadata():
    psq = "\n".join(
        [
            "Piskvork 15x15, 1, 0",
            "8,8,120",
            "8,9,240",
            "9,8,180",
            "pbrain-alpha.zip",
            "pbrain-beta.zip",
            "1,testtour",
        ]
    )
    parsed = parse_psq_moves(psq, default_board_size=20)
    assert parsed["board_size"] == 15
    assert len(parsed["moves"]) == 3
    assert parsed["moves"][0] == {"n": 1, "x": 7, "y": 7, "time_ms": 120}
    assert parsed["players"] == ["pbrain-alpha.zip", "pbrain-beta.zip"]
    assert parsed["result_line"] == "1,testtour"


def test_save_tournament_config_and_rejects_traversal(tmp_path):
    (tmp_path / "engine").mkdir()
    (tmp_path / "opening").mkdir()
    (tmp_path / "engine" / "a.zip").write_bytes(b"a")
    (tmp_path / "engine" / "b.zip").write_bytes(b"b")
    (tmp_path / "opening" / "openings_15.txt").write_text("h8\n", encoding="utf-8")

    res = save_tournament_config(
        str(tmp_path),
        {
            "config_name": "demo_cup",
            "name": "demo_cup",
            "board": 15,
            "rule": 9,
            "opening": "openings_15",
            "engines": ["a.zip", "b.zip"],
            "engine_ratings": [1500, 1400],
            "time_turn": 5000,
            "time_match": 60000,
        },
    )
    assert os.path.isfile(res["path"])
    content = open(res["path"], "r", encoding="utf-8").read()
    assert "rule = 9" in content
    assert "engines = a.zip b.zip" in content

    assets = list_server_assets(str(tmp_path))
    assert assets["engines"] == ["a.zip", "b.zip"]
    assert assets["tournaments"] == ["demo_cup"]
    assert assets["openings"] == ["openings_15"]

    with pytest.raises(ValueError):
        save_tournament_config(
            str(tmp_path),
            {"config_name": "../escape", "engines": ["a.zip", "b.zip"]},
        )


def test_web_dashboard_http_endpoints(tmp_path):
    res_dir = tmp_path / "result" / "demo"
    res_dir.mkdir(parents=True)
    (res_dir / "0_0_1_1.psq").write_text(
        "Piskvork 15x15, 1, 0\n8,8,100\n9,8,120\nengA.zip\nengB.zip\n1,demo\n",
        encoding="utf-8",
    )
    # Legacy 3-part filename without result code in filename
    (res_dir / "10_2_3.psq").write_text(
        "Piskvork 20x20, 1, 0\n8,8,100\n9,9,110\nengC.zip\nengD.zip\n2,demo\n",
        encoding="utf-8",
    )
    (res_dir / "_table.html").write_text("<html><body><table><tr><td>Mock</td></tr></table></body></html>", encoding="utf-8")
    (tmp_path / "engine").mkdir()
    (tmp_path / "opening").mkdir()

    # Studio-enabled server
    studio = StudioProcessManager(server_dir=str(tmp_path))
    srv = WebDashboardServer(host="127.0.0.1", port=0, server_dir=str(tmp_path), studio=studio)
    url = srv.start()
    try:
        html = urllib.request.urlopen(url, timeout=5).read().decode("utf-8")
        assert "GomocupJudge Dashboard" in html
        assert "drawGomokuBoard" in html
        assert "#e5bc69" in html
        assert 'data-tab="replay"' in html

        state = json.loads(urllib.request.urlopen(url + "api/state", timeout=5).read().decode("utf-8"))
        assert state["studio_enabled"] is True
        assert state["tournament"]["name"] == "demo"
        assert state["tournament"]["done_matches"] == 2
        assert state["has_table_html"] is True
        assert "finished_games" not in state

        # Paginated games endpoint (numeric descending puts round 10 before round 0)
        games_page = json.loads(
            urllib.request.urlopen(url + "api/games?tournament=demo&page=1&page_size=10", timeout=5)
            .read()
            .decode("utf-8")
        )
        assert games_page["total"] == 2
        assert games_page["games"][0]["file"] == "10_2_3.psq"
        assert games_page["games"][0]["result"] == 2

        # Filter by player name
        filtered = json.loads(
            urllib.request.urlopen(url + "api/games?tournament=demo&player=engA", timeout=5)
            .read()
            .decode("utf-8")
        )
        assert filtered["total"] == 1
        assert filtered["games"][0]["file"] == "0_0_1_1.psq"

        # Archived table HTML endpoint (includes injected self-contained crosstable CSS)
        tbl_html = urllib.request.urlopen(url + "api/standings/table?tournament=demo", timeout=5).read().decode("utf-8")
        assert "Mock" in tbl_html
        assert "td.win" in tbl_html

        game = json.loads(
            urllib.request.urlopen(url + "api/game?kind=finished&file=0_0_1_1.psq", timeout=5)
            .read()
            .decode("utf-8")
        )
        assert len(game["moves"]) == 2
        assert game["board_size"] == 15

        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(url + "api/game?kind=finished&file=../secret.txt", timeout=5)
        assert exc.value.code == 400

        assets = json.loads(
            urllib.request.urlopen(url + "api/studio/assets", timeout=5).read().decode("utf-8")
        )
        assert "cpu_cores" in assets
        assert "cpu_isa" in assets
    finally:
        srv.stop()

    # Viewer-only mode rejects POST launch endpoints with 403
    viewer = WebDashboardServer(host="127.0.0.1", port=0, server_dir=str(tmp_path), studio=None)
    vurl = viewer.start()
    try:
        req = urllib.request.Request(
            vurl + "api/studio/server/stop",
            method="POST",
            data=b"{}",
            headers={"Content-Type": "application/json"},
        )
        with pytest.raises(urllib.error.HTTPError) as exc2:
            urllib.request.urlopen(req, timeout=5)
        assert exc2.value.code == 403
    finally:
        viewer.stop()


def test_cli_server_dry_run_supports_web_flags(capsys):
    cli_main(["server", "example", "50007", "--no-web", "--dry-run"])
    out = capsys.readouterr().out
    assert "--no-web" in out
