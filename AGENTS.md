# AGENTS.md

Concise guide for AI coding agents working in this repository (`GomocupJudge` / `gomocup`).

## Overview

- **`src/gomocup/`** is the **single source of truth** for the publishable `gomocup` pure-Python PyPI package:
  - `gomocup.protocol`: coordinate conversion (`str_to_pos`, `pos_to_str`), PSQ formatting (`psq_to_psq`), directory size (`get_dir_size`), Renju forbidden-move detection (`check_forbid`).
  - `gomocup.judge`: pipe protocol (`new_protocol`), file protocol (`old_protocol`), match runner (`ai_match`), CPU ISA-aware executable selector & suffix parser (`engine_selector`), process guardrails (`sandbox`), HTTPS Gzip batch live-sync with persistent SQLite outbox (`live_sync`), and cross-platform server/multi-client launcher with CPU affinity (`launcher`).
  - `gomocup.bridge`: Renju Caffe Unlimited Swap2 HTTP engine bridge (`renjucaffe`, modernized successor to legacy `wrapper21/`).
  - `gomocup.validator`: safe ZIP extraction, rule-position checks, self-play checks, SHA-256/MD5-bound JSON report generation (`gomocup.validator.cli`).
  - `gomocup.web`: zero-dependency live web dashboard & visual studio (`gomocup ui`).
  - `gomocup.cli`: unified `gomocup` CLI (`version`, `cpu-isa`, `check-suffix`, `test-zip`, `renjucaffe`, `ui`, `server`, `clients`).
- **Live v2 API Key reminder:** Tokens (`gcl_...`) are managed in `Gomocup Live` Django Admin (`/admin/` → *Ingest Tokens*, SHA-256 hashed) and supplied to `GomocupJudge` via `GOMOCUP_LIVE_TOKEN` / `--live-token` or `server/remote/<name>.txt` (`live_url`, `live_token`, `season_year`). Legacy SFTP remains opt-in fallback only when `live_url` is unset.
- **`client/`**: distributed tournament client (`client.py`). The sibling files `utility.py`, `check_forbid.py`, `engine_selector.py`, `new_protocol.py`, `old_protocol.py`, and `ai_match.py` are **thin backward-compatible re-export shims** pointing to `src/gomocup/`. **Do not re-duplicate logic in those shims—edit `src/gomocup/` instead.**
- **`tools/test_zip_rules.py`**: thin CLI launcher delegating to `gomocup.validator.cli:main`.
- **`server/server.py`**: standalone tournament coordinator (not yet packaged inside `src/gomocup/`). Key features:
  - `Tournament.print_table()` emits `_table.html` with stacked `W:L` / `=D` draw display (blank `&nbsp;` placeholder on rows that have draws so `W:L` stays horizontally aligned), unplayed `0:0` as `class="dash unplayed"`, `title` tooltips, `<tfoot/>` legend, and UTF-8 + `html.escape()`.
  - `Tournament.assign_match()` uses round-synced wave-climax scheduling: avoid active pair/engine collisions → immediate color-swapped return game → `match.round` sync → balanced engine wave → `-abs(elo1 - elo2)` then `elo1 + elo2` so each round peaks with its closest/top rivalries.
- **`doc/ORGANIZER_GUIDE.md`**: complete, actionable step-by-step operations manual (for both human organizers and AI agents) covering Gomocup Live v2 season/opening/token setup, multi-division `GomocupJudge` configuration, CPU-pinned client launching, outbox monitoring, crash recovery, and verification checklists.
- **`doc/GomocupProtocol.md`**: external protocol spec mirror; keep accurate and avoid rewriting lightly.
- **`BayesElo/`** & **`server/bayeselo.exe`**: C++ rating tool used by `server/server.py`.

## Key Conventions & Gotchas

- **Pure Python package:** No C/C++ extensions. Only build one sdist + one `py3-none-any` wheel.
- **Version single source of truth:** `__version__` in `src/gomocup/__init__.py` (loaded dynamically by `pyproject.toml` and verified against the GitHub Release tag in `.github/workflows/publish.yml`).
- **Rule bitmasks:** `0` = Freestyle, `1` = Standard (exact 5), `4` = Renju (exact/overline + Black fouls), `8` = Caro (overline allowed, blocked-5 ignored), `9` = Caro (exact 5, not blocked on both ends; used in `FORMATS`).
- **Executable suffix standard:** `[pbrain-]<EngineName>[_<rule>[-<size>]][_<arch>][_<isa>].exe` parsed by `src/gomocup/judge/engine_selector.py`. Both `client/client.py` and `gomocup.validator` share this logic.
- **Protocol handling:** `new_protocol.wait()` fails fast on `ERROR ...` lines and unexpected process exits (with a 0.2s stdout-drain grace window). Always clean up engine processes in `try/finally`.
- **License note:** `src/gomocup/protocol/forbid.py` carries a GPLv3 header (adapted from Piskvork). Preserve its header and copyright notices.
- **Do not touch pre-existing untracked scratch directories** (e.g., `tmp/`, `scratch_*`, `test_temp_*`) unless explicitly asked.

## Common Commands

```bash
# Run unit tests (Windows PowerShell)
$env:PYTHONPATH="src"; python -m pytest tests/ -v

# Run unit tests (bash)
PYTHONPATH=src python -m pytest tests/ -v

# Validate an engine ZIP without leaving files in the repo
python -m gomocup test-zip --only-rule --no-report path/to/engine.zip

# Build & verify PyPI artifacts
python -m build
python -m twine check dist/*
```

## Versioning Policy (SemVer)

Follow **Semantic Versioning (`MAJOR.MINOR.PATCH`)** with PEP 440 pre-releases when needed (e.g., `0.2.0rc1`):
- **`PATCH`** (`0.1.x`): bug fixes, error message/docs tweaks, internal refactors with no API, CLI, or report-schema changes.
- **`MINOR`** (`0.x.0` / `1.x.0`): backward-compatible features, new subpackages/CLI commands (e.g., `gomocup.rating`, `gomocup.opening`, packaging `server/`).
- **`MAJOR`** (`x.0.0`): breaking changes to public Python APIs, CLI flags/behavior, or incompatible JSON report schema changes.
- GitHub Release tags must be `v<version>` (e.g., `v0.1.0`), matching `__version__` in `src/gomocup/__init__.py`.

## Release Checklist

1. Bump `__version__` in `src/gomocup/__init__.py`.
2. Ensure `pytest tests/` and `python -m build && python -m twine check dist/*` pass.
3. Commit and push to `master`.
4. Ensure CI on `master` is green.
5. Publish a GitHub Release tagged `v<version>` to trigger `.github/workflows/publish.yml` (PyPI Trusted Publishing):
   - When the `gh` CLI is available and authenticated, agents may run `gh release create v<version> --target master --generate-notes` (only after explicit user confirmation).
   - Otherwise, ask the user to publish the release in the GitHub web UI (`Releases → Draft a new release`, tag `v<version>`).
