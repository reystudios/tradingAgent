"""
Master Agent — the orchestrator daemon.

Each cycle, for every tracked item:
  1. Read the latest FRESH signal of each type from the shared bus (stale ones dropped
     by their TTL). If there's no fresh quant signal (or quant is neutral), the item is
     ineligible — skip it entirely, no matter how strong sentiment/buzz/calendar look.
  2. Enumerate every quant-anchored combination of the available fresh signals.
  3. Evaluate each combination independently and LOG it (fired or rejected + reason).
  4. Dedup: if several combinations fire on the SAME market, take exactly one trade
     (edge.pick_one) — never stack.

Written fresh — this fusion/dedup orchestration is the whole point of the new design.
"""
from __future__ import annotations

import asyncio
import logging

import config
import edge
import executor
import logger
from shared import markets as market_mod
from shared import signal_bus
from shared.models import TrackedItem

log = logging.getLogger(__name__)
AGENT = "master"


def run_cycle(items: list[TrackedItem]) -> list[dict]:
    """One full evaluation pass. Returns the trade result dicts (one per fired market)."""
    market_map = market_mod.get_markets_for_watchlist(items)
    fired_by_market: dict[str, list[edge.EdgeCandidate]] = {}

    for item in items:
        signals = signal_bus.read_fresh(item.key)
        item_markets = market_map.get(item.key, [])

        # Hard gate: no fresh quant (or neutral quant) -> no edge for this item at all.
        quant = signals.get("quant")
        if quant is None or quant.direction == "neutral":
            for m in item_markets:
                logger.log_combination(
                    item.key, m.condition_id, m.question, "(skipped)", "neutral",
                    0.0, 0.0, False,
                    "no_fresh_quant" if quant is None else "quant_neutral")
            continue

        combos = edge.enumerate_combinations(set(signals.keys()))
        for m in item_markets:
            for combo in combos:
                ev = edge.evaluate_combination(item.key, combo, signals, m)
                logger.log_combination(
                    item.key, m.condition_id, m.question, edge.combo_label(combo),
                    ev.direction, ev.blended_confidence, ev.edge, ev.fired, ev.reason)
                if ev.fired and ev.candidate:
                    fired_by_market.setdefault(m.condition_id, []).append(ev.candidate)

    # Dedup + execute: exactly one trade per market.
    trades: list[dict] = []
    for cid, candidates in fired_by_market.items():
        best = edge.pick_one(candidates)
        if best:
            trades.append(executor.execute_edge(best))

    logger.heartbeat(AGENT, "alive",
                     f"cycle: {len(fired_by_market)} markets fired, {len(trades)} trades")
    return trades


async def run(items: list[TrackedItem], interval: int | None = None):
    interval = interval or config.MASTER_INTERVAL
    backoff = 1
    loop = asyncio.get_event_loop()
    while True:
        try:
            trades = await loop.run_in_executor(None, run_cycle, items)
            for t in trades:
                log.info("[master] TRADE %s %s $%.2f on %s [%s]",
                         t["status"], t["side"], t["amount"], t["market"][:50],
                         t["combination"])
            backoff = 1
            await asyncio.sleep(interval)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("[master] cycle error: %s (backoff %ss)", e, backoff)
            logger.heartbeat(AGENT, "erroring", str(e))
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 300)
