# GomocupJudge Organizer & AI Agent Operations Guide

This guide provides step-by-step, reproducible instructions for **human tournament organizers** and **AI coding agents** to create, run, monitor, and live-stream official Gomocup tournaments using **GomocupJudge (`gomocup >= 0.3.0`)** and **Gomocup Live v2 (`https://live.gomocup.org/`)**.

---

## 1. Architecture Overview

```text
  [GomocupJudge Server(s)]  <--- TCP --->  [Isolated CPU-Pinned Clients]
     (1 server per division)                  (1 core per client, sandboxed)
            │
            │  HTTPS POST (Gzip JSON + Bearer Token)
            │  Backed by local SQLite Outbox (live_sync.sqlite3)
            ▼
  [Gomocup Live v2 (Django 4.2 + Uvicorn ASGI + SQLite WAL)]
            │
            │  Server-Sent Events (SSE)
            ▼
  [Spectator Browsers: Live Boards · Crosstables · Replays · Openings · Chat]
```

Key operational guarantees:
- **Zero manual folder creation on Live**: Divisions are auto-created on the first authenticated ingest request from `GomocupJudge`.
- **Zero lost games or tables**: Every completed match (PSQ + metadata) and standings update is persisted to `server/result/<DivisionName>/live_sync.sqlite3` before transmission, retried with exponential backoff across network outages, and backfilled automatically on server restart.
- **Multi-division concurrency**: Multiple `GomocupJudge` servers can stream different divisions simultaneously into the same season using the same (or division-scoped) Ingest Token.
- **Safe log sizes**: `netlog.txt` and client `log.txt` automatically redact huge Base64 engine/PSQ payloads and rotate via `RotatingFileHandler`.

---

## 2. Step 1 — Prepare the Season on Gomocup Live Admin

Open **`https://live.gomocup.org/admin/`** and sign in with a superuser account.

### 2.1 Create & Activate the New Season
1. Go to **Live → Seasons → Add season**.
2. Fill in:
   - **Year**: e.g. `2027`
   - **Title**: e.g. `Gomocup 2027`
   - **Is current**: checked (`True`)
   - **Chat readonly**: unchecked (`False`)
   - **Schedule html**: HTML table/schedule displayed on `/schedule/?year=2027`
   - **Openings intro html**: Intro text and opening contributors list displayed at the top of `/openings/?year=2027`
3. Click **Save**.
4. In the **Seasons** list, select the new season (`2027`), choose Action **`Set selected season as current (archive older chats)`**, and click **Go**.
   - Previous seasons remain browsable via the header year switcher while their chats become read-only archives.

### 2.2 Import Openings (Native Canvas Rendering)
1. Go to **Live → Opening categories → Add opening category**.
2. Select **Season** (`2027`), enter **Slug** (e.g. `freestyle15`), **Title** (e.g. `Freestyle 15x15`), **Board size** (`15` or `20`), **Rule**, and **Sort order**.
3. Paste the opening lines directly from `server/opening/<name>.txt` (center-relative coordinates, one opening per line, e.g. `-6,0,-3,0,-4,0`) into **Bulk coordinates** and click **Save**.
   - Live v2 renders every opening directly on `<canvas>` boards with proper coordinates—no static PNG exports needed.

### 2.3 Generate a Live v2 Ingest Token
1. Go to **Live → Ingest tokens → Add ingest token**.
2. Fill in:
   - **Label**: descriptive name (e.g. `Judge-2027-Main`)
   - **Season**: select `2027` (locks token to this season; leave blank to allow any season)
   - **Allowed divisions** *(optional)*: comma-separated glob patterns (e.g. `Freestyle*,Standard*`), or leave blank for all divisions
   - **Allowed ips** *(optional)*: comma-separated IPs/CIDRs, or leave blank
   - **Is active**: checked (`True`)
3. Click **Save**.
4. **Immediately copy the `gcl_...` token from the yellow Admin banner.**
   - Live v2 only stores the SHA-256 hash; the plaintext secret is shown **only once**.
   - If lost or compromised, use the Admin actions **Rotate selected token** or **Revoke selected ingest tokens**.

---

## 3. Step 2 — Prepare Files on the Judge Machine

All paths below are relative to the `GomocupJudge` repository root (or your chosen `--server-dir`).

### 3.1 Validate & Place Engine ZIPs
1. Validate participant ZIPs before placing them in `server/engine/`:
   ```bash
   python -m gomocup test-zip --only-rule --no-report path/to/ENGINE.zip
   ```
2. Copy approved `.zip` files into `server/engine/` (e.g. `server/engine/RAPFI27.zip`).

### 3.2 Place Opening Files
Place one opening file per rule/board in `server/opening/<name>.txt`:
- Each non-empty line is comma-separated center-relative coordinates (`x,y,x,y,...`).
- Example (`server/opening/openings_15.txt`):
  ```text
  -6,0,-3,0,-4,0,-2,1,-4,-1,-2,-1,-4,1
  -5,-3,-4,-5,-1,-6,-5,-2,-5,-1
  ```

### 3.3 Configure Live v2 Credentials (`server/remote/*.txt` or Environment Variable)
Choose **either** a gitignored remote config file **or** environment variables / CLI flags:

**Option A — Remote config file (recommended for multi-division runs):**
Copy `server/remote/example_live.txt` to `server/remote/gomocup-live-2027.txt` (gitignored):
```ini
live_url = https://live.gomocup.org
live_token = gcl_YOUR_ONE_TIME_TOKEN_FROM_ADMIN
season_year = 2027
```

**Option B — Environment variable (keeps token out of files on disk):**
Put only `live_url` and `season_year` in `server/remote/gomocup-live-2027.txt`, and export `GOMOCUP_LIVE_TOKEN`:
- **Windows PowerShell:**
  ```powershell
  $env:GOMOCUP_LIVE_TOKEN = "gcl_YOUR_ONE_TIME_TOKEN_FROM_ADMIN"
  ```
- **Linux / macOS (bash):**
  ```bash
  export GOMOCUP_LIVE_TOKEN="gcl_YOUR_ONE_TIME_TOKEN_FROM_ADMIN"
  ```

> **Precedence order:** CLI flags (`--live-url`, `--live-token`, `--season-year`) > `server/remote/<name>.txt` > environment variables (`GOMOCUP_LIVE_URL`, `GOMOCUP_LIVE_TOKEN`).
> **Security:** Never commit real token files. `.gitignore` ignores `server/remote/*.txt` (except `example_live.txt`).

### 3.4 Create Tournament Config File(s)
Create `server/tournament/<config_name>.txt` for each division:

```ini
name = Freestyle15_1
board = 15
rule = 0
opening = openings_15
engines = ENGINE_A.zip ENGINE_B.zip ENGINE_C.zip ENGINE_D.zip
# Optional prior Elo ratings (same order as engines) for wave-climax scheduling:
# engine_ratings = 2100 2050 1980 1900
# rating_diff = 0
tournament = 1
time_turn = 15000
time_match = 180000
tolerance = 5000
memory = 1073741824
real_time_pos = 1
real_time_message = 0
upload_ratio = 1
upload_offline_result = 1
remote = gomocup-live-2027
```

#### Tournament Parameter Reference

| Key | Description |
|---|---|
| `name` | Division slug/name (used as `server/result/<name>/` and Division slug on Live v2; avoid spaces) |
| `board` | Board size (`15` or `20`) |
| `rule` | Rule bitmask: `0` = Freestyle, `1` = Standard (exact 5), `4` = Renju, `8` = Caro (overline), `9` = Caro (exact 5) |
| `opening` | Opening filename in `server/opening/` without `.txt` |
| `engines` | Space-separated list of ZIP filenames in `server/engine/` |
| `engine_ratings` | Optional space-separated initial Elo integers (improves wave-climax match ordering) |
| `tournament` | `1` = full double round-robin (every pair plays both colors on every opening); `0` = first engine vs all others |
| `time_turn` | Per-move timeout in milliseconds |
| `time_match` | Total per-match clock per engine in milliseconds |
| `tolerance` | Extra timeout grace tolerance in milliseconds |
| `memory` | Max engine RAM in bytes (e.g. `1073741824` = 1 GiB; `367001600` = 350 MiB) |
| `real_time_pos` | `1` = push live board moves to Live v2 and local web UI in real time; `0` = disable |
| `real_time_message` | `1` = stream engine `MESSAGE` lines (usually `0` to keep bandwidth low) |
| `upload_ratio` | Fraction of finished games to upload (`1` = upload all games) |
| `upload_offline_result` | `1` = backfill any existing `.psq` files in `server/result/<name>/` on server startup |
| `remote` | Remote config filename in `server/remote/` without `.txt` (leave empty for offline-only runs) |

---

## 4. Step 3 — Launch Server(s) & CPU-Pinned Clients

> If running directly from a git checkout without `pip install -e .`, set `PYTHONPATH=src` first (PowerShell: `$env:PYTHONPATH="src"`).

### 4.1 Single Division Launch

**Terminal 1 — Start the Tournament Server:**
```bash
# Built-in local dashboard runs at http://127.0.0.1:8080 by default (use --no-web to disable)
python -m gomocup server freestyle15_1 50007
```
Or override Live settings on the command line:
```bash
python -m gomocup server freestyle15_1 50007 --live-url https://live.gomocup.org --season-year 2027 --web-port 8080
```

**Terminal 2 — Start CPU-Pinned Clients (same machine or remote worker machines):**
```bash
# Launches 8 isolated clients pinned 1-to-1 to CPU cores 0..7
python -m gomocup clients --host 127.0.0.1 --port 50007 -n 8 --cores 0-7 --dir client/clients/freestyle15_1
```
- Use `--dry-run` first to verify the exact core-to-client plan before spawning.
- On remote worker machines, replace `--host 127.0.0.1` with the server's LAN/VPN IP.
- Clients automatically reconnect with exponential backoff if the TCP connection drops (pass `--no-reconnect` directly to `client.py` to disable).

### 4.2 Multiple Parallel Divisions on One Machine

Each concurrent division **must** use:
1. A distinct TCP `port` (e.g. `50007`, `50008`),
2. A distinct `--web-port` (or `--no-web`),
3. **Disjoint `--cores`** so engines never compete for the same CPU core, and
4. A **distinct `--dir`** for each client group so engine extraction directories never collide.

Example (running 2 divisions concurrently on a 16-core machine):
```bash
# Division 1 (cores 0-7, TCP 50007, web 8081)
python -m gomocup server freestyle15_1 50007 --web-port 8081
python -m gomocup clients --host 127.0.0.1 --port 50007 -n 8 --cores 0-7 --dir client/clients/div1

# Division 2 (cores 8-15, TCP 50008, web 8082)
python -m gomocup server standard1 50008 --web-port 8082
python -m gomocup clients --host 127.0.0.1 --port 50008 -n 8 --cores 8-15 --dir client/clients/div2
```

### 4.3 Optional Visual Studio UI
For local testing or GUI-driven single-division setup:
```bash
python -m gomocup ui --web-port 8080
```

---

## 5. Step 4 — Monitor, Troubleshoot & Recover

### 5.1 Live Health & Sync Verification
- **Live v2 health check**: `GET https://live.gomocup.org/healthz/` → returns `{"ok": true, "sse_subscribers": N}`.
- **Local Outbox queue depth** (should stay near `0` during healthy streaming, and **must be `0`** after server exit):
  ```bash
  python -c "import sqlite3; c=sqlite3.connect('server/result/<DivisionName>/live_sync.sqlite3'); print('pending matches:', c.execute('SELECT COUNT(*) FROM match_outbox WHERE synced=0').fetchone()[0], 'standings:', c.execute('SELECT COUNT(*) FROM standings_outbox WHERE synced=0').fetchone()[0])"
  ```
- **Logs** (all inside `server/result/<DivisionName>/`):
  - `log.txt`: server lifecycle, match start/finish, Elo calculation, sync warnings (rotating, max 20 MB × 3).
  - `netlog.txt`: TCP protocol trace with engine/PSQ Base64 payloads automatically redacted (rotating, max 20 MB × 3).
  - `state.txt`: atomic tournament checkpoint (allows resuming an interrupted tournament cleanly).

### 5.2 Handling Interruptions & Resumes
- **Temporary network / Live outage**: Do nothing. `LiveSyncClient` persists every finished game and crosstable in `live_sync.sqlite3` and flushes them in compressed batches once connectivity returns.
- **Judge server crash or planned reboot**: Simply restart `python -m gomocup server <config> <port>` with the same `name`. It resumes unfinished matches from `state.txt` and automatically runs `backfill_result_dir()` to sync any `.psq` files not yet acknowledged by Live v2.
- **Aborted tournament leaving stale live boards on Live v2**:
  - Open `https://live.gomocup.org/admin/live/division/`, select the division, and run **`Clear active live boards for selected divisions`** (and optionally **`Mark selected divisions as finished`**).

### 5.3 Completion Behavior
When all matches finish:
1. `server.py` runs a final forced BayesElo rating computation and writes `_table.html`.
2. `LiveSyncClient` flushes all remaining outbox items, pushes `is_finished=True`, and clears all active live board slots.
3. Live v2 automatically switches that division on the homepage to **`Finished · Final` Showcase** mode (displaying its latest completed games for spectators).

---

## 6. Unlimited Division (Renju Caffe Swap2 Bridge)

Participants competing in the Unlimited Swap2 division connect their local engine directly to Renju Caffe using:
```bash
export RENJUCAFFE_BOT_KEY="<your_bot_key>"
gomocup renjucaffe --name my_engine_bot --ai /path/to/pbrain-engine.exe --board-size 15 --rule 0
```
Run `gomocup renjucaffe --help` for full options (`--timeout-turn`, `--timeout-match`, `--max-memory`, `--cwd`, `--poll-interval`).

---

## 7. Quick Checklist for AI Agents

When asked to launch or verify a tournament end-to-end:
1. **Verify Live v2 target**: confirm Season exists and is active on `https://live.gomocup.org/admin/live/season/`, and obtain a valid `gcl_...` token (via `GOMOCUP_LIVE_TOKEN` or gitignored `server/remote/<name>.txt`). Never print raw tokens to logs or chat.
2. **Verify configs**: ensure `server/tournament/<cfg>.txt` references existing `server/engine/*.zip`, `server/opening/<op>.txt`, and `server/remote/<rem>.txt` with `real_time_pos = 1` and `upload_offline_result = 1`.
3. **Start server(s)**: `python -m gomocup server <cfg> <port> [--no-web | --web-port <p>]`.
4. **Start clients**: `python -m gomocup clients --host 127.0.0.1 --port <port> -n <N> --cores <disjoint_cores> --dir client/clients/<unique_dir>`.
5. **Verify streaming**:
   - Check `https://live.gomocup.org/?year=<YEAR>` shows active boards + division filter checkboxes + `Live (SSE)`.
   - After server exit (`exit code 0`), verify `match_outbox` and `standings_outbox` have `0` unsynced rows (`synced=0`), `https://live.gomocup.org/results/?year=<YEAR>` renders the crosstable, replays open cleanly, and the Live homepage displays `Finished · Final` showcase boards.
