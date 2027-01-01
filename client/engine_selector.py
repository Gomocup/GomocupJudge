"""Shared executable selection and suffix validation for GomocupJudge.

Canonical executable naming convention:
    [pbrain-]<EngineName>[_<rule>[-<size>]][_<arch>][_<isa>].exe

Components (all suffixes optional; '-' is also accepted as a separator before
<arch>/<isa> for backward compatibility with existing submissions):
    - rule: freestyle | standard | renju | caro
    - size: 15 | 20
    - arch: 64 (aliases: x64, amd64, trailing non-digit + '64') | 32 (aliases: x86)
    - isa:  avx512 (aliases: avx-512, avx512f)
            avx2
            avx
            sse42 (aliases: sse4.2, sse4_2, sse4)
            sse41 (aliases: sse4.1, sse4_1)
            sse2
"""

import ctypes
import os
import platform
import re
import subprocess

VALID_RULES = ("freestyle", "standard", "renju", "caro")
VALID_SIZES = ("15", "20")

# Ranked from lowest to highest capability.
ISA_RANK = {
    None: 0,
    "sse2": 1,
    "sse41": 2,
    "sse42": 3,
    "avx": 4,
    "avx2": 5,
    "avx512": 6,
}

# Canonical token aliases (checked on lowercased trailing tokens).
ISA_ALIASES = {
    "avx512": ("avx512", True),
    "avx512f": ("avx512", False),
    "avx-512": ("avx512", False),
    "avx2": ("avx2", True),
    "avx": ("avx", True),
    "sse42": ("sse42", True),
    "sse4.2": ("sse42", False),
    "sse4_2": ("sse42", False),
    "sse4": ("sse42", False),
    "sse41": ("sse41", True),
    "sse4.1": ("sse41", False),
    "sse4_1": ("sse41", False),
    "sse2": ("sse2", True),
}

ARCH_ALIASES = {
    "64": ("64", True),
    "x64": ("64", False),
    "amd64": ("64", False),
    "32": ("32", True),
    "x86": ("32", False),
}

# Hints for malformed/typo suffix warnings.
SUSPICIOUS_SUFFIX_RE = re.compile(
    r"^(avx.*|sse.*|bmi.*|popcnt.*|neon.*|fma.*|win\d*|linux\d*|amd\d*|i[3-6]86|x\d+|v[234])$"
)

SAFE_EXE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def detect_cpu_isa():
    """Detect supported x86 SIMD instruction sets on the host machine.

    Returns a set of canonical ISA tags from:
        {"sse2", "sse41", "sse42", "avx", "avx2", "avx512"}
    If detection fails, returns an empty set (only generic binaries match).
    """
    supported = set()
    system = platform.system()
    if system == "Windows":
        try:
            k32 = ctypes.windll.kernel32
            feature_map = [
                (10, "sse2"),    # PF_XMMI64_INSTRUCTIONS_AVAILABLE
                (37, "sse41"),   # PF_SSE4_1_INSTRUCTIONS_AVAILABLE
                (38, "sse42"),   # PF_SSE4_2_INSTRUCTIONS_AVAILABLE
                (39, "avx"),     # PF_AVX_INSTRUCTIONS_AVAILABLE
                (40, "avx2"),    # PF_AVX2_INSTRUCTIONS_AVAILABLE
                (41, "avx512"),  # PF_AVX512F_INSTRUCTIONS_AVAILABLE
            ]
            for fid, tag in feature_map:
                if k32.IsProcessorFeaturePresent(fid):
                    supported.add(tag)
        except Exception:
            pass
    elif system == "Linux":
        try:
            with open("/proc/cpuinfo", "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if line.lower().startswith("flags"):
                        flags = set(line.split(":", 1)[1].strip().lower().split())
                        if "sse2" in flags:
                            supported.add("sse2")
                        if "sse4_1" in flags:
                            supported.add("sse41")
                        if "sse4_2" in flags:
                            supported.add("sse42")
                        if "avx" in flags:
                            supported.add("avx")
                        if "avx2" in flags:
                            supported.add("avx2")
                        if "avx512f" in flags:
                            supported.add("avx512")
                        break
        except Exception:
            pass
    elif system == "Darwin":
        try:
            out = subprocess.check_output(
                ["sysctl", "-n", "machdep.cpu.features", "machdep.cpu.leaf7_features"],
                stderr=subprocess.DEVNULL,
                universal_newlines=True,
            ).lower()
            flags = set(out.split())
            if "sse2" in flags:
                supported.add("sse2")
            if "sse4.1" in flags:
                supported.add("sse41")
            if "sse4.2" in flags:
                supported.add("sse42")
            if "avx1.0" in flags or "avx" in flags:
                supported.add("avx")
            if "avx2" in flags:
                supported.add("avx2")
            if "avx512f" in flags:
                supported.add("avx512")
        except Exception:
            pass
    return supported


def target_rule_name(rule):
    if rule & 4:
        return "renju"
    if rule & 8:
        return "caro"
    if rule & 1:
        return "standard"
    return "freestyle"


def _strip_last_token(text):
    """Split off the last '_' or '-' delimited token from text.

    Also handles legacy 'avx-512' as a single trailing token.
    Returns (prefix, sep, token) or (text, '', '').
    """
    low = text.lower()
    for compound in ("_avx-512", "-avx-512"):
        if low.endswith(compound):
            return text[: -len(compound)], compound[0], "avx-512"

    m = re.search(r"([_-])([^_-]+)$", text)
    if not m:
        return text, "", ""
    return text[: m.start()], m.group(1), m.group(2)


def parse_exe_suffixes(filename):
    """Parse executable filename according to the Gomocup suffix standard.

    Returns a dict with:
        filename, protocol, rule, size, arch, isa,
        is_canonical, warnings, errors
    """
    basename = os.path.basename(filename)
    stem, ext = os.path.splitext(basename)
    low_stem = stem.lower()
    protocol = "new" if low_stem.startswith("pbrain") else "old"

    warnings = []
    errors = []
    rule = None
    size = None
    arch = None
    isa = None
    seen_order = []  # track right-to-left suffix order for canonical order check
    non_canonical = False

    if not SAFE_EXE_NAME_RE.match(basename):
        warnings.append(
            f"Filename '{basename}' contains characters outside [A-Za-z0-9._-]."
        )
    if ext.lower() != ".exe":
        warnings.append(f"Filename '{basename}' does not have a .exe extension.")

    # Peel recognized suffixes from the right side.
    cur = low_stem
    while True:
        prefix, sep, tok = _strip_last_token(cur)
        if not sep:
            # Handle legacy compact trailing '64' (e.g. pbrain-embryo64.exe)
            # Only treat as arch=64 if preceded by a non-digit character so
            # names like 'pbrain-bot640.exe' or 'pbrain-v264.exe' aren't misread.
            if arch is None and re.search(r"[^0-9_-]64$", cur):
                arch = "64"
                seen_order.append("arch")
                non_canonical = True
                warnings.append(
                    f"'{basename}': compact '64' suffix is legacy; canonical form is '_64'."
                )
            break

        if tok in ISA_ALIASES:
            canon, is_canon = ISA_ALIASES[tok]
            if isa is not None:
                errors.append(
                    f"'{basename}': duplicate or conflicting ISA suffix '{sep}{tok}'."
                )
            else:
                isa = canon
                seen_order.append("isa")
            if not is_canon or sep != "_":
                non_canonical = True
                warnings.append(
                    f"'{basename}': non-canonical ISA suffix '{sep}{tok}'; recommended form is '_{canon}'."
                )
            cur = prefix
            continue

        if tok in ARCH_ALIASES:
            canon, is_canon = ARCH_ALIASES[tok]
            if arch is not None:
                errors.append(
                    f"'{basename}': duplicate or conflicting arch suffix '{sep}{tok}'."
                )
            else:
                arch = canon
                seen_order.append("arch")
            if not is_canon or sep != "_":
                non_canonical = True
                warnings.append(
                    f"'{basename}': non-canonical arch suffix '{sep}{tok}'; recommended form is '_{canon}'."
                )
            cur = prefix
            continue

        # Check _{rule}-{size} (e.g. _renju-15)
        matched_rs = False
        for r in VALID_RULES:
            for s in VALID_SIZES:
                rs = f"_{r}-{s}"
                if cur.endswith(rs):
                    if rule is not None or size is not None:
                        errors.append(
                            f"'{basename}': duplicate or conflicting rule/size suffix '{rs}'."
                        )
                    else:
                        rule = r
                        size = s
                        seen_order.append("size")
                        seen_order.append("rule")
                    cur = cur[: -len(rs)]
                    matched_rs = True
                    break
            if matched_rs:
                break
        if matched_rs:
            continue

        if tok in VALID_RULES:
            if rule is not None:
                errors.append(
                    f"'{basename}': duplicate or conflicting rule suffix '{sep}{tok}'."
                )
            else:
                rule = tok
                seen_order.append("rule")
            if sep != "_":
                non_canonical = True
                warnings.append(
                    f"'{basename}': use '_{tok}' instead of '{sep}{tok}' for rule suffix."
                )
            cur = prefix
            continue

        if tok in VALID_SIZES:
            if size is not None:
                errors.append(
                    f"'{basename}': duplicate or conflicting size suffix '{sep}{tok}'."
                )
            else:
                size = tok
                seen_order.append("size")
            if sep != "_":
                non_canonical = True
                warnings.append(
                    f"'{basename}': use '_{tok}' instead of '{sep}{tok}' for board size suffix."
                )
            cur = prefix
            continue

        # Stop peeling once we hit a non-suffix token.
        # Handle legacy compact trailing '64' (e.g. pbrain-embryo64.exe) only if
        # preceded by a non-digit character so names like 'bot640' aren't misread.
        if arch is None and re.search(r"[^0-9_-]64$", tok):
            arch = "64"
            seen_order.append("arch")
            non_canonical = True
            warnings.append(
                f"'{basename}': compact '64' suffix is legacy; canonical form is '_64'."
            )
            cur = cur[:-2]
            continue

        # Warn if the trailing token looks like a misspelled/unsupported suffix.
        if SUSPICIOUS_SUFFIX_RE.match(tok):
            warnings.append(
                f"'{basename}': unrecognized trailing suffix '{sep}{tok}'. "
                "Supported suffixes: _<rule>[-<size>] (_freestyle/_standard/_renju/_caro, -15/-20), "
                "_64/_32, _avx512/_avx2/_avx/_sse42/_sse41/_sse2."
            )
        break

    # Verify left-to-right canonical order: rule -> size -> arch -> isa.
    rank_map = {"rule": 0, "size": 1, "arch": 2, "isa": 3}
    left_to_right = list(reversed(seen_order))
    order_ranks = [rank_map[k] for k in left_to_right]
    if order_ranks != sorted(order_ranks):
        non_canonical = True
        warnings.append(
            f"'{basename}': suffix order is non-canonical; recommended order is "
            "'_<rule>[-<size>][_<arch>][_<isa>].exe'."
        )

    return {
        "filename": basename,
        "protocol": protocol,
        "rule": rule,
        "size": size,
        "arch": arch,
        "isa": isa,
        "is_canonical": (not non_canonical and not errors),
        "warnings": warnings,
        "errors": errors,
    }


def select_executable(
    extracted_dir,
    rule,
    board_size,
    is_os_64bit,
    supported_isa=None,
    forced_exe=None,
):
    """Select the best root-level .exe matching rule, board size, OS arch, and CPU ISA.

    Returns (full_path_or_None, protocol_or_None, info_dict).
    """
    if supported_isa is None:
        supported_isa = detect_cpu_isa()
    supported_isa = {s.lower() for s in supported_isa}

    root_exes = sorted(
        f
        for f in os.listdir(extracted_dir)
        if os.path.isfile(os.path.join(extracted_dir, f)) and f.lower().endswith(".exe")
    )

    info = {
        "fallback_used": False,
        "ambiguous_candidates": [],
        "forced": False,
        "parsed_candidates": [parse_exe_suffixes(f) for f in root_exes],
        "selected_parsed": None,
        "supported_isa": sorted(supported_isa, key=lambda x: ISA_RANK.get(x, 0), reverse=True),
        "error": None,
    }

    if not root_exes:
        info["error"] = "No executable (.exe) found at the root of the ZIP archive"
        return None, None, info

    if forced_exe is not None:
        forced_lower = os.path.basename(forced_exe).lower()
        matches = [f for f in root_exes if f.lower() == forced_lower]
        if not matches:
            info["error"] = f"Requested executable '{forced_exe}' not found at ZIP root"
            return None, None, info
        selected = matches[0]
        parsed = parse_exe_suffixes(selected)
        info["forced"] = True
        info["selected_parsed"] = parsed
        return os.path.join(extracted_dir, selected), parsed["protocol"], info

    if len(root_exes) == 1:
        selected = root_exes[0]
        parsed = parse_exe_suffixes(selected)
        info["selected_parsed"] = parsed
        return os.path.join(extracted_dir, selected), parsed["protocol"], info

    # Prefer pbrain-* (new protocol) over non-pbrain (old file-based protocol).
    parsed_all = info["parsed_candidates"]
    pbrain_list = [p for p in parsed_all if p["protocol"] == "new"]
    candidates_parsed = pbrain_list if pbrain_list else parsed_all

    t_rule = target_rule_name(rule)
    t_size = str(board_size)

    def score(p, ignore_rule_size=False):
        if ignore_rule_size:
            compat = 1
        else:
            fr, fs = p["rule"], p["size"]
            if fr is not None and fr != t_rule:
                compat = 0
            elif fs is not None and fs != t_size:
                compat = 0
            elif fr == t_rule and fs == t_size:
                compat = 4
            elif fr == t_rule:
                compat = 3
            elif fs == t_size:
                compat = 2
            else:
                compat = 1

        arch = p["arch"]
        if is_os_64bit:
            arch_ok = 1
            arch_rank = 2 if arch == "64" else (1 if arch is None else 0)
        else:
            arch_ok = 0 if arch == "64" else 1
            arch_rank = 2 if arch == "32" else (1 if arch is None else 0)

        isa = p["isa"]
        if isa is None:
            isa_ok = 1
            isa_rank = 0
        elif isa in supported_isa:
            isa_ok = 1
            isa_rank = ISA_RANK.get(isa, 0)
        else:
            isa_ok = 0
            isa_rank = -1

        return (compat, arch_ok, isa_ok, arch_rank, isa_rank)

    scored = [(score(p), p) for p in candidates_parsed]
    if max(s[0] for s, _ in scored) == 0:
        info["fallback_used"] = True
        scored = [(score(p, ignore_rule_size=True), p) for p in candidates_parsed]

    scored.sort(key=lambda x: x[0], reverse=True)
    best_score = scored[0][0]
    tied = [p["filename"] for s, p in scored if s == best_score]
    if len(tied) > 1:
        info["ambiguous_candidates"] = tied

    selected_parsed = scored[0][1]
    info["selected_parsed"] = selected_parsed
    return (
        os.path.join(extracted_dir, selected_parsed["filename"]),
        selected_parsed["protocol"],
        info,
    )
