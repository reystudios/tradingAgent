"""
Order execution — dry-run by default, live CLOB when explicitly enabled.

PORTED close to as-is from polymarket-pipeline/executor.py: the DRY_RUN gate, the
daily-loss-limit pre-check, the py_clob_client order construction, the ImportError/
Exception -> status-string handling, and the async wrapper. ADAPTED only to take an
EdgeCandidate (carrying the winning combination) instead of the reference Signal, and to
log the combination/direction/num_signals columns.

SAFETY: a live order is placed only when DRY_RUN is False AND --live was passed (both
collapse into config.DRY_RUN here — cli.py sets DRY_RUN=False only under --live).
"""
from __future__ import annotations

import asyncio

import config
import logger
from edge import EdgeCandidate, combo_label
from shared.markets import get_token_id


def execute_edge(candidate: EdgeCandidate) -> dict:
    """Execute (or dry-run) a single deduped edge candidate."""
    daily_spent = abs(logger.get_daily_pnl())
    if daily_spent + candidate.bet_amount > config.DAILY_LOSS_LIMIT_USD:
        return _log_and_return(candidate, status="rejected_daily_limit", order_id=None)

    if config.DRY_RUN:
        return _log_and_return(candidate, status="dry_run", order_id=None)

    return _execute_live(candidate)


async def execute_edge_async(candidate: EdgeCandidate) -> dict:
    return await asyncio.get_event_loop().run_in_executor(None, execute_edge, candidate)


def _execute_live(candidate: EdgeCandidate) -> dict:
    """Place a real order via the Polymarket CLOB client. Ported from the reference."""
    try:
        from py_clob_client.client import ClobClient
        from py_clob_client.clob_types import OrderArgs, OrderType

        client = ClobClient(
            host=config.POLYMARKET_HOST,
            key=config.POLYMARKET_API_KEY,
            chain_id=137,
            funder=config.POLYMARKET_PRIVATE_KEY,
        )
        client.set_api_creds(client.create_or_derive_api_creds())

        token_id = get_token_id(candidate.market, candidate.side)
        if not token_id:
            return _log_and_return(candidate, status="error_no_token", order_id=None)

        price = (candidate.market.yes_price if candidate.side == "YES"
                 else candidate.market.no_price)
        order_args = OrderArgs(price=price, size=candidate.bet_amount,
                               side="BUY", token_id=token_id)
        signed = client.create_order(order_args)
        resp = client.post_order(signed, OrderType.GTC)
        order_id = resp.get("orderID", resp.get("id", "unknown"))
        return _log_and_return(candidate, status="executed", order_id=order_id)

    except ImportError:
        return _log_and_return(candidate, status="error_no_clob_client", order_id=None)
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
