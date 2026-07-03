"""
Active position management — take-profit / stop-loss exits.

Without this the agent only ever opens positions and waits for the market to resolve. Each
master cycle we mark every open position to the latest known YES price and CLOSE it early when
its return on the side price paid crosses TAKE_PROFIT_PCT (lock the gain) or -STOP_LOSS_PCT
(cut the loss). In dry-run we book the exit at the current mark (net of entry + exit fees); a
live build would place the offsetting order. Closing writes an outcome row (freeing the
capital) and a calibration row (a profitable close = a win for that combination).
"""
from __future__ import annotations

import logging

import config
import executor
import logger
from shared import fees, signal_bus

log = logging.getLogger(__name__)


def _entry_price(trade: dict) -> float:
    entry = trade.get("entry_price")
    if entry is None:
        mp = trade.get("market_price") or 0.5
        entry = mp if trade.get("side") == "YES" else round(1.0 - mp, 4)
    return entry or 0.0


def manage_open_positions(price_map: dict[str, float]) -> list[dict]:
    """Mark open positions to `price_map` (condition_id -> current YES price) and close any that
    hit take-profit or stop-loss. Returns the closed positions."""
    quant_dir: dict[str, str | None] = {}   # per-item current quant direction (cached this pass)

    def _flipped(trade: dict) -> bool:
        if not config.EXIT_ON_SIGNAL_FLIP:
            return False
        item = trade.get("tracked_item", "")
        if item not in quant_dir:
            q = signal_bus.read_fresh(item).get("quant")
            quant_dir[item] = q.direction if q and q.direction != "neutral" else None
        cur = quant_dir[item]
        return bool(cur and trade.get("direction") in ("bullish", "bearish") and cur != trade["direction"])

    closed: list[dict] = []
    for t in logger.get_unresolved_trades(limit=1000):
        cur_yes = price_map.get(t.get("market_id"))
        if cur_yes is None:
            continue
        side = t.get("side", "YES")
        amount = t.get("amount_usd") or 0.0
        entry = _entry_price(t)
        if entry <= 0 or amount <= 0:
            continue
        cur_side = cur_yes if side == "YES" else max(0.0, round(1.0 - cur_yes, 4))
        ret = (cur_side - entry) / entry
        reason = ("take_profit" if ret >= config.TAKE_PROFIT_PCT
                  else "stop_loss" if ret <= -config.STOP_LOSS_PCT
                  else "signal_flip" if _flipped(t) else None)
        if reason is None:
            continue

        shares = amount / entry
        if not config.DRY_RUN:                          # live: place the offsetting sell
            executor.execute_exit_live(t, cur_side)
        fee = fees.entry_fee(entry, amount) + fees.trade_fee(cur_side, shares)  # entry + exit
        pnl = round(shares * cur_side - amount - fee, 2)
        logger.log_outcome(t["id"], reason, pnl)
        # Feed the calibration gate: a profitable close counts as a win for this combination.
        logger.log_calibration(
            t["id"], t.get("combination", "?"), t.get("direction", "neutral"),
            t.get("blended_confidence", 0.0), entry, cur_side, t.get("direction"), pnl > 0,
            tracked_item=t.get("tracked_item"), horizon=t.get("horizon"))
        closed.append({"trade_id": t["id"], "item": t.get("tracked_item"),
                       "reason": reason, "pnl": pnl})
    if closed:
        log.info("[positions] closed %d (%s)", len(closed),
                 ", ".join(f"{c['item']}:{c['reason']}:{c['pnl']:+.2f}" for c in closed))
    return closed
