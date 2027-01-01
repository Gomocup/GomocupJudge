# GomocupJudge Match Client

The GomocupJudge Client is a referee agent that receives matches from the server, runs the actual engine processes, monitors resource restrictions, and enforces Gomocup game protocols.

---

## Command Line Usage

Run the client using the following format:
```bash
python client.py --host <HOST> --port <PORT> --dir <WORK_DIR> [--debug] [--rule <RULE>] [--blacklist <LIST>]
```

- `--host`: Host IP address of the tournament server.
- `--port`: Host port of the tournament server (typically `50007`).
- `--dir`: Local working directory to execute engines and store matches.
- `--debug`: Optional flag. If provided, writes raw packet and process logs to `log.txt` under `<WORK_DIR>`.
- `--rule`: Optional. Configures special referee rules (e.g. `swap2`).
- `--blacklist`: Optional. Comma-separated list of engine MD5s to bypass.

Example:
```bash
python client.py --host localhost --port 50007 --dir C:\GomocupJudgeClient

# Launch multiple isolated clients with automatic CPU affinity (localhost or remote server):
gomocup clients --host localhost --port 50007 -n 4 --cores 0,2,4,6 --dir C:\GomocupJudgeClients
gomocup clients --host 192.168.1.10 --port 50007 -n 4 --cores-per-client 2 --dir C:\GomocupJudgeClients
```

---

## Directory Management

Under the specified `--dir` directory, the client automatically manages the following structure:
- **`<WORK_DIR>/engine/`**: Stores downloaded engine binaries (`.zip` or `.exe` format) indexed by the server.
- **`<WORK_DIR>/match/<ENGINE_MD5>/`**: The extraction directory where zip packages are unpacked and executed during matches.
- **`<WORK_DIR>/match/folder/<ENGINE_MD5>/`**: Persistent workspace directory allocated for the engine to save logs or learning tables (limited to 70MB).

---

## Executable Suffix Selection Logic

Executable selection is implemented in the shared module `gomocup.judge.engine_selector` (`src/gomocup/judge/engine_selector.py`; re-exported via `client/engine_selector.py`) and reused by `tools/test_zip_rules.py`.

Canonical naming format:
```text
[pbrain-]<EngineName>[_<rule>[-<size>]][_<arch>][_<isa>].exe
```

Selection priority (highest to lowest):
1. **Protocol preference**: `pbrain-*` (new pipe protocol) over non-`pbrain` (legacy file-based protocol).
2. **Rule / board size compatibility**: exact `_{rule}-{size}` (4) > `_{rule}` (3) > `_{size}` (2) > generic (1) > mismatch (0; falls back to 1 if all candidates mismatch).
3. **OS architecture compatibility**: on 32-bit OS, avoid `_64` binaries.
4. **Host CPU ISA support**: detects `avx512`, `avx2`, `avx`, `sse42`, `sse41`, `sse2` on the host machine and never selects an unsupported ISA binary over a supported/generic one.
5. **Architecture preference**: on 64-bit OS, prefer `_64` over generic over `_32`.
6. **Highest supported ISA tier**: e.g., `_avx512` > `_avx2` > `_avx` > `_sse42` > `_sse41` > `_sse2` > generic.

Legacy aliases (`_x64`, `-64`, compact `64`, `_x86`, `-avx512`, `_avx-512`, `_avx512f`, `_sse4`) remain supported for backward compatibility.

---

## Process Sandboxing & Monitoring

To maintain fair play, the client restricts resources using the `psutil` library:
- **Disallowing Pondering**: When it is the opponent's turn, the client suspends the engine's child process group (`suspend()`) to prevent it from consuming background CPU cycles. The process is resumed (`resume()`) when it's their turn to think.
- **Time Limits (TLE)**: Measures execution duration per move and per match. Exceeding `<TIMEOUT_TURN>` + `<TOLERANCE>` triggers a `RuntimeError("TLE")`.
- **Memory Limits (MLE)**: Sums the unique set size (USS) memory usage of the engine and all its child processes. Exceeding the memory limit triggers a `RuntimeError("MLE")`.
- **Disk Limits (FLE)**: Monitors the storage size of the persistent folder under `<WORK_DIR>/match/folder/<ENGINE_MD5>/`. Exceeding 70MB triggers a `RuntimeError("FLE")`.
