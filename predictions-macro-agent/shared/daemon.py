"""
Shared daemon loop.

Reuses the reconnect-with-backoff shape from the reference pipeline's news_stream.py (the
asyncio loop that retries with exponential backoff on error) and generalizes it into a
periodic poll-and-publish loop every sub-agent uses. Each sub-agent stays ignorant of the
others: it only fetches its own data and publishes to the bus.
"""
from __future__ import annotations

import asyncio
import logging

import logger
from shared import signal_bus

log = logging.getLogger(__name__)


async def run_periodic(agent_name: str, items: list, read_fn, interval: int):
    """Poll `read_fn(item)` for each item every `interval` seconds, publish results.

    read_fn returns a Signal (possibly neutral) on success, or None on a fetch failure.
    A failure marks the agent 'erroring' and backs off; a good cycle resets backoff.
    """
    backoff = 1
    loop = asyncio.get_event_loop()
    while True:
        try:
            published = 0
            for i, item in enumerate(items):
                sig = await loop.run_in_executor(None, read_fn, item)
                if sig is not None:
                    signal_bus.publish(sig)
                    published += 1
                if i < len(items) - 1:
                    await asyncio.sleep(1.0)
            logger.heartbeat(agent_name, "alive",
                             f"cycle ok, {published}/{len(items)} published")
            backoff = 1
            await asyncio.sleep(interval)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("[%s] cycle error: %s (backoff %ss)", agent_name, e, backoff)
            logger.heartbeat(agent_name, "erroring", str(e))
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 300)


def probe(agent_name: str, items: list, read_fn) -> list:
    """Run one synchronous reading per item and return the Signals (Phase-1 printing)."""
    out = []
    for item in items:
        sig = read_fn(item)
        out.append((item, sig))
    return out
