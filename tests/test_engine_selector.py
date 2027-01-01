import os

from gomocup.judge.engine_selector import (
    detect_cpu_isa,
    parse_exe_suffixes,
    select_executable,
)


def _touch_exes(directory, names):
    for name in names:
        (directory / name).write_bytes(b"MZ")


def test_parse_canonical_suffixes():
    p = parse_exe_suffixes("pbrain-MyEngine_renju-15_64_avx512.exe")
    assert p["protocol"] == "new"
    assert p["rule"] == "renju"
    assert p["size"] == "15"
    assert p["arch"] == "64"
    assert p["isa"] == "avx512"
    assert p["is_canonical"] is True
    assert not p["errors"]
    assert not p["warnings"]


def test_parse_legacy_and_alias_suffixes():
    figrid = parse_exe_suffixes("pbrain-figrid-avx512.exe")
    assert figrid["isa"] == "avx512"
    assert figrid["is_canonical"] is False
    assert figrid["warnings"]

    embryo = parse_exe_suffixes("pbrain-embryo64.exe")
    assert embryo["arch"] == "64"
    assert embryo["is_canonical"] is False

    slow = parse_exe_suffixes("pbrain-SlowRenju16_x64.exe")
    assert slow["arch"] == "64"
    assert slow["is_canonical"] is False

    dash_512 = parse_exe_suffixes("pbrain-bot_64_avx-512.exe")
    assert dash_512["arch"] == "64"
    assert dash_512["isa"] == "avx512"
    assert dash_512["is_canonical"] is False


def test_parse_does_not_misread_digits_as_64bit():
    p = parse_exe_suffixes("pbrain-bot640.exe")
    assert p["arch"] is None
    assert p["is_canonical"] is True


def test_parse_detects_order_typo_and_conflicts():
    wrong_order = parse_exe_suffixes("pbrain-bad_avx512_64.exe")
    assert wrong_order["arch"] == "64"
    assert wrong_order["isa"] == "avx512"
    assert wrong_order["is_canonical"] is False

    typo = parse_exe_suffixes("pbrain-bot_avx513.exe")
    assert typo["isa"] is None
    assert typo["warnings"]

    dup_isa = parse_exe_suffixes("pbrain-bot_avx512_avx2.exe")
    assert dup_isa["errors"]

    dup_rule = parse_exe_suffixes("pbrain-bot_renju_standard.exe")
    assert dup_rule["errors"]


def test_select_executable_avx512_vs_generic(tmp_path):
    _touch_exes(tmp_path, ["pbrain-figrid-avx512.exe", "pbrain-figrid.exe"])

    exe, proto, info = select_executable(
        str(tmp_path), 0, 15, True, supported_isa={"avx512", "avx2", "sse2"}
    )
    assert os.path.basename(exe) == "pbrain-figrid-avx512.exe"
    assert proto == "new"
    assert not info["ambiguous_candidates"]

    exe, _, info = select_executable(
        str(tmp_path), 0, 15, True, supported_isa={"avx2", "sse2"}
    )
    assert os.path.basename(exe) == "pbrain-figrid.exe"
    assert not info["ambiguous_candidates"]

    exe, _, _ = select_executable(str(tmp_path), 0, 15, True, supported_isa=set())
    assert os.path.basename(exe) == "pbrain-figrid.exe"


def test_select_executable_rule_size_arch_isa(tmp_path):
    _touch_exes(
        tmp_path,
        [
            "pbrain-e_32.exe",
            "pbrain-e_64.exe",
            "pbrain-e_64_avx2.exe",
            "pbrain-e_64_avx512.exe",
            "pbrain-e_renju-15_64_avx2.exe",
        ],
    )
    exe, _, _ = select_executable(
        str(tmp_path), 0, 20, True, supported_isa={"avx512", "avx2"}
    )
    assert os.path.basename(exe) == "pbrain-e_64_avx512.exe"

    exe, _, _ = select_executable(str(tmp_path), 0, 20, True, supported_isa={"avx2"})
    assert os.path.basename(exe) == "pbrain-e_64_avx2.exe"

    exe, _, _ = select_executable(str(tmp_path), 0, 20, True, supported_isa={"sse2"})
    assert os.path.basename(exe) == "pbrain-e_64.exe"

    exe, _, _ = select_executable(
        str(tmp_path), 4, 15, True, supported_isa={"avx512", "avx2"}
    )
    assert os.path.basename(exe) == "pbrain-e_renju-15_64_avx2.exe"

    exe, _, _ = select_executable(
        str(tmp_path), 0, 20, False, supported_isa={"avx512", "avx2"}
    )
    assert os.path.basename(exe) == "pbrain-e_32.exe"


def test_select_executable_detects_ties_and_fallback(tmp_path):
    _touch_exes(tmp_path, ["pbrain-a_64.exe", "pbrain-b_64.exe"])
    _, _, info = select_executable(str(tmp_path), 0, 20, True, supported_isa=set())
    assert info["ambiguous_candidates"] == ["pbrain-a_64.exe", "pbrain-b_64.exe"]


def test_detect_cpu_isa_returns_set():
    isa = detect_cpu_isa()
    assert isinstance(isa, set)
