"""
Resolver Agent (NEW) — a daemon that turns closed markets into realized PnL.

The four signal daemons + master produce trades, but nothing populated the `outcomes` table
during a live run (only the manual `calibrate`/`backtest` commands did), so realized PnL and
the equity curve stayed flat. This daemon periodically calls calibrator.check_resolutions(),
which — for every unresolved trade whose Kalshi market has closed — writes a calibration
row (per-combination accuracy) AND an outcome row (result + paper PnL). That makes
/api/portfolio and /api/series show a moving equity curve as markets resolve.

It's global (resolution isn't per-item), so it ignores `items`; the signature matches the
other agents' `run(items, interval)` so cli.py can launch it the same way. Markets resolve
slowly, so the interval is long by default (RESOLVER_INTERVAL). Blocking HTTP is offloaded
via run_in_executor, like master_agent.
"""
from __future__ import annotations

import asyncio
import logging

import config
import logger

log = logging.getLogger(__name__)
AGENT = "resolver"


async def run(items: list | None = None, interval: int | None = None):
    interval = interval or config.RESOLVER_INTERVAL
    backoff = 1
    loop = asyncio.get_event_loop()
    while True:
        try:
            from calibrator import check_resolutions
            n = await loop.run_in_executor(None, check_resolutions)
            pruned = await loop.run_in_executor(None, logger.prune_old, config.PRUNE_KEEP_DAYS)
            logger.heartbeat(AGENT, "alive", f"resolved {n}, pruned {pruned} old rows")
            backoff = 1
            await asyncio.sleep(interval)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("[resolver] cycle error: %s (backoff %ss)", e, backoff)
            logger.heartbeat(AGENT, "erroring", str(e))
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 300)
