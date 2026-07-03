"""
Process lifecycle helpers — clean start / stop / status for the daemons and the UI.

Two long-running processes exist: `cli.py start` (all sub-agents + resolver + master) and
`cli.py ui` (the dashboard). Each writes a small pidfile on launch and removes it on a clean
exit. A shared *stop-file* is the cross-platform stop signal (Windows lacks POSIX SIGTERM
handling in asyncio): `cli.py stop` creates it, and every running service polls for it and
shuts down gracefully. No PID signalling, no OS-specific process groups.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

_DIR = Path(__file__).resolve().parent.parent            # package root (where the .db lives)
STOPFILE = _DIR / "macro_agent.stop"
_PIDFILES = {
    "start": _DIR / "macro_agent.pid",
    "ui": _DIR / "macro_agent.ui.pid",
}


# ------------------------------------------------------------------ pidfiles
def write_pidfile(role: str) -> None:
    _PIDFILES[role].write_text(json.dumps({"pid": os.getpid(), "role": role, "ts": time.time()}))


def remove_pidfile(role: str) -> None:
    _PIDFILES[role].unlink(missing_ok=True)


def _read(role: str) -> dict | None:
    try:
        return json.loads(_PIDFILES[role].read_text())
    except Exception:  # noqa: BLE001 — missing/corrupt pidfile
        return None


def _alive(pid: int | None) -> bool:
    """Best-effort liveness check for a pid, cross-platform."""
    if not pid:
        return False
    try:
        if os.name == "nt":
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            k = ctypes.windll.kernel32
            h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not h:
                return False
            code = ctypes.c_ulong()
            ok = k.GetExitCodeProcess(h, ctypes.byref(code))
            k.CloseHandle(h)
            # A handle can outlive the process (another process holds one), so "openable" isn't
            # "alive" — only a STILL_ACTIVE exit code is.
            return bool(ok) and code.value == STILL_ACTIVE
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True
    except Exception:  # noqa: BLE001 — uncertain -> assume alive (avoid a duplicate start)
        return True


def running_roles() -> list[dict]:
    """Roles with a live process, cleaning up any stale pidfiles as a side effect."""
    out: list[dict] = []
    for role in _PIDFILES:
        info = _read(role)
        if not info:
            continue
        if _alive(info.get("pid")):
            out.append(info)
        else:
            remove_pidfile(role)                         # stale (crashed) -> clean up
    return out


# ------------------------------------------------------------------ stop signal
def request_stop() -> None:
    STOPFILE.write_text(str(time.time()))


def stop_requested() -> bool:
    return STOPFILE.exists()


def clear_stop() -> None:
    STOPFILE.unlink(missing_ok=True)
