"""Cross-platform Python launchers for GomocupJudge server and multi-client pools.

Supports launching the tournament server and multiple isolated match clients
(connecting to localhost or a remote host/port) with CPU affinity binding via
`psutil`. On Windows and Linux, child engine processes inherit the client's
CPU affinity mask.
"""

import os
import subprocess
import sys
import time

import psutil


def parse_core_list(spec):
    """Parse a CPU core list specification like '0,2,4-7' into an ordered list of ints."""
    cores = []
    seen = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            pieces = part.split("-", 1)
            try:
                start = int(pieces[0].strip())
                end = int(pieces[1].strip())
            except ValueError as e:
                raise ValueError(f"Invalid core range '{part}': {e}") from e
            if start < 0 or end < start:
                raise ValueError(f"Invalid core range '{part}' (must satisfy 0 <= start <= end)")
            items = range(start, end + 1)
        else:
            try:
                val = int(part)
            except ValueError as e:
                raise ValueError(f"Invalid core index '{part}': {e}") from e
            if val < 0:
                raise ValueError(f"Core index must be non-negative: {val}")
            items = (val,)
        for c in items:
            if c not in seen:
                seen.add(c)
                cores.append(c)
    if not cores:
        raise ValueError("Core list cannot be empty")
    return cores


def get_available_cores():
    """Return available logical CPU indices for the current process."""
    try:
        proc = psutil.Process()
        if hasattr(proc, "cpu_affinity"):
            aff = proc.cpu_affinity()
            if aff:
                return list(aff)
    except Exception:
        pass
    return list(range(os.cpu_count() or 1))


def assign_cpu_affinities(
    count,
    cores=None,
    cores_per_client=1,
    affinity_mode="auto",
    allow_oversubscribe=False,
):
    """Compute per-client CPU affinity masks.

    Returns a list of length `count`, where each item is either a list of CPU
    core indices or None (no affinity restriction).
    """
    if count <= 0:
        raise ValueError("Client count must be at least 1")
    if cores_per_client <= 0:
        raise ValueError("cores_per_client must be at least 1")
    if affinity_mode == "none":
        return [None] * count
    if affinity_mode != "auto":
        raise ValueError(f"Unknown affinity mode: {affinity_mode!r}")

    pool = list(cores) if cores is not None else get_available_cores()
    if not pool:
        return [None] * count

    needed = count * cores_per_client
    if needed > len(pool) and not allow_oversubscribe:
        raise ValueError(
            f"Requested {count} client(s) x {cores_per_client} core(s) = {needed} cores, "
            f"but only {len(pool)} core(s) are available ({pool}). "
            "Reduce --count/--cores-per-client, use --affinity none, or pass --allow-oversubscribe."
        )

    assignments = []
    for i in range(count):
        if needed <= len(pool):
            start = i * cores_per_client
            assignments.append(pool[start : start + cores_per_client])
        else:
            start = (i * cores_per_client) % len(pool)
            assignments.append([pool[(start + k) % len(pool)] for k in range(cores_per_client)])
    return assignments


def apply_cpu_affinity(pid, cpus):
    """Apply CPU affinity mask to a running process. Returns True if applied."""
    if not cpus:
        return False
    try:
        proc = psutil.Process(pid)
        if not hasattr(proc, "cpu_affinity"):
            print(
                f"[WARNING] CPU affinity is not supported on this OS (pid={pid}).",
                flush=True,
            )
            return False
        proc.cpu_affinity(cpus)
        return True
    except Exception as e:
        print(
            f"[WARNING] Failed to set CPU affinity {cpus} for pid={pid}: {e}",
            flush=True,
        )
        return False


def _terminate_tree(proc):
    if proc is None or proc.poll() is not None:
        return
    try:
        parent = psutil.Process(proc.pid)
        children = parent.children(recursive=True)
        for child in children:
            try:
                child.terminate()
            except Exception:
                pass
        parent.terminate()
        _gone, alive = psutil.wait_procs(children + [parent], timeout=3)
        for p in alive:
            try:
                p.kill()
            except Exception:
                pass
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass


def _default_repo_path(*parts):
    return os.path.abspath(os.path.join(os.getcwd(), *parts))


def run_server(
    tournament,
    port,
    server_dir=None,
    dry_run=False,
    web_host="127.0.0.1",
    web_port=8080,
    no_web=False,
    live_url=None,
    live_token=None,
    season_year=None,
):
    """Launch the GomocupJudge tournament server."""
    sdir = os.path.abspath(server_dir) if server_dir else _default_repo_path("server")
    script = os.path.join(sdir, "server.py")
    if not os.path.isfile(script):
        raise FileNotFoundError(f"server.py not found at {script}")
    cfg = os.path.join(sdir, "tournament", f"{tournament}.txt")
    if not os.path.isfile(cfg):
        raise FileNotFoundError(f"Tournament config not found at {cfg}")

    cmd = [sys.executable, "server.py", tournament, str(port)]
    if no_web:
        cmd.append("--no-web")
    else:
        cmd.extend(["--web-host", str(web_host), "--web-port", str(int(web_port))])
    if live_url:
        cmd.extend(["--live-url", str(live_url)])
    if season_year is not None:
        cmd.extend(["--season-year", str(int(season_year))])

    env = os.environ.copy()
    if live_token:
        env["GOMOCUP_LIVE_TOKEN"] = str(live_token)

    print(f"[SERVER] cwd={sdir}", flush=True)
    print(f"[SERVER] cmd={' '.join(cmd)}", flush=True)
    if dry_run:
        return 0

    proc = subprocess.Popen(cmd, cwd=sdir, env=env)
    try:
        return proc.wait()
    except KeyboardInterrupt:
        print("\n[SERVER] Shutting down...", flush=True)
        _terminate_tree(proc)
        return 130


def run_clients(
    host,
    port,
    count=1,
    base_dir=None,
    client_script=None,
    cores=None,
    cores_per_client=1,
    affinity_mode="auto",
    allow_oversubscribe=False,
    rule=None,
    blacklist=None,
    debug=False,
    stagger_sec=0.2,
    dry_run=False,
):
    """Launch one or more isolated GomocupJudge clients with CPU affinity."""
    if client_script:
        script_path = os.path.abspath(client_script)
    else:
        script_path = _default_repo_path("client", "client.py")
    if not os.path.isfile(script_path):
        raise FileNotFoundError(f"client.py not found at {script_path}")

    script_dir = os.path.dirname(script_path)
    root_dir = (
        os.path.abspath(base_dir)
        if base_dir
        else os.path.join(script_dir, "clients")
    )

    affinities = assign_cpu_affinities(
        count=count,
        cores=cores,
        cores_per_client=cores_per_client,
        affinity_mode=affinity_mode,
        allow_oversubscribe=allow_oversubscribe,
    )

    plan = []
    for i in range(count):
        work_dir = root_dir if count == 1 else os.path.join(root_dir, f"client_{i}")
        cmd = [
            sys.executable,
            script_path,
            "--host",
            host,
            "--port",
            str(port),
            "--dir",
            work_dir,
        ]
        if debug:
            cmd.append("--debug")
        if rule:
            cmd.extend(["--rule", rule])
        if blacklist:
            cmd.extend(["--blacklist", blacklist])
        plan.append((i, work_dir, affinities[i], cmd))

    for i, work_dir, cpus, cmd in plan:
        cpu_str = str(cpus) if cpus else "unrestricted"
        print(f"[CLIENT {i}] cores={cpu_str} dir={work_dir}", flush=True)
        print(f"[CLIENT {i}] cmd={' '.join(cmd)}", flush=True)

    if dry_run:
        return 0

    procs = []
    try:
        for i, work_dir, cpus, cmd in plan:
            os.makedirs(work_dir, exist_ok=True)
            proc = subprocess.Popen(cmd, cwd=script_dir)
            if cpus:
                ok = apply_cpu_affinity(proc.pid, cpus)
                print(
                    f"[CLIENT {i}] started pid={proc.pid} "
                    f"(affinity={'set ' + str(cpus) if ok else 'not applied'})",
                    flush=True,
                )
            else:
                print(f"[CLIENT {i}] started pid={proc.pid}", flush=True)
            procs.append((i, proc))
            if stagger_sec > 0 and i < count - 1:
                time.sleep(stagger_sec)

        exit_codes = {}
        while len(exit_codes) < len(procs):
            for i, proc in procs:
                if i not in exit_codes:
                    rc = proc.poll()
                    if rc is not None:
                        exit_codes[i] = rc
                        print(f"[CLIENT {i}] exited with code {rc}", flush=True)
            if len(exit_codes) < len(procs):
                time.sleep(0.2)
        return 0 if all(rc == 0 for rc in exit_codes.values()) else 1
    except KeyboardInterrupt:
        print("\n[CLIENTS] Interrupt received, terminating all clients...", flush=True)
        for _i, proc in procs:
            _terminate_tree(proc)
        return 130
