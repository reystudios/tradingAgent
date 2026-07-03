"""
Order execution — dry-run by default, live Kalshi when explicitly enabled.

SAFETY: a live order is placed only when DRY_RUN is False AND --live was passed (both
collapse into config.DRY_RUN here — cli.py sets DRY_RUN=False only under --live).
"""
from __future__ import annotations

import asyncio
import logging

import config
import logger
from edge import EdgeCandidate, combo_label
from shared import orderbook

log = logging.getLogger(__name__)


def _apply_book_fill(candidate: EdgeCandidate) -> None:
    """Replace the candidate's mid entry price with the volume-weighted Kalshi fill price for
    its stake (spread/slippage aware). No-op / mid fallback on any failure."""
    candidate.entry_price = orderbook.simulated_fill_price(
        candidate.market.condition_id, candidate.side, candidate.bet_amount, candidate.entry_price)


def execute_edge(candidate: EdgeCandidate) -> dict:
    """Execute (or dry-run) a single edge candidate. Capital/exposure gating happens upstream
    in master_agent (sizes against live available capital and stops when out of budget), so we
    only ever get here for trades we can afford — no rejected-limit spam."""
    if candidate.bet_amount < config.MIN_BET_USD:
        return _log_and_return(candidate, status="skipped_too_small", order_id=None)

    if config.BOOK_AWARE_FILLS:
        _apply_book_fill(candidate)          # record the realistic fill, not the mid

    if config.DRY_RUN:
        return _log_and_return(candidate, status="dry_run", order_id=None)

    return _execute_live(candidate)


async def execute_edge_async(candidate: EdgeCandidate) -> dict:
    return await asyncio.get_event_loop().run_in_executor(None, execute_edge, candidate)


def execute_exit_live(trade: dict, exit_side_price: float) -> str | None:
    """Place a live offsetting SELL to close a position (only reached when DRY_RUN is False).
    Returns the order id, or None on failure. In dry-run the position manager just books the
    mark and never calls this."""
    try:
        from shared import kalshi
        entry = trade.get("entry_price") or 0.0
        amount = trade.get("amount_usd") or 0.0
        if entry <= 0 or exit_side_price <= 0:
            return None
        shares = amount / entry
        resp = kalshi.place_order(
            ticker=trade.get("market_id"), side=trade.get("side", "YES").lower(),
            action="sell", amount_usd=shares * exit_side_price, price_dollars=exit_side_price)
        return str(resp.get("order_id")) if resp else None
    except Exception as e:  # noqa: BLE001
        log.warning("[executor] live exit failed for trade %s: %s", trade.get("id"), e)
        return None


def _fp(value) -> float:
    """Parse a Kalshi fixed-point string/number to float; 0.0 on anything unparseable."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _execute_live(candidate: EdgeCandidate) -> dict:
    """Place a real order via the Kalshi API and record the ACTUAL fill (not the pre-trade
    simulated book VWAP)."""
    try:
        from shared import kalshi
        ticker = candidate.market.condition_id
        side = candidate.side.lower()
        price = candidate.entry_price or (candidate.market.yes_price if candidate.side == "YES"
                                          else candidate.market.no_price)

        resp = kalshi.place_order(
            ticker=ticker,
            side=side,
            action="buy",
            amount_usd=candidate.bet_amount,
            price_dollars=price
        )
        if not resp:
            return _log_and_return(candidate, status="error_order_failed", order_id=None)

        # create-order v2 returns the fields flat (no nested "order" key): order_id,
        # fill_count, remaining_count, average_fill_price, ... (fixed-point strings).
        order_id = str(resp.get("order_id") or "unknown")
        fill_count = _fp(resp.get("fill_count"))
        avg_fill = _fp(resp.get("average_fill_price"))      # YES-denominated VWAP

        if fill_count <= 0:
            # IOC/FOK with no marketable liquidity — nothing filled, no position taken.
            # Logged (not silently dropped) but excluded from PnL by its status.
            return _log_and_return(candidate, status="unfilled", order_id=order_id)

        # Overwrite the simulated fill with the real one: average_fill_price is YES-
        # denominated, so convert to the price of the side we actually hold, and recompute
        # committed dollars from the real filled contract count (handles partial fills).
        if avg_fill > 0:
            candidate.entry_price = avg_fill if candidate.side == "YES" else round(1.0 - avg_fill, 4)
            candidate.bet_amount = round(fill_count * candidate.entry_price, 2)

        return _log_and_return(candidate, status="executed", order_id=order_id)

    except Exception as e:  # noqa: BLE001
        return _log_and_return(candidate, status=f"error_{type(e).__name__}", order_id=None)


def _log_and_return(candidate: EdgeCandidate, status: str, order_id: str | None) -> dict:
    trade_id = logger.log_trade(
        tracked_item=candidate.tracked_item,
        market_id=candidate.market.condition_id,
        market_question=candidate.market.question,
        combination=combo_label(candidate.combination),
        direction=candidate.direction,
        num_signals=candidate.num_signals,
        blended_confidence=candidate.blended_confidence,
        market_price=candidate.market.yes_price,
        edge=candidate.edge,
        side=candidate.side,
        amount_usd=candidate.bet_amount,
        order_id=order_id,
        status=status,
        reasoning=candidate.reasoning,
        entry_price=candidate.entry_price,
        horizon=candidate.horizon,
    )
    return {
        "trade_id": trade_id,
        "tracked_item": candidate.tracked_item,
        "market": candidate.market.question,
        "combination": combo_label(candidate.combination),
        "side": candidate.side,
        "amount": candidate.bet_amount,
        "edge": candidate.edge,
        "status": status,
        "order_id": order_id,
    }
