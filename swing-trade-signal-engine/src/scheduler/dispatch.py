"""
Scheduler dispatcher: python -m scheduler.dispatch --slot <name>

Invoked by launchd (one plist per trigger slot — see the launchd section of the
implementation plan) or manually for testing. Before spawning anything, runs two
mandatory preconditions — kill switch and market-calendar — then logs today's
high-impact macro/earnings calendar (informational only, does not block equity
entries; see config.BLOCK_EQUITY_ON_HIGH_IMPACT_DAYS), then spawns every
strategy registered for the slot as an isolated subprocess.
"""

from __future__ import annotations

import argparse
import datetime
import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # .../src

import pandas_market_calendars as mcal

from config import FINNHUB_API_KEY, FRED_API_KEY, KILL_SWITCH_PATH
from config import TRADING_MODE as CONFIGURED_TRADING_MODE
from data.calendar_client import CalendarClient
from scheduler.process_runner import log_skip, run_slot
from scheduler.registry import get_slot, load_registry

_NYSE = mcal.get_calendar("NYSE")


def is_market_open_today(today: "datetime.date | None" = None) -> bool:
    """NYSE holiday/weekend check — pandas_market_calendars-backed."""
    today = today or datetime.date.today()
    schedule = _NYSE.schedule(start_date=today, end_date=today)
    return not schedule.empty


def kill_switch_active(path: str) -> bool:
    return os.path.exists(path)


def log_high_impact_events(calendar_client: CalendarClient) -> None:
    """Informational only — never blocks a spawn. See BLOCK_EQUITY_ON_HIGH_IMPACT_DAYS."""
    today = datetime.date.today()
    try:
        events = calendar_client.get_high_impact_events(today, today)
    except Exception as e:
        print(f"[dispatch] Error checking high-impact economic events: {e}", file=sys.stderr)
        return

    if events:
        print(f"[dispatch] {len(events)} high-impact macro event(s) today:")
        for e in events:
            when = e.event_time.strftime("%H:%M") if e.event_time else "time TBD"
            print(f"[dispatch]   - {e.date.isoformat()} ({when}) {e.event} (country={e.country})")
    else:
        print("[dispatch] No high-impact macro events found for today (or calendar unavailable).")


def dispatch(slot: str, registry_path: "str | None" = None) -> int:
    if kill_switch_active(KILL_SWITCH_PATH):
        print(f"[dispatch] KILL SWITCH active ({KILL_SWITCH_PATH}) — skipping slot '{slot}'.")
        log_skip(slot, f"kill_switch:{KILL_SWITCH_PATH}")
        return 0

    if not is_market_open_today():
        print(f"[dispatch] Market is closed today (NYSE holiday/weekend) — skipping slot '{slot}'.")
        log_skip(slot, "market_closed")
        return 0

    calendar_client = CalendarClient(finnhub_api_key=FINNHUB_API_KEY, fred_api_key=FRED_API_KEY)
    log_high_impact_events(calendar_client)

    registry = load_registry(registry_path)
    try:
        specs = get_slot(registry, slot)
    except KeyError as e:
        print(f"[dispatch] {e}", file=sys.stderr)
        return 1

    if not specs:
        print(f"[dispatch] Slot '{slot}' has no registered strategies. Nothing to spawn.")
        return 0

    mode = os.getenv("TRADING_MODE", CONFIGURED_TRADING_MODE)
    run_id = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

    print(f"[dispatch] Slot '{slot}': spawning {len(specs)} strategy(ies) in mode={mode}...")
    for spec in specs:
        print(f"[dispatch]   -> {spec.name} (module={spec.module}, timeout={spec.timeout_seconds}s)")

    exit_codes = run_slot(specs, slot, mode, run_id)

    for spec, code in zip(specs, exit_codes):
        print(f"[dispatch]   <- {spec.name} exited with code {code}")

    return 0 if all(code == 0 for code in exit_codes) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Scheduler dispatcher — spawns strategies registered for a slot")
    parser.add_argument("--slot", required=True, help="Registry slot name to run (see scheduler/slots.yaml)")
    parser.add_argument("--registry", default=None, help="Path to an alternate registry YAML (for tests)")
    args = parser.parse_args()

    return dispatch(args.slot, args.registry)


if __name__ == "__main__":
    sys.exit(main())
