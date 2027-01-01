"""Process guardrails for Gomocup engine execution.

Capabilities (zero external dependencies beyond psutil):
- Windows `CREATE_NO_WINDOW` + `SW_HIDE` Popen flags to suppress stray console windows.
- Cross-platform network socket detection (`psutil` inet connections) across the engine
  process tree. Note: polling detects active/listening TCP/UDP sockets without admin
  privileges, but cannot replace OS-level firewall/VM isolation for short-lived packets.
- Windows visible top-level window detection (`EnumWindows`) across the engine process tree.
"""

import ctypes
import platform
import subprocess

import psutil


def hidden_window_popen_kwargs():
    """Return subprocess.Popen kwargs that suppress console/popup windows on Windows."""
    if platform.system() != "Windows":
        return {}
    kwargs = {}
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = subprocess.SW_HIDE
        kwargs["startupinfo"] = si
    except Exception:
        pass
    return kwargs


def _collect_process_tree(pid):
    try:
        root = psutil.Process(pid)
        return [root] + list(root.children(recursive=True))
    except Exception:
        return []


def detect_network_connections(pid):
    """Return human-readable descriptions of any active/listening inet sockets in process tree."""
    findings = []
    for proc in _collect_process_tree(pid):
        try:
            if hasattr(proc, "net_connections"):
                conns = proc.net_connections(kind="inet")
            else:
                conns = proc.connections(kind="inet")
        except Exception:
            continue
        for conn in conns:
            proto = "TCP" if conn.type == 1 else "UDP"
            laddr = f"{conn.laddr.ip}:{conn.laddr.port}" if conn.laddr else "?"
            raddr = f"{conn.raddr.ip}:{conn.raddr.port}" if conn.raddr else "*"
            status = getattr(conn, "status", "") or ""
            findings.append(f"{proto} {laddr} -> {raddr} ({status}, pid={proc.pid})")
    return findings


def detect_visible_windows(pid):
    """On Windows, return titles of visible top-level windows owned by the process tree."""
    if platform.system() != "Windows":
        return []
    pids = {p.pid for p in _collect_process_tree(pid)}
    if not pids:
        return []

    found = []
    try:
        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _enum_cb(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                win_pid = ctypes.c_ulong(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
                if win_pid.value in pids:
                    length = user32.GetWindowTextLengthW(hwnd)
                    buf = ctypes.create_unicode_buffer(length + 1)
                    if length > 0:
                        user32.GetWindowTextW(hwnd, buf, length + 1)
                    title = buf.value.strip() or "<untitled>"
                    found.append(f"{title} (pid={win_pid.value})")
            except Exception:
                pass
            return True

        user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
    except Exception:
        return []
    return found


def check_process_violations(pid, check_network=True, check_windows=True):
    """Check an engine process tree for network sockets and/or visible GUI windows."""
    violations = []
    if check_network:
        for sock in detect_network_connections(pid):
            violations.append(f"network: {sock}")
    if check_windows:
        for win in detect_visible_windows(pid):
            violations.append(f"window: {win}")
    return violations
