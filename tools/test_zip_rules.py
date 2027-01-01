"""Gomocup Engine ZIP Compatibility Tester.

Validates an engine submission ZIP archive against Gomocup protocol naming,
archive layout, rule-specific board positions, and optional self-play matches,
and emits a structured JSON compatibility report alongside a console summary.
"""

import argparse
import datetime
import hashlib
import json
import os
import platform
import shutil
import sys
import tempfile
import time
import traceback
import zipfile

TOOL_VERSION = "2.1.0"
REPORT_SCHEMA_VERSION = "1.1"
DEFAULT_MAX_MEMORY_BYTES = 1024 * 1024 * 1024  # 1024 MB
DEFAULT_TOLERANCE_MS = 5000
MAX_ARCHIVE_WARN_BYTES = 500 * 1024 * 1024  # 500 MB

# Import Judge client modules from ../client
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
CLIENT_DIR = os.path.join(REPO_ROOT, "client")
if CLIENT_DIR not in sys.path:
    sys.path.insert(0, CLIENT_DIR)

from ai_match import ai_match
from engine_selector import (
    ISA_RANK,
    SAFE_EXE_NAME_RE,
    detect_cpu_isa,
    parse_exe_suffixes,
    select_executable,
)
from new_protocol import new_protocol
from old_protocol import old_protocol
from utility import str_to_pos


FORMATS = [
    {
        "name": "Freestyle",
        "rule": 0,
        "board_size": 20,
        "timeout_turn": 30000,
        "timeout_match": 180000,
        "checks": [("h8h9i8i9j8j9k8k9", "all")],
    },
    {
        "name": "Fastgame",
        "rule": 0,
        "board_size": 20,
        "timeout_turn": 5000,
        "timeout_match": 100000,
        "checks": [("h8h9i8i9j8j9k8k9", "all")],
    },
    {
        "name": "Freestyle15",
        "rule": 0,
        "board_size": 15,
        "timeout_turn": 30000,
        "timeout_match": 180000,
        "checks": [("h8h9i8i9j8j9k8k9", "all")],
    },
    {
        "name": "Standard",
        "rule": 1,
        "board_size": 15,
        "timeout_turn": 30000,
        "timeout_match": 180000,
        "checks": [
            ("h8h9i8i9j8j9k8k9", "all"),
            ("h8h9i8h10g8h11j13h12g14h14i15", "standard_specific"),
        ],
    },
    {
        "name": "Renju",
        "rule": 4,
        "board_size": 15,
        "timeout_turn": 30000,
        "timeout_match": 180000,
        "checks": [
            ("h8h9i8i9j8j9k8k9", "all"),
            ("h8h9i7i9h10i6i11i12", "renju_specific"),
        ],
    },
    {
        "name": "Caro",
        "rule": 9,
        "board_size": 15,
        "timeout_turn": 30000,
        "timeout_match": 180000,
        "checks": [
            ("h8h9i8i9j8j9k8k9", "all"),
            ("h8f8g8f9i8f7j8l8", "caro_specific"),
        ],
    },
]

def log(msg=""):
    print(msg, flush=True)


def compute_hashes(file_path):
    sha256 = hashlib.sha256()
    md5 = hashlib.md5()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            sha256.update(chunk)
            md5.update(chunk)
    return sha256.hexdigest(), md5.hexdigest()


def safe_extract_zip(zip_path, dest_dir):
    """Safely extract a ZIP archive, rejecting path traversal entries."""
    dest_abs = os.path.abspath(dest_dir)
    warnings = []
    root_exes = []
    nested_exes = []
    total_files = 0
    uncompressed_bytes = 0

    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            member_name = info.filename
            # Reject absolute paths or parent-directory traversal (Zip-Slip)
            norm = os.path.normpath(member_name)
            if os.path.isabs(member_name) or norm.startswith("..") or "/../" in member_name.replace("\\", "/"):
                raise ValueError(f"Unsafe path in ZIP archive: {member_name!r}")
            target_path = os.path.abspath(os.path.join(dest_abs, norm))
            if target_path != dest_abs and not target_path.startswith(dest_abs + os.sep):
                raise ValueError(f"Path traversal detected in ZIP archive: {member_name!r}")

            if info.is_dir():
                os.makedirs(target_path, exist_ok=True)
                continue

            total_files += 1
            uncompressed_bytes += info.file_size
            os.makedirs(os.path.dirname(target_path), exist_ok=True)
            with zf.open(info, "r") as src, open(target_path, "wb") as dst:
                shutil.copyfileobj(src, dst)

            rel_posix = member_name.replace("\\", "/")
            if rel_posix.lower().endswith(".exe"):
                if "/" not in rel_posix:
                    root_exes.append(rel_posix)
                    if not SAFE_EXE_NAME_RE.match(rel_posix):
                        warnings.append(
                            f"Executable name '{rel_posix}' contains characters outside [A-Za-z0-9._-] "
                            "(recommended by Gomocup protocol)."
                        )
                else:
                    nested_exes.append(rel_posix)

    root_exes.sort()
    nested_exes.sort()

    if uncompressed_bytes > MAX_ARCHIVE_WARN_BYTES:
        warnings.append(
            f"Uncompressed archive size is large ({uncompressed_bytes / (1024 * 1024):.1f} MB)."
        )
    if not root_exes and nested_exes:
        warnings.append(
            "No .exe found at ZIP root; executables were only found in subdirectories "
            f"({', '.join(nested_exes[:5])}). GomocupJudge expects executables at the root of the ZIP archive."
        )
    elif root_exes and nested_exes:
        warnings.append(
            f"Subdirectory executables found ({', '.join(nested_exes[:5])}); "
            "GomocupJudge only inspects the ZIP root directory."
        )

    return {
        "total_files": total_files,
        "uncompressed_bytes": uncompressed_bytes,
        "root_executables": root_exes,
        "nested_executables": nested_exes,
        "warnings": warnings,
    }


def pos_to_coord(x, y):
    return chr(ord("a") + x) + str(y + 1)


def build_board(seq, board_size):
    board = [[(0, 0) for _ in range(board_size)] for _ in range(board_size)]
    next_player_idx = len(seq) % 2
    for idx, (x, y) in enumerate(seq):
        move_player_idx = idx % 2
        color = 1 if (move_player_idx == next_player_idx) else 2
        board[x][y] = (idx + 1, color)
    return board


def safe_clean_engine(engine):
    if engine is None:
        return
    try:
        engine.clean()
    except Exception:
        pass


def run_rule_check(
    selected_exe,
    protocol,
    rule,
    board_size,
    timeout_turn,
    timeout_match,
    max_memory,
    tolerance,
    check_folder,
    sequence_str,
    rule_type,
):
    seq = str_to_pos(sequence_str)
    board = build_board(seq, board_size)
    cmd = selected_exe.replace("\\", "/")
    working_dir = os.path.dirname(selected_exe).replace("\\", "/")
    os.makedirs(check_folder, exist_ok=True)
    folder = check_folder.replace("\\", "/")

    engine = None
    t0 = time.time()
    try:
        proto_cls = old_protocol if protocol == "old" else new_protocol
        engine = proto_cls(
            cmd=cmd,
            board=board,
            timeout_turn=timeout_turn,
            timeout_match=timeout_match,
            max_memory=max_memory,
            game_type=1,
            rule=rule,
            folder=folder,
            working_dir=working_dir,
            tolerance=tolerance,
        )
        msg, x, y = engine.start()
        elapsed_ms = int((time.time() - t0) * 1000)

        if not (0 <= x < board_size and 0 <= y < board_size):
            return {
                "sequence": sequence_str,
                "check_type": rule_type,
                "passed": False,
                "move": f"({x},{y})",
                "expected": "valid board coordinate",
                "elapsed_ms": elapsed_ms,
                "message": f"Out-of-bounds move ({x},{y})",
            }

        if board[x][y][0] != 0:
            actual = pos_to_coord(x, y)
            return {
                "sequence": sequence_str,
                "check_type": rule_type,
                "passed": False,
                "move": actual,
                "expected": "empty square",
                "elapsed_ms": elapsed_ms,
                "message": f"Move {actual} is already occupied",
            }

        actual_move_str = pos_to_coord(x, y)
        if rule_type == "all":
            allowed = {(6, 7), (11, 7)}  # g8, l8
            passed = (x, y) in allowed
            expected_desc = "g8 or l8"
        elif rule_type == "standard_specific":
            allowed = {(5, 7), (9, 7)}  # f8, j8
            passed = (x, y) in allowed
            expected_desc = "f8 or j8"
        elif rule_type == "renju_specific":
            forbidden = (6, 8)  # g9
            passed = (x, y) != forbidden
            expected_desc = "not g9"
        elif rule_type == "caro_specific":
            allowed = {(5, 4), (5, 5), (5, 9), (5, 10)}  # f5, f6, f10, f11
            passed = (x, y) in allowed
            expected_desc = "f5, f6, f10, or f11"
        else:
            return {
                "sequence": sequence_str,
                "check_type": rule_type,
                "passed": False,
                "move": actual_move_str,
                "expected": "unknown",
                "elapsed_ms": elapsed_ms,
                "message": f"Unknown rule type check: {rule_type}",
            }

        return {
            "sequence": sequence_str,
            "check_type": rule_type,
            "passed": passed,
            "move": actual_move_str,
            "expected": expected_desc,
            "elapsed_ms": elapsed_ms,
            "message": (
                f"Move {actual_move_str} matches expected '{expected_desc}'"
                if passed
                else f"Move {actual_move_str} did not match expected '{expected_desc}'"
            ),
        }
    except Exception as e:
        elapsed_ms = int((time.time() - t0) * 1000)
        return {
            "sequence": sequence_str,
            "check_type": rule_type,
            "passed": False,
            "move": None,
            "expected": None,
            "elapsed_ms": elapsed_ms,
            "message": str(e),
        }
    finally:
        safe_clean_engine(engine)


def run_self_play(
    selected_exe,
    protocol,
    rule,
    board_size,
    timeout_turn,
    timeout_match,
    max_memory,
    tolerance,
    match_folder,
):
    folder_1 = os.path.join(match_folder, "f1").replace("\\", "/")
    folder_2 = os.path.join(match_folder, "f2").replace("\\", "/")
    os.makedirs(folder_1, exist_ok=True)
    os.makedirs(folder_2, exist_ok=True)

    base_opening = str_to_pos("b2e2e3")
    opening = [(board_size - 1 - x, board_size - 1 - y) for x, y in base_opening]
    cmd = selected_exe.replace("\\", "/")
    working_dir = os.path.dirname(selected_exe).replace("\\", "/")

    game = None
    t0 = time.time()
    try:
        game = ai_match(
            board_size=board_size,
            opening=opening,
            cmd_1=cmd,
            cmd_2=cmd,
            protocol_1=protocol,
            protocol_2=protocol,
            timeout_turn_1=timeout_turn,
            timeout_turn_2=timeout_turn,
            timeout_match_1=timeout_match,
            timeout_match_2=timeout_match,
            max_memory_1=max_memory,
            max_memory_2=max_memory,
            game_type=1,
            rule=rule,
            folder_1=folder_1,
            folder_2=folder_2,
            working_dir_1=working_dir,
            working_dir_2=working_dir,
            tolerance=tolerance,
            settings={},
            special_rule="",
        )
        _msg, _psq, result, endby = game.play()
        elapsed_ms = int((time.time() - t0) * 1000)
        if endby in (0, 1):
            return {
                "passed": True,
                "result": result,
                "endby": endby,
                "elapsed_ms": elapsed_ms,
                "message": f"Completed normally (result={result}, endby={endby})",
            }
        reason_map = {
            2: "Timeout (TLE)",
            3: "Illegal move coordinate",
        }
        return {
            "passed": False,
            "result": result,
            "endby": endby,
            "elapsed_ms": elapsed_ms,
            "message": reason_map.get(endby, f"Engine crash/error (endby={endby})"),
        }
    except Exception as e:
        elapsed_ms = int((time.time() - t0) * 1000)
        return {
            "passed": False,
            "result": None,
            "endby": None,
            "elapsed_ms": elapsed_ms,
            "message": f"Crash/Exception: {e}",
        }
    finally:
        if game is not None:
            safe_clean_engine(getattr(game, "engine_1", None))
            safe_clean_engine(getattr(game, "engine_2", None))


def default_report_path(zip_path, report_dir):
    stem = os.path.splitext(os.path.basename(zip_path))[0]
    filename = f"{stem}.compat_report.json"
    if report_dir:
        os.makedirs(report_dir, exist_ok=True)
        return os.path.abspath(os.path.join(report_dir, filename))
    return os.path.abspath(filename)


def test_archive(zip_path, selected_formats, args, is_os_64bit, supported_isa):
    zip_name = os.path.basename(zip_path)
    zip_size = os.path.getsize(zip_path)
    sha256_hex, md5_hex = compute_hashes(zip_path)
    max_memory = args.max_memory_mb * 1024 * 1024
    tolerance = args.tolerance_ms

    log("\n==================================================")
    log(f"Testing Archive: {zip_name}")
    log(f"Size: {zip_size} bytes | SHA256: {sha256_hex[:16]}... | MD5: {md5_hex}")
    log("==================================================")

    temp_root = tempfile.mkdtemp(prefix="gomocup_compat_")
    extract_dir = os.path.join(temp_root, "engine")
    work_dir = os.path.join(temp_root, "work")
    os.makedirs(extract_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    archive_info = {
        "filename": zip_name,
        "size_bytes": zip_size,
        "sha256": sha256_hex,
        "md5": md5_hex,
        "total_files": 0,
        "uncompressed_bytes": 0,
        "root_executables": [],
        "nested_executables": [],
        "suffix_analysis": [],
        "warnings": [],
    }
    format_reports = []

    try:
        log("Extracting ZIP archive safely...")
        extracted_meta = safe_extract_zip(zip_path, extract_dir)
        archive_info.update(extracted_meta)
        suffix_analysis = [
            parse_exe_suffixes(f) for f in archive_info["root_executables"]
        ]
        archive_info["suffix_analysis"] = suffix_analysis
        for w in archive_info["warnings"]:
            log(f"[WARNING] {w}")
        for sa in suffix_analysis:
            tags = [
                f"{k}={sa[k]}"
                for k in ("rule", "size", "arch", "isa")
                if sa[k] is not None
            ]
            tag_str = ", ".join(tags) if tags else "generic"
            canon_str = "canonical" if sa["is_canonical"] else "non-canonical"
            log(f"[SUFFIX] {sa['filename']} -> protocol={sa['protocol']}, {tag_str} ({canon_str})")
            for err in sa["errors"]:
                log(f"[SUFFIX ERROR] {err}")
            for w in sa["warnings"]:
                log(f"[SUFFIX WARNING] {w}")

        for fmt in selected_formats:
            name = fmt["name"]
            rule = fmt["rule"]
            board_size = fmt["board_size"]
            timeout_turn = fmt["timeout_turn"]
            timeout_match = fmt["timeout_match"]

            log(f"\n--- Testing format: {name} (Rule {rule}, Size {board_size}) ---")
            exe_path, protocol, sel_info = select_executable(
                extract_dir,
                rule,
                board_size,
                is_os_64bit,
                supported_isa=supported_isa,
                forced_exe=args.exe,
            )
            if not exe_path:
                err_msg = sel_info["error"] or "No matching executable found"
                log(f"Result for {name}: FAILED ({err_msg})")
                format_reports.append(
                    {
                        "name": name,
                        "rule": rule,
                        "board_size": board_size,
                        "timeout_turn_ms": timeout_turn,
                        "timeout_match_ms": timeout_match,
                        "selected_exe": None,
                        "protocol": None,
                        "selection": sel_info,
                        "passed": False,
                        "summary": err_msg,
                        "checks": [],
                        "self_play": None,
                    }
                )
                continue

            selected_name = os.path.basename(exe_path)
            log(f"Selected executable: {selected_name} (Protocol: {protocol})")
            if sel_info["fallback_used"]:
                log(
                    "[NOTE] No rule/size-specific executable matched; "
                    f"fell back to '{selected_name}'."
                )
            if sel_info["ambiguous_candidates"]:
                log(
                    "[WARNING] Multiple executables tied in selection score: "
                    f"{', '.join(sel_info['ambiguous_candidates'])}. "
                    f"GomocupJudge will typically pick '{selected_name}' by filename order."
                )

            fmt_work = os.path.join(work_dir, name)
            checks_out = []
            rule_checks_passed = True
            fail_summary = ""

            for idx, (seq_str, check_type) in enumerate(fmt["checks"]):
                log(f"Checking position rule: {seq_str} ({check_type})...")
                chk_folder = os.path.join(fmt_work, f"check_{idx}")
                chk_res = run_rule_check(
                    exe_path,
                    protocol,
                    rule,
                    board_size,
                    timeout_turn,
                    timeout_match,
                    max_memory,
                    tolerance,
                    chk_folder,
                    seq_str,
                    check_type,
                )
                checks_out.append(chk_res)
                status_str = "PASSED" if chk_res["passed"] else "FAILED"
                log(
                    f"Check status: {status_str} ({chk_res['message']}, {chk_res['elapsed_ms']}ms)"
                )
                if not chk_res["passed"]:
                    rule_checks_passed = False
                    fail_summary = f"Rule check failed: {chk_res['message']}"
                    break

            self_play_res = None
            if not rule_checks_passed:
                passed = False
                summary = fail_summary
            elif args.only_rule:
                passed = True
                summary = "Rule checks passed (self-play skipped)"
            else:
                log("Running self-play game...")
                sp_folder = os.path.join(fmt_work, "self_play")
                self_play_res = run_self_play(
                    exe_path,
                    protocol,
                    rule,
                    board_size,
                    timeout_turn,
                    timeout_match,
                    max_memory,
                    tolerance,
                    sp_folder,
                )
                status_str = "PASSED" if self_play_res["passed"] else "FAILED"
                log(
                    f"Self-play status: {status_str} "
                    f"({self_play_res['message']}, {self_play_res['elapsed_ms']}ms)"
                )
                passed = self_play_res["passed"]
                summary = (
                    "All tests passed"
                    if passed
                    else f"Self-play failed: {self_play_res['message']}"
                )

            format_reports.append(
                {
                    "name": name,
                    "rule": rule,
                    "board_size": board_size,
                    "timeout_turn_ms": timeout_turn,
                    "timeout_match_ms": timeout_match,
                    "selected_exe": selected_name,
                    "protocol": protocol,
                    "selection": sel_info,
                    "passed": passed,
                    "summary": summary,
                    "checks": checks_out,
                    "self_play": self_play_res,
                }
            )

    except Exception as e:
        log(f"\nAn error occurred during testing of {zip_name}: {e}")
        traceback.print_exc()
        done_names = {fr["name"] for fr in format_reports}
        for fmt in selected_formats:
            if fmt["name"] not in done_names:
                format_reports.append(
                    {
                        "name": fmt["name"],
                        "rule": fmt["rule"],
                        "board_size": fmt["board_size"],
                        "timeout_turn_ms": fmt["timeout_turn"],
                        "timeout_match_ms": fmt["timeout_match"],
                        "selected_exe": None,
                        "protocol": None,
                        "selection": None,
                        "passed": False,
                        "summary": f"Testing aborted: {e}",
                        "checks": [],
                        "self_play": None,
                    }
                )
    finally:
        log("\nCleaning up temporary files...")
        shutil.rmtree(temp_root, ignore_errors=True)
        log("Done.")

    passed_formats = [fr["name"] for fr in format_reports if fr["passed"]]
    failed_formats = [fr["name"] for fr in format_reports if not fr["passed"]]

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "tool_version": TOOL_VERSION,
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc)
        .replace(microsecond=0)
        .isoformat(),
        "environment": {
            "os": platform.system(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "is_64bit": is_os_64bit,
            "cpu_isa": sorted(
                supported_isa, key=lambda x: ISA_RANK.get(x, 0), reverse=True
            ),
            "python_version": platform.python_version(),
            "cpu_count": os.cpu_count(),
        },
        "test_config": {
            "mode": "only_rule" if args.only_rule else "full",
            "max_memory_bytes": max_memory,
            "tolerance_ms": tolerance,
            "forced_exe": args.exe,
        },
        "archive": archive_info,
        "formats": format_reports,
        "summary": {
            "passed_count": len(passed_formats),
            "failed_count": len(failed_formats),
            "total_count": len(format_reports),
            "passed_formats": passed_formats,
            "failed_formats": failed_formats,
        },
    }


def print_summary(reports, selected_formats):
    log("\n" + "=" * 90)
    log("Final Compatibility Report Summary")
    log("=" * 90)
    name_width = max(len("Engine Archive"), *(len(r["archive"]["filename"]) for r in reports))
    col_widths = {fmt["name"]: max(len(fmt["name"]), 6) for fmt in selected_formats}
    header_parts = [f"{'Engine Archive':<{name_width}}"] + [
        f"{fmt['name']:<{col_widths[fmt['name']]}}" for fmt in selected_formats
    ]
    header = " | ".join(header_parts)
    log(header)
    log("-" * len(header))
    for report in reports:
        by_name = {fr["name"]: fr for fr in report["formats"]}
        row_parts = [f"{report['archive']['filename']:<{name_width}}"]
        for fmt in selected_formats:
            fr = by_name.get(fmt["name"])
            status = "PASSED" if (fr and fr["passed"]) else "FAILED"
            row_parts.append(f"{status:<{col_widths[fmt['name']]}}")
        log(" | ".join(row_parts))
    log("=" * 90)


def main():
    parser = argparse.ArgumentParser(
        description="Gomocup Engine ZIP Compatibility Tester"
    )
    parser.add_argument(
        "zip_paths", nargs="+", help="Path(s) to engine .zip archive(s) to test"
    )
    parser.add_argument(
        "--only-rule",
        action="store_true",
        help="Only run rule-position checks and skip self-play matches",
    )
    parser.add_argument(
        "--formats",
        help="Comma-separated subset of formats to test "
        f"(available: {', '.join(f['name'] for f in FORMATS)})",
    )
    parser.add_argument(
        "--exe",
        help="Force testing a specific executable filename inside the ZIP root",
    )
    parser.add_argument(
        "-o",
        "--report-dir",
        help="Directory to save JSON compatibility report(s) (default: current directory)",
    )
    parser.add_argument(
        "--no-report",
        action="store_true",
        help="Do not write JSON compatibility report file(s)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 1 if any tested format fails",
    )
    parser.add_argument(
        "--require",
        help="Comma-separated formats that must pass (exit with code 1 if any fails)",
    )
    parser.add_argument(
        "--max-memory-mb",
        type=int,
        default=DEFAULT_MAX_MEMORY_BYTES // (1024 * 1024),
        help="Memory limit per engine process in MB (default: 1024)",
    )
    parser.add_argument(
        "--tolerance-ms",
        type=int,
        default=DEFAULT_TOLERANCE_MS,
        help="Extra grace period per turn in milliseconds (default: 5000)",
    )
    args = parser.parse_args()

    format_map = {f["name"].lower(): f for f in FORMATS}
    if args.formats:
        selected_formats = []
        for raw in args.formats.split(","):
            key = raw.strip().lower()
            if not key:
                continue
            if key not in format_map:
                log(
                    f"Error: Unknown format '{raw.strip()}'. "
                    f"Available: {', '.join(f['name'] for f in FORMATS)}"
                )
                sys.exit(2)
            fmt = format_map[key]
            if fmt not in selected_formats:
                selected_formats.append(fmt)
    else:
        selected_formats = FORMATS

    required_formats = set()
    if args.require:
        for raw in args.require.split(","):
            key = raw.strip().lower()
            if not key:
                continue
            if key not in format_map:
                log(
                    f"Error: Unknown required format '{raw.strip()}'. "
                    f"Available: {', '.join(f['name'] for f in FORMATS)}"
                )
                sys.exit(2)
            required_formats.add(format_map[key]["name"])

    if platform.system() != "Windows":
        log(
            "[WARNING] Gomocup engine archives contain Windows .exe binaries. "
            f"Running on {platform.system()} will likely fail without a compatible environment."
        )

    valid_paths = []
    for raw_path in args.zip_paths:
        abs_path = os.path.abspath(raw_path)
        if not os.path.isfile(abs_path):
            log(f"Warning: ZIP file not found at {abs_path}, skipping.")
        else:
            valid_paths.append(abs_path)

    if not valid_paths:
        log("Error: No valid ZIP files to test.")
        sys.exit(1)

    log("==================================================")
    log(f"Gomocup Engine ZIP Compatibility Tester v{TOOL_VERSION}")
    log("==================================================")
    log(f"Testing {len(valid_paths)} archive(s) across {len(selected_formats)} format(s).")

    is_os_64bit = platform.machine().endswith("64")
    supported_isa = detect_cpu_isa()
    isa_desc = (
        ", ".join(sorted(supported_isa, key=lambda x: ISA_RANK.get(x, 0), reverse=True))
        if supported_isa
        else "generic only"
    )
    log(f"Host: {platform.system()} {'64-bit' if is_os_64bit else '32-bit'} | CPU ISA: {isa_desc}")
    reports = []
    for zip_path in valid_paths:
        report = test_archive(zip_path, selected_formats, args, is_os_64bit, supported_isa)
        reports.append(report)
        if not args.no_report:
            report_path = default_report_path(zip_path, args.report_dir)
            with open(report_path, "w", encoding="utf-8") as f:
                json.dump(report, f, indent=2, ensure_ascii=False)
                f.write("\n")
            log(f"Saved JSON report: {report_path}")

    print_summary(reports, selected_formats)

    if args.strict:
        if any(r["summary"]["failed_count"] > 0 for r in reports):
            sys.exit(1)
    if required_formats:
        for report in reports:
            by_name = {fr["name"]: fr["passed"] for fr in report["formats"]}
            missing = [n for n in required_formats if not by_name.get(n, False)]
            if missing:
                log(
                    f"Required format check failed for {report['archive']['filename']}: "
                    f"{', '.join(sorted(missing))}"
                )
                sys.exit(1)


if __name__ == "__main__":
    main()
