# gomocup

Official Python toolkit for **Gomocup** (the international computer Gomoku, Renju, and Caro AI tournament).

This repository hosts both:
1. The **`gomocup`** pure-Python PyPI package (`src/gomocup/`), designed as an umbrella toolkit for Gomocup utilities — starting with engine ZIP validation, CPU ISA-aware executable selection, Gomocup protocol drivers, match refereeing, and Renju forbidden-move checking.
2. The **GomocupJudge** distributed tournament server and client (`server/`, `client/`) used to run live Gomocup tournaments and publish crosstables to [live.gomocup.org](https://live.gomocup.org).

> **Running a live tournament?** See the complete step-by-step **[Organizer & AI Agent Operations Guide](doc/ORGANIZER_GUIDE.md)** for setting up a season on Gomocup Live v2, issuing Ingest Tokens, configuring multi-division tournaments, binding CPU cores, and verifying live streaming.

---

## Installation

### From PyPI (recommended for participants & tool users)
```bash
pip install gomocup
```

Optional extras:
```bash
pip install "gomocup[server]"   # adds paramiko for remote SSH upload in GomocupJudge server
pip install "gomocup[test]"     # adds pytest for running unit tests
```

### From source (development)
```bash
git clone https://github.com/Gomocup/GomocupJudge.git
cd GomocupJudge
python -m pip install -e ".[test]"
```

**Requirements:** Python **3.9+**, `psutil>=5.8`. Running Windows `.exe` engine submissions requires Windows (or a compatible environment).

---

## CLI Quick Start

Once installed, the unified `gomocup` CLI and standalone `gomocup-test-zip` shortcut are available:

```bash
# Check installed version
gomocup version

# Inspect detected x86 SIMD instruction sets on this machine
gomocup cpu-isa
gomocup cpu-isa --json

# Validate one or more engine executable filenames against the suffix standard
gomocup check-suffix pbrain-MyEngine_renju-15_64_avx512.exe pbrain-figrid-avx512.exe

# Validate an engine submission ZIP (rule checks + self-play + JSON report)
gomocup test-zip path/to/MyEngine.zip
gomocup-test-zip --only-rule path/to/MyEngine.zip

# Test specific formats only and enforce required categories (useful in CI)
gomocup test-zip --formats Freestyle15,Standard --require Freestyle15 path/to/MyEngine.zip

# Launch visual Web Studio (configure/start server & clients, live boards, standings & replay)
gomocup ui
gomocup ui --web-port 8080 --no-open

# Launch tournament server & multi-client pools (with CPU affinity)
# Server enables its built-in live web viewer on http://127.0.0.1:8080/ by default (--no-web to disable)
gomocup server example 50007
gomocup server example 50007 --web-host 0.0.0.0 --web-port 8080 --live-url https://live.gomocup.org --season-year 2027
gomocup clients --host localhost --port 50007 -n 4 --cores 0,2,4,6 --dir ./work

# Connect 4 clients to a remote server, 2 cores each
gomocup clients --host 192.168.1.10 --port 50007 -n 4 --cores-per-client 2 --dir ./work

# Connect a pipe-protocol AI to Renju Caffe (Gomocup Unlimited Swap2 tournament)
gomocup renjucaffe --host https://games.renjucaffe.com/ --name MyEngine_bot --key <BOT_KEY> --ai path/to/pbrain-MyEngine.exe
```

> Backward-compatible repo launchers remain available: `python tools/test_zip_rules.py ...`.
> You can also run `python -m gomocup server ...` or `python -m gomocup clients ...` without installing console scripts.

### Common `clients` Options (Multi-Client Launcher with CPU Affinity)
| Flag | Description |
| --- | --- |
| `--host <HOST>` | Server IP/hostname (default: `localhost`). |
| `--port <PORT>` | Server TCP port (default: `50007`). |
| `-n, --count <N>` | Number of isolated client processes to start (`client_0`, `client_1`, ...). |
| `--dir <DIR>` | Base working directory for client caches and match folders. |
| `--affinity auto\|none` | Automatically bind CPU cores via `psutil`, or disable binding (default: `auto`). |
| `--cores <SPEC>` | Explicit core pool (e.g. `0,2,4,6` or `0-7`), useful for avoiding Hyper-Threading siblings. |
| `--cores-per-client <K>` | Logical CPU cores assigned to each client (default: `1`). |
| `--allow-oversubscribe` | Allow wrapping core assignments if `count * cores-per-client > len(cores)`. |
| `--rule <RULE>` | Optional special rule passed to `client.py` (e.g. `swap2`). |
| `--blacklist <LIST>` | Optional comma-separated engine blacklist passed to `client.py`. |
| `--debug` | Enable debug logging on all clients. |
| `--stagger <SEC>` | Delay between starting consecutive clients (default: `0.2`). |
| `--dry-run` | Print planned commands, directories, and CPU bindings without launching. |

On Windows and Linux, spawned engine subprocesses inherit each client's CPU affinity mask. Press `Ctrl+C` to cleanly stop all launched clients and their child engines.

### Common `test-zip` Options
| Flag | Description |
| --- | --- |
| `--only-rule` | Run rule-position checks only and skip self-play games. |
| `--formats <list>` | Comma-separated subset (`Freestyle`, `Fastgame`, `Freestyle15`, `Standard`, `Renju`, `Caro`). |
| `--exe <name>` | Force testing a specific root-level `.exe` inside the ZIP. |
| `-o, --report-dir <dir>` | Directory for generated `<engine>.compat_report.json` report(s). |
| `--no-report` | Do not write JSON report files. |
| `--require <list>` | Exit with code `1` if any listed required format fails. |
| `--strict` | Exit with code `1` if any tested format fails. |
| `--max-memory-mb <N>` | Memory limit per engine process in MB (default: `1024`). |
| `--tolerance-ms <N>` | Extra turn grace period in ms (default: `5000`). |

---

## Python API Quick Start

### 1. Protocol & Rule Helpers (`gomocup.protocol`)
```python
from gomocup.protocol import check_forbid, pos_to_str, psq_to_psq, str_to_pos

coords = str_to_pos("h8h9i8i9")   # [(7, 7), (7, 8), (8, 7), (8, 8)]
assert pos_to_str(coords) == "h8h9i8i9"

# Renju forbidden-move check (15x15 board: 0=empty, 1=black, 2=white)
board = [[0] * 15 for _ in range(15)]
for i, (x, y) in enumerate(str_to_pos("h8h9i7i9h10i6i11i12")):
    board[x][y] = 1 if i % 2 == 0 else 2
assert check_forbid(board, 6, 8) is True  # g9 is a 3-3 foul
```

### 2. CPU ISA Detection & Executable Selection (`gomocup.judge`)
```python
from gomocup.judge import detect_cpu_isa, parse_exe_suffixes, select_executable

print(detect_cpu_isa())  # e.g. {'sse2', 'sse41', 'sse42', 'avx', 'avx2', 'avx512'}
print(parse_exe_suffixes("pbrain-MyEngine_renju-15_64_avx512.exe"))

exe_path, protocol, info = select_executable(
    extracted_dir="./my_engine",
    rule=4,           # 0=Freestyle, 1=Standard, 4=Renju, 9=Caro
    board_size=15,
    is_os_64bit=True,
)
```

### 3. Running a Match Between Two Engines (`gomocup.judge`)
```python
from gomocup.judge import ai_match
from gomocup.protocol import str_to_pos

game = ai_match(
    board_size=15,
    opening=str_to_pos("h8h9i8"),
    cmd_1="path/to/pbrain-engineA.exe",
    cmd_2="path/to/pbrain-engineB.exe",
    protocol_1="new",
    protocol_2="new",
    timeout_turn_1=5000,
    timeout_turn_2=5000,
    timeout_match_1=120000,
    timeout_match_2=120000,
    max_memory_1=1024 * 1024 * 1024,
    max_memory_2=1024 * 1024 * 1024,
    game_type=1,
    rule=0,
    folder_1="./work/a",
    folder_2="./work/b",
    working_dir_1="path/to",
    working_dir_2="path/to",
    tolerance=5000,
)
msg, psq, result, endby = game.play()
```

---

## Executable Naming & Suffix Standard

When a submission ZIP includes multiple builds, `gomocup` selects the best root-level `.exe` using:

```text
[pbrain-]<EngineName>[_<rule>[-<size>]][_<arch>][_<isa>].exe
```

- **Protocol prefix:** `pbrain-` for the new pipe protocol; omit for the legacy file-based protocol.
- **Rule / size:** `_freestyle`, `_standard`, `_renju`, `_caro`, `_15`, `_20` (combined e.g. `_renju-15`).
- **Architecture:** `_64` or `_32` (legacy aliases `_x64`, `-64`, `-x64`, `_x86`, trailing `64` accepted with warning).
- **CPU ISA:** `_avx512`, `_avx2`, `_avx`, `_sse42`, `_sse41`, `_sse2` (legacy aliases `-avx512`, `_avx-512`, `_avx512f`, `_sse4` accepted with warning).

Selection priority: `rule/size compatibility` → `OS architecture compatibility` → `host CPU ISA support` (unsupported ISA binaries are never chosen over supported/generic ones) → `64-bit over 32-bit` → `highest supported ISA tier`.

---

## Syncing Live Games & Replays to Gomocup Live v2 (API Key Setup)

`GomocupJudge` syncs active boards, finished replays, and standings to **Gomocup Live v2** over **HTTPS JSON (+ Gzip batching)** with a local persistent SQLite outbox (`result/<division>/live_sync.sqlite3`) so no replays are ever lost across network outages or restarts.

> **Important (Remember before each tournament!):** `GomocupJudge` has no central database of API keys — tokens are **created and managed inside Gomocup Live's Django Admin** (`https://live.gomocup.org/admin/` → **Gomocup Live → Ingest Tokens**). A token's plaintext secret (`gcl_...`) is displayed **only once** upon creation (only its SHA-256 hash is stored on the server).

### Step 1: Issue a Token on Gomocup Live
1. Log in to `https://live.gomocup.org/admin/`.
2. Open **Ingest Tokens → Add Ingest Token**, give it a label (e.g., `2027-Cluster`), optionally restrict it to a season, divisions, or IP allowlist, and save.
3. Copy the one-time `gcl_...` secret shown in the banner.

### Step 2: Configure `GomocupJudge`
Choose either option (both support multiple parallel divisions uploading concurrently — divisions are created automatically on Live without creating remote folders manually):

- **Option A — Environment variable + CLI flags (recommended, avoids storing secrets in config files):**
  ```bash
  # PowerShell
  $env:GOMOCUP_LIVE_TOKEN = "gcl_..."
  gomocup server Freestyle15_1 50007 --live-url https://live.gomocup.org --season-year 2027
  ```
- **Option B — `server/remote/<name>.txt`** (referenced by `remote = <name>` in your tournament `.txt`; see `server/remote/example_live.txt`):
  ```ini
  live_url = https://live.gomocup.org
  live_token = gcl_...
  season_year = 2027
  ```

*(Legacy SFTP upload via `paramiko` remains available as a non-default fallback when `host`/`username`/`password` are configured in `remote/*.txt` without `live_url`.)*

---

## Unlimited Tournament Bridge: `gomocup renjucaffe`

Participants in the hardware-unlimited **Swap2** tournament on [Renju Caffe](https://games.renjucaffe.com/) can connect any Gomocup pipe-protocol engine (`pbrain-*`) directly with the built-in zero-dependency bridge (modernized replacement for the legacy `wrapper21/client.py` script):

```bash
pip install -U gomocup
gomocup renjucaffe --host https://games.renjucaffe.com/ --name MyEngine_bot --key <BOT_KEY> --ai path/to/pbrain-MyEngine.exe
```

You can also pass the key via environment variable `RENJUCAFFE_BOT_KEY` instead of `--key`. Optional flags include `--board-size` (default `15`), `--rule` (default `1`), `--timeout-turn`, `--timeout-match`, `--max-memory`, `--cwd`, and `--poll-interval`.

---

## Repository Structure

```text
├── src/gomocup/            # Installable `gomocup` PyPI package (single source of truth)
│   ├── cli.py              # Unified `gomocup` CLI dispatcher
│   ├── protocol/           # Coordinates, PSQ formatting, Renju forbidden-move check
│   ├── judge/              # Protocol drivers, ai_match referee, engine_selector, sandbox, live_sync
│   ├── bridge/             # External platform bridges (`gomocup renjucaffe` for Unlimited Swap2)
│   ├── validator/          # Engine ZIP validator & JSON compatibility report generator
│   └── web/                # Zero-dependency live web dashboard & visual launcher studio (`gomocup ui`)
├── tests/                  # pytest unit test suite
├── client/                 # Distributed match client + backward-compatible shims
├── server/                 # Tournament server, BayesElo integration, crosstable generator
├── tools/                  # Backward-compatible launcher & validator docs
├── doc/                    # Protocol specification (GomocupProtocol.md)
├── BayesElo/               # Remi Coulom's BayesElo C++ source & binary
├── .github/workflows/      # CI tests + PyPI release publishing (Trusted Publishing)
├── LICENSE                 # GNU GPL v3.0 or later (GPL-3.0-or-later)
├── pyproject.toml          # Packaging & build configuration (pure-Python universal wheel)
└── AGENTS.md               # Guide for AI coding agents working on this repository
```

Detailed component guides:
- **[Tournament Server Documentation](server/README.md)**
- **[Match Client Documentation](client/README.md)**
- **[Engine Validator & Suffix Guide](tools/README.md)**
- **[Gomocup AI Protocol Specification](doc/GomocupProtocol.md)**
- **[AI Agent Guide](AGENTS.md)**

---

## Running Tests & Publishing Releases

```bash
# Run unit tests
PYTHONPATH=src python -m pytest tests/ -v

# Build source distribution & universal wheel (pure Python: py3-none-any)
python -m build
python -m twine check dist/*
```

Publishing to PyPI is automated via `.github/workflows/publish.yml`:
1. Bump `__version__` in `src/gomocup/__init__.py` following **SemVer (`MAJOR.MINOR.PATCH`)** — `PATCH` for bug fixes/docs, `MINOR` for backward-compatible features or new subtools, `MAJOR` for breaking API/CLI/report-schema changes (PEP 440 pre-releases like `0.2.0rc1` are allowed).
2. Commit and push to `master`.
3. Create and publish a GitHub Release tagged `v<version>` (matching `__version__`).
4. GitHub Actions runs `pytest`, builds the sdist and universal wheel, checks metadata with `twine`, and uploads to PyPI via Trusted Publishing (OIDC).

> Note: Because `gomocup` is pure Python with no C/C++ extensions, only a single `py3-none-any.whl` and `.tar.gz` sdist are built—no multi-OS / multi-Python wheel matrix is required.
