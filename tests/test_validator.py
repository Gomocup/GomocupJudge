import json
import zipfile

import pytest

from gomocup import __version__
from gomocup.cli import main as cli_main
from gomocup.validator.cli import build_board, compute_hashes, safe_extract_zip


def test_safe_extract_zip_root_and_hashes(tmp_path):
    zpath = tmp_path / "engine.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("pbrain-demo.exe", b"MZ-demo")

    extract_dir = tmp_path / "out"
    extract_dir.mkdir()
    meta = safe_extract_zip(str(zpath), str(extract_dir))
    assert meta["root_executables"] == ["pbrain-demo.exe"]
    assert meta["nested_executables"] == []
    assert not meta["warnings"]

    sha256_hex, md5_hex = compute_hashes(str(zpath))
    assert len(sha256_hex) == 64
    assert len(md5_hex) == 32


def test_safe_extract_zip_warns_nested_only(tmp_path):
    zpath = tmp_path / "nested.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("sub/pbrain-demo.exe", b"MZ-demo")

    extract_dir = tmp_path / "out"
    extract_dir.mkdir()
    meta = safe_extract_zip(str(zpath), str(extract_dir))
    assert meta["root_executables"] == []
    assert meta["nested_executables"] == ["sub/pbrain-demo.exe"]
    assert any("root" in w.lower() for w in meta["warnings"])


def test_safe_extract_zip_blocks_traversal(tmp_path):
    zpath = tmp_path / "evil.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("../escape.txt", b"boom")

    extract_dir = tmp_path / "out"
    extract_dir.mkdir()
    with pytest.raises(ValueError, match="Unsafe path|traversal"):
        safe_extract_zip(str(zpath), str(extract_dir))


def test_build_board_colors():
    # Even sequence: player to move is first mover (color 1 on even idx)
    board = build_board([(7, 7), (7, 8)], 15)
    assert board[7][7] == (1, 1)
    assert board[7][8] == (2, 2)

    # Odd sequence: player to move is second mover (color 1 on odd idx)
    board_odd = build_board([(7, 7), (7, 8), (8, 7)], 15)
    assert board_odd[7][7] == (1, 2)
    assert board_odd[7][8] == (2, 1)
    assert board_odd[8][7] == (3, 2)


def test_cli_version_and_json_commands(capsys):
    cli_main(["version"])
    assert capsys.readouterr().out.strip() == __version__

    cli_main(["cpu-isa", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert "cpu_isa" in data
    assert isinstance(data["cpu_isa"], list)

    cli_main(["check-suffix", "--json", "pbrain-foo_renju-15_64_avx512.exe"])
    parsed = json.loads(capsys.readouterr().out)
    assert len(parsed) == 1
    assert parsed[0]["is_canonical"] is True
    assert parsed[0]["isa"] == "avx512"
