"""
Spawns strategies as isolated subprocesses and logs their outcome.

All strategies registered for a slot are spawned concurrently (subprocess.Popen
returns immediately without blocking), then collected concurrently too — each
strategy is polled against its own deadline (start_time + timeout_seconds)
rather than waited on one at a time, so one strategy hanging its full timeout
doesn't delay when a sibling strategy's own timeout is detected.
"""

from __future__ import annotations

import datetime
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Dict, IO, List, Optional

from scheduler.registry import StrategySpec

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # .../src
REPO_ROOT = os.path.dirname(SRC_DIR)
OUTPUT_DIR = os.path.join(REPO_ROOT, "output")
LOG_DIR = os.path.join(OUTPUT_DIR, "logs")
LOCK_DIR = os.path.join(OUTPUT_DIR, "locks")
ORCHESTRATOR_LOG_PATH = os.path.join(OUTPUT_DIR, "orchestrator.log")

# Poll interval for concurrently collecting multiple running strategies (see
# _collect_all). Short enough not to meaningfully delay exit-code detection,
# long enough not to busy-loop.
_POLL_INTERVAL_SECONDS = 0.5
# Grace period after SIGTERM before escalating to SIGKILL on timeout.
_SIGTERM_GRACE_SECONDS = 10


def _ensure_dirs() -> None:
    os.makedirs(LOG_DIR, exist_ok=True)
    os.makedirs(LOCK_DIR, exist_ok=True)


def _lock_path(strategy_name: str) -> str:
    return os.path.join(LOCK_DIR, f"{strategy_name}.pid")


def _singleton_already_running(spec: StrategySpec) -> bool:
    """
    PID-file-based lock: True if `spec` is marked singleton and a process from
    a previous spawn of it is still alive. Prevents a re-triggered or
    overlapping slot from double-launching (and double-ordering) a strategy
    meant to run as a single instance.
    """
    if not spec.singleton:
        return False

    lock_path = _lock_path(spec.name)
    if not os.path.exists(lock_path):
        return False

    try:
        with open(lock_path) as f:
            pid = int(f.read().strip())
    except (ValueError, OSError):
        return False

    try:
        os.kill(pid, 0)  # signal 0: liveness check only, does not actually kill
    except ProcessLookupError:
        return False  # stale lock file left behind by a prior crash
    except PermissionError:
        return True  # process exists but isn't ours — treat as still running
    return True


@dataclass
class _RunningStrategy:
    spec: StrategySpec
    process: subprocess.Popen
    log_file: IO[str]
    log_path: str
    start_time: float


def _spawn(spec: StrategySpec, slot: str, mode: str, run_id: str) -> _RunningStrategy:
    _ensure_dirs()
    log_path = os.path.join(LOG_DIR, f"{slot}_{spec.name}_{run_id}.log")
    log_file = open(log_path, "w")

    cmd = [sys.executable, "-m", spec.module, *spec.args]
    log_file.write(f"Command: {' '.join(cmd)}\n")
    log_file.write(f"Slot: {slot}  Strategy: {spec.name}  Mode: {mode}\n")
    log_file.write("=" * 80 + "\n")
    log_file.flush()

    env = os.environ.copy()
    env["TRADING_MODE"] = mode
    # REPO_ROOT on PYTHONPATH lets test fixtures under tests/ resolve via `-m`
    # even though cwd is src/ (where real strategy modules live).
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = REPO_ROOT + (os.pathsep + existing_pythonpath if existing_pythonpath else "")

    try:
        # start_new_session=True puts the child in its own process group, so a
        # timeout can escalate to killing the whole group (child + any grandchild
        # it spawned, e.g. npx mcp-remote) if the child doesn't clean up on its own.
        process = subprocess.Popen(
            cmd, cwd=SRC_DIR, env=env, stdout=log_file, stderr=subprocess.STDOUT, start_new_session=True
        )
    except Exception as e:
        log_file.write(f"\n[process_runner] Failed to spawn: {e}\n")
        log_file.close()
        # Represent the spawn failure as an already-exited process via a tiny shim.
        raise

    if spec.singleton:
        _ensure_dirs()
        with open(_lock_path(spec.name), "w") as f:
            f.write(str(process.pid))

    return _RunningStrategy(spec=spec, process=process, log_file=log_file, log_path=log_path, start_time=time.monotonic())


def _release_singleton_lock(spec: StrategySpec) -> None:
    if not spec.singleton:
        return
    try:
        os.remove(_lock_path(spec.name))
    except OSError:
        pass


def _finish_collect(running: _RunningStrategy, slot: str, mode: str, exit_code: int) -> int:
    running.log_file.close()
    duration = round(time.monotonic() - running.start_time, 2)
    _append_orchestrator_log(slot, running.spec.name, mode, running.process.pid, exit_code, duration)
    _release_singleton_lock(running.spec)
    return exit_code


def _timeout_collect(running: _RunningStrategy, slot: str, mode: str) -> int:
    """
    Terminate a strategy that has exceeded its timeout. Sends SIGTERM to the
    direct child first (not the whole group) so its own async cleanup can run —
    the MCP client's stdio_client context manager kills its own child process
    group (e.g. npx mcp-remote) as part of a graceful shutdown, a path that a
    hard SIGKILL would bypass entirely. Only escalates to SIGKILLing the whole
    process group if the child doesn't exit within the grace period.
    """
    running.log_file.write(
        f"\n[process_runner] TIMEOUT after {running.spec.timeout_seconds}s — sending SIGTERM.\n"
    )
    running.process.terminate()
    try:
        running.process.wait(timeout=_SIGTERM_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        running.log_file.write(
            f"[process_runner] Did not exit within {_SIGTERM_GRACE_SECONDS}s of SIGTERM — killing process group.\n"
        )
        try:
            os.killpg(os.getpgid(running.process.pid), signal.SIGKILL)
        except ProcessLookupError:
            pass
        running.process.wait()

    return _finish_collect(running, slot, mode, -1)


def _collect_all(running: List[_RunningStrategy], slot: str, mode: str) -> List[int]:
    """
    Collect every running strategy concurrently, each against its own deadline
    (start_time + timeout_seconds). Polling all of them in a round-robin loop —
    rather than blocking on process.wait() one at a time — means one strategy
    hanging its full timeout does not delay when a sibling's own timeout fires;
    worst-case total wait is the max of the specs' timeouts, not the sum.
    """
    deadlines = {id(r): r.start_time + r.spec.timeout_seconds for r in running}
    results: Dict[int, int] = {}
    pending = list(running)

    while pending:
        still_pending = []
        for r in pending:
            exit_code = r.process.poll()
            if exit_code is not None:
                results[id(r)] = _finish_collect(r, slot, mode, exit_code)
            elif time.monotonic() >= deadlines[id(r)]:
                results[id(r)] = _timeout_collect(r, slot, mode)
            else:
                still_pending.append(r)
        pending = still_pending
        if pending:
            time.sleep(_POLL_INTERVAL_SECONDS)

    return [results[id(r)] for r in running]


def run_slot(specs: List[StrategySpec], slot: str, mode: str, run_id: str) -> List[int]:
    """Spawn every strategy in `specs` concurrently, then collect exit codes concurrently."""
    running: List[_RunningStrategy] = []
    exit_codes: List[int] = []

    for spec in specs:
        if _singleton_already_running(spec):
            print(f"[process_runner] Skipping {spec.name}: singleton instance already running.", file=sys.stderr)
            log_skip(slot, f"singleton_already_running:{spec.name}")
            continue
        try:
            running.append(_spawn(spec, slot, mode, run_id))
        except Exception as e:
            print(f"[process_runner] Could not spawn {spec.name}: {e}", file=sys.stderr)
            _append_orchestrator_log(slot, spec.name, mode, None, -1, 0.0)
            exit_codes.append(-1)

    exit_codes.extend(_collect_all(running, slot, mode))

    return exit_codes


def _append_orchestrator_log(
    slot: str, name: str, mode: str, pid: Optional[int], exit_code: int, duration: float
) -> None:
    _ensure_dirs()
    timestamp = datetime.datetime.now().isoformat(timespec="seconds")
    line = f"{timestamp} slot={slot} strategy={name} mode={mode} pid={pid} exit={exit_code} duration={duration}s\n"
    with open(ORCHESTRATOR_LOG_PATH, "a") as f:
        f.write(line)


def log_skip(slot: str, reason: str) -> None:
    """Log a slot-level skip (kill switch, market closed) without spawning anything."""
    _ensure_dirs()
    timestamp = datetime.datetime.now().isoformat(timespec="seconds")
    line = f"{timestamp} slot={slot} SKIPPED reason={reason!r}\n"
    with open(ORCHESTRATOR_LOG_PATH, "a") as f:
        f.write(line)
