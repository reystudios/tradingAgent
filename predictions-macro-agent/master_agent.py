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
    # makes edge evaluation calibration-aware (veto proven-poor, favor proven-good). The
    # bucket stats add the (item, horizon) dimension: where we win, not just with what.
    combo_stats = logger.get_calibration_by_combination()
    bucket_stats = logger.get_calibration_by_bucket()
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
                ev = edge.evaluate_combination(item.key, combo, signals, m, combo_stats,
                                               bucket_stats)
                logger.log_combination(
                    item.key, m.condition_id, m.question, edge.combo_label(combo),
                    ev.direction, ev.blended_confidence, ev.edge, ev.fired, ev.reason)
                if ev.fired and ev.candidate:
                    fired_by_market.setdefault(m.condition_id, []).append(ev.candidate)

    # --- Dedup + throttle + capital-aware execution ------------------------------------------
    # Selection priority: raw edge discounted by the horizon size factor, so a daily market
    # (fast feedback, fast capital recycling) outranks a monthly showing a similar edge.
    def _priority(c: edge.EdgeCandidate) -> float:
        return c.edge * config.HORIZON_SIZE_FACTORS.get(c.horizon, 1.0)

    # 1) one best candidate per market
    per_market = [c for c in (edge.pick_one(cs) for cs in fired_by_market.values()) if c]

    # 1b) one strike per event ladder: every strike of one event (e.g. the KXSILVERMON July
    #     ladder) settles off the same close, so several positions there are ONE stacked bet.
    #     Keep the best by priority, and skip ladders where we already hold open positions.
    from collections import Counter, defaultdict
    best_by_event: dict[str, edge.EdgeCandidate] = {}
    for c in per_market:
        ek = edge.event_key(c.market.condition_id)
        if ek not in best_by_event or _priority(c) > _priority(best_by_event[ek]):
            best_by_event[ek] = c
    open_events = Counter(edge.event_key(mid) for mid in logger.open_market_ids())
    per_market = [c for ek, c in best_by_event.items()
                  if open_events[ek] < config.MAX_OPEN_PER_EVENT]

    # 2) throttle per item: take the best-by-priority, capped per cycle AND by open positions
    #    held, so one hot item (e.g. eth) can't fire dozens of near-identical trades.
    by_item: dict[str, list[edge.EdgeCandidate]] = defaultdict(list)
    for c in per_market:
        by_item[c.tracked_item].append(c)
    selected: list[edge.EdgeCandidate] = []
    for item_key, cands in by_item.items():
        cands.sort(key=_priority, reverse=True)
        room = max(0, config.MAX_OPEN_PER_ITEM - logger.count_open_positions(item_key))
        selected.extend(cands[: min(config.MAX_TRADES_PER_ITEM_PER_CYCLE, room)])

    # 2b) cooldown: don't re-enter a market — or any strike of the same event ladder — we
    #     traded within MARKET_COOLDOWN_SECONDS (a sibling strike is the same bet, so a
    #     take-profit exit must not be followed by an instant re-entry one strike over).
    recent_events = {edge.event_key(mid)
                     for mid in logger.recently_traded_markets(config.MARKET_COOLDOWN_SECONDS)}
    selected = [c for c in selected
                if edge.event_key(c.market.condition_id) not in recent_events]

    # 3) execute best edges first, sized against LIVE available capital and per-group (correlated
    #    items, e.g. BTC+ETH crypto) exposure caps; stop the moment we're out of deployable
    #    budget (never mass-send rejected trades into the void).
    selected.sort(key=_priority, reverse=True)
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
        # Horizon discount: a monthly ties up capital (and delays calibration feedback) for
        # weeks, so it gets a smaller stake than a daily with the same edge.
        size = round(edge.size_for_capital(c.edge, budget)
                     * config.HORIZON_SIZE_FACTORS.get(c.horizon, 1.0), 2)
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
