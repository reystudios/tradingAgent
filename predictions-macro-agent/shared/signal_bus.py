"""
Shared signal bus — SQLite-backed.

Sub-agent daemons run as separate processes, so they hand signals to the master agent
through this shared store rather than direct calls. Start-simple by design (the README
calls out SQLite over Redis/ZeroMQ until polling latency actually hurts).

publish()      — a sub-agent appends a normalized Signal (also writes a heartbeat)
read_fresh()   — the master agent pulls the latest per-type signal for an item, dropping
                 anything older than its per-type TTL (config.SIGNAL_TTL_SECONDS)

Written fresh — the reference repo had no cross-process bus — but it deliberately reuses
logger.py's WAL SQLite connection pattern rather than adding new infrastructure.
"""
from __future__ import annotations

from datetime import datetime, timezone

import config
import logger
from shared.models import Signal


def publish(signal: Signal) -> int:
    """Append a signal to the bus and mark its agent alive."""
    sid = logger.log_signal(
        tracked_item=signal.tracked_item,
        signal_type=signal.signal_type,
        direction=signal.direction,
        confidence=signal.confidence,
        detail=signal.detail,
        published_at=signal.published_at,
    )
    logger.heartbeat(
        agent=signal.signal_type,
        status="alive",
        detail=f"{signal.tracked_item}:{signal.direction}",
        signal_published=True,
    )
    return sid


def _row_to_signal(row: dict) -> Signal:
    return Signal(
        tracked_item=row["tracked_item"],
        signal_type=row["signal_type"],
        direction=row["direction"],
        confidence=row["confidence"],
        detail=row.get("detail", "") or "",
        published_at=row["published_at"],
    )


def is_fresh(signal: Signal, now: datetime | None = None) -> bool:
    ttl = config.SIGNAL_TTL_SECONDS.get(signal.signal_type)
    if ttl is None:
        return True
    return signal.age_seconds(now) <= ttl


def read_fresh(tracked_item: str, now: datetime | None = None) -> dict[str, Signal]:
    """Latest fresh signal per type for an item -> {signal_type: Signal}.

    Stale signals (older than their TTL) are dropped, so quant absence here is exactly
    what makes the master agent skip the item.
    """
    now = now or datetime.now(timezone.utc)
    latest = logger.latest_signals_for_item(tracked_item)
    fresh: dict[str, Signal] = {}
    for stype, row in latest.items():
        sig = _row_to_signal(row)
        if is_fresh(sig, now):
            fresh[stype] = sig
    return fresh
