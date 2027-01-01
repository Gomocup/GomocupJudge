# Gomocup Tools

Utilities for testing and preparing engine submissions for Gomocup.

## Engine Compatibility Tester (`tools/test_zip_rules.py`)

Run this script before submitting an engine `.zip` archive to verify archive layout, protocol compliance, rule support across tournament categories, and optional self-play stability. It generates a JSON compatibility report bound to the archive's SHA-256 and MD5 hashes.

### Prerequisites
- Python 3.8+
- `psutil` (`pip install psutil`)
- Windows (to run standard `.exe` engine submissions)

### Usage

```bash
# Full check (rule positions + self-play) and generate JSON report
python tools/test_zip_rules.py path/to/MyEngine.zip

# Fast check (rule positions only, skip self-play)
python tools/test_zip_rules.py --only-rule path/to/MyEngine.zip

# Test only specific categories and save report to a chosen directory
python tools/test_zip_rules.py --formats Freestyle15,Standard --report-dir reports path/to/MyEngine.zip

# Force a specific executable when a ZIP contains multiple binaries (e.g. AVX2 vs AVX-512)
python tools/test_zip_rules.py --exe pbrain-myengine.exe path/to/MyEngine.zip

# Require specific formats to pass (non-zero exit code if any required format fails)
python tools/test_zip_rules.py --require Freestyle,Standard path/to/MyEngine.zip
```

### Formats Checked
| Format | Rule ID | Board Size | Time Limit (turn / match) | Checks |
| --- | :---: | :---: | :---: | --- |
| `Freestyle` | `0` | `20` | `30s / 180s` | Immediate win + self-play |
| `Fastgame` | `0` | `20` | `5s / 100s` | Immediate win + self-play |
| `Freestyle15` | `0` | `15` | `30s / 180s` | Immediate win + self-play |
| `Standard` | `1` | `15` | `30s / 180s` | Immediate win + overline defense + self-play |
| `Renju` | `4` | `15` | `30s / 180s` | Immediate win + 3-3 foul avoidance + self-play |
| `Caro` | `9` | `15` | `30s / 180s` | Immediate win + blocked-5 defense + self-play |

### Executable Naming & Suffix Standard

When a ZIP archive provides multiple binaries (for different rules, board sizes, bitness, or CPU instruction sets), `GomocupJudge` (`client/engine_selector.py`) selects the best match using this canonical suffix convention:

```text
[pbrain-]<EngineName>[_<rule>[-<size>]][_<arch>][_<isa>].exe
```

All suffixes are optional, ordered left-to-right:
1. **Protocol prefix**: `pbrain-` for the new pipe protocol; omit for the legacy file-based protocol.
2. **Rule / Board Size**:
   - `_freestyle`, `_standard`, `_renju`, `_caro`
   - `_15`, `_20`
   - Combined: e.g. `_renju-15`, `_standard-20`
3. **Architecture**:
   - `_64` (legacy aliases accepted with warning: `_x64`, `-64`, `-x64`, `64`)
   - `_32` (legacy alias: `_x86`)
4. **CPU ISA / SIMD Extension**:
   - `_avx512` (legacy aliases accepted with warning: `_avx-512`, `-avx512`, `_avx512f`)
   - `_avx2`
   - `_avx`
   - `_sse42` (legacy aliases: `_sse4.2`, `_sse4_2`, `_sse4`)
   - `_sse41` (legacy aliases: `_sse4.1`, `_sse4_1`)
   - `_sse2`

Examples:
- `pbrain-MyEngine.exe` — generic binary
- `pbrain-MyEngine_64.exe` and `pbrain-MyEngine_32.exe` — 64-bit / 32-bit builds
- `pbrain-MyEngine_64_avx512.exe` and `pbrain-MyEngine_64.exe` — AVX-512 build (picked automatically only when the host CPU and OS support AVX-512F; otherwise falls back to `pbrain-MyEngine_64.exe`)
- `pbrain-MyEngine_renju-15_64_avx2.exe` — Renju 15×15 64-bit AVX2 build

Selection priority: `rule/size compatibility` → `OS architecture compatibility` → `host CPU ISA support` (unsupported ISA binaries are never chosen over supported/generic ones) → `64-bit over 32-bit` → `highest supported ISA tier`.

### Notes for Participants
- Place all `.exe` files at the **root** of the ZIP archive (not inside a nested subfolder).
- Name new-protocol (pipe) engines starting with `pbrain-` and use only characters `A-Z`, `a-z`, `0-9`, `-`, `_`, `.`.
- `tools/test_zip_rules.py` validates your executable suffixes and warns about non-canonical aliases, typos, duplicate suffixes, or tied candidates.
- Note that client-side reports are for self-checking; organizers should still verify submissions server-side against the archive's SHA-256 hash.
