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
import position_manager
from shared import markets as market_mod
from shared import signal_bus
from shared.models import TrackedItem

log = logging.getLogger(__name__)
AGENT = "master"


def run_cycle(items: list[TrackedItem]) -> list[dict]:
    """One full evaluation pass. Returns the trade result dicts (one per fired market)."""
    # Run control: when the operator pauses from the UI, keep heartbeating but do no
    # evaluation/fires (the edge feed stops receiving rows). 'running' or missing -> normal.
    if logger.get_setting("run_state", "running") == "paused":
        logger.heartbeat(AGENT, "alive", "paused — no evaluation")
        return []

    market_map = market_mod.get_markets_for_watchlist(items)
    # Cache current YES prices (per-trade mark-to-market) and manage open positions first:
    # take-profit / stop-loss exits free capital before we consider new entries.
    price_map = {m.condition_id: m.yes_price for mkts in market_map.values() for m in mkts}
    logger.record_market_prices(list(price_map.items()))
    position_manager.manage_open_positions(price_map)
    # Historical track record per combination (seeded from resolved markets + accrued live) —
    # makes edge evaluation calibration-aware (veto proven-poor, favor proven-good).
    combo_stats = logger.get_calibration_by_combination()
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
                ev = edge.evaluate_combination(item.key, combo, signals, m, combo_stats)
                logger.log_combination(
                    item.key, m.condition_id, m.question, edge.combo_label(combo),
                    ev.direction, ev.blended_confidence, ev.edge, ev.fired, ev.reason)
                if ev.fired and ev.candidate:
                    fired_by_market.setdefault(m.condition_id, []).append(ev.candidate)

    # --- Dedup + throttle + capital-aware execution ------------------------------------------
    # 1) one best candidate per market
    per_market = [c for c in (edge.pick_one(cs) for cs in fired_by_market.values()) if c]

    # 2) throttle per item: take the best-by-edge, capped per cycle AND by open positions held,
    #    so one hot item (e.g. eth) can't fire dozens of near-identical trades.
    from collections import defaultdict
    by_item: dict[str, list[edge.EdgeCandidate]] = defaultdict(list)
    for c in per_market:
        by_item[c.tracked_item].append(c)
    selected: list[edge.EdgeCandidate] = []
    for item_key, cands in by_item.items():
        cands.sort(key=lambda c: c.edge, reverse=True)
        room = max(0, config.MAX_OPEN_PER_ITEM - logger.count_open_positions(item_key))
        selected.extend(cands[: min(config.MAX_TRADES_PER_ITEM_PER_CYCLE, room)])

    # 2b) cooldown: don't re-enter a market we traded within MARKET_COOLDOWN_SECONDS.
    recent = logger.recently_traded_markets(config.MARKET_COOLDOWN_SECONDS)
    selected = [c for c in selected if c.market.condition_id not in recent]

    # 3) execute best edges first, sized against LIVE available capital and per-group (correlated
    #    items, e.g. BTC+ETH crypto) exposure caps; stop the moment we're out of deployable
    #    budget (never mass-send rejected trades into the void).
    selected.sort(key=lambda c: c.edge, reverse=True)
    open_exposure = logger.get_open_exposure()
    equity = config.BANKROLL_USD + logger.get_realized_pnl()   # bankroll compounds with realized P/L
    available = equity - open_exposure
    headroom = equity * config.MAX_OPEN_EXPOSURE_FRACTION - open_exposure
    group_cap = equity * config.MAX_GROUP_EXPOSURE_FRACTION
    group_exp: dict[str, float] = defaultdict(float)
    for ik, e in logger.get_exposure_by_item().items():
        it = config.get_item(ik)
        if it:
            group_exp[it.asset_class] += e
    trades: list[dict] = []
    for c in selected:
        item = config.get_item(c.tracked_item)
        group = item.asset_class if item else "?"
        budget = min(available, headroom, group_cap - group_exp[group])
        size = edge.size_for_capital(c.edge, budget)
        if size < config.MIN_BET_USD:
            continue                               # this item/group is capped — try the next
        c.bet_amount = size
        res = executor.execute_edge(c)
        trades.append(res)
        if res.get("status") in ("dry_run", "executed", "filled"):
            available -= size
            headroom -= size
            group_exp[group] += size

    logger.heartbeat(AGENT, "alive",
                     f"cycle: {len(fired_by_market)} fired, {len(trades)} trades, "
                     f"${max(0.0, available):.0f} avail")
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
