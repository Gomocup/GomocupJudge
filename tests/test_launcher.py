import pytest

from gomocup.cli import main as cli_main
from gomocup.judge.launcher import assign_cpu_affinities, parse_core_list


def test_parse_core_list():
    assert parse_core_list("0,2,4,6") == [0, 2, 4, 6]
    assert parse_core_list("0-3,6-7") == [0, 1, 2, 3, 6, 7]
    assert parse_core_list("2,2,0-2") == [2, 0, 1]


def test_parse_core_list_invalid():
    with pytest.raises(ValueError):
        parse_core_list("")
    with pytest.raises(ValueError):
        parse_core_list("3-1")
    with pytest.raises(ValueError):
        parse_core_list("-1")
    with pytest.raises(ValueError):
        parse_core_list("abc")


def test_assign_cpu_affinities():
    assert assign_cpu_affinities(3, cores=[0, 2, 4, 6], cores_per_client=1) == [
        [0],
        [2],
        [4],
    ]
    assert assign_cpu_affinities(2, cores=[0, 1, 2, 3], cores_per_client=2) == [
        [0, 1],
        [2, 3],
    ]
    assert assign_cpu_affinities(3, affinity_mode="none") == [None, None, None]


def test_assign_cpu_affinities_oversubscribe():
    with pytest.raises(ValueError):
        assign_cpu_affinities(3, cores=[0, 1], cores_per_client=1)

    wrapped = assign_cpu_affinities(
        3, cores=[0, 1], cores_per_client=1, allow_oversubscribe=True
    )
    assert wrapped == [[0], [1], [0]]


def test_cli_server_and_clients_dry_run(tmp_path, capsys):
    server_dir = tmp_path / "server"
    (server_dir / "tournament").mkdir(parents=True)
    (server_dir / "server.py").write_text("# stub\n", encoding="utf-8")
    (server_dir / "tournament" / "demo.txt").write_text("name=demo\n", encoding="utf-8")

    cli_main(["server", "demo", "50007", "--server-dir", str(server_dir), "--dry-run"])
    out = capsys.readouterr().out
    assert "[SERVER]" in out
    assert "server.py demo 50007" in out

    client_script = tmp_path / "client" / "client.py"
    client_script.parent.mkdir(parents=True)
    client_script.write_text("# stub\n", encoding="utf-8")

    cli_main(
        [
            "clients",
            "--host",
            "192.168.1.10",
            "--port",
            "50008",
            "-n",
            "2",
            "--cores",
            "0,2",
            "--dir",
            str(tmp_path / "work"),
            "--client-script",
            str(client_script),
            "--dry-run",
        ]
    )
    out = capsys.readouterr().out
    assert "[CLIENT 0] cores=[0]" in out
    assert "[CLIENT 1] cores=[2]" in out
    assert "--host 192.168.1.10 --port 50008" in out
    assert "client_0" in out and "client_1" in out
