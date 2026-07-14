"""
Simulates a resting GTC limit order for synthetic_wheel.py's paper mode.

PaperOrderGateway fills are immediate -- there's no real order book to rest a
limit order in. This module is the poll-based substitute: record a target
price for a ticker, and each run check whether the market has now reached it;
if so, fill it as an immediate paper order and forget the pending record. This
mirrors exactly how the real wheel's GTC orders eventually fill: wait across
runs until price crosses the limit, then execute.

At most one pending order per ticker at a time, matching the real wheel's
sells_by_symbol/buys_by_symbol dicts (a ticker is either held with a resting
sell, or not held with a resting buy -- never both).
"""

from __future__ import annotations

import os
import sys
from dataclasses import asdict, dataclass
from typing import Dict

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import PAPER_WHEEL_ORDERS_PATH
from execution.atomic_json import atomic_write_json, read_json_or_default

DEFAULT_PENDING_ORDERS_PATH = PAPER_WHEEL_ORDERS_PATH


@dataclass(frozen=True)
class PendingPaperOrder:
    ticker: str
    side: str  # "buy" | "sell"
    target_price: float
    shares: int
    reason: str


def load_pending_orders(path: str = DEFAULT_PENDING_ORDERS_PATH) -> Dict[str, PendingPaperOrder]:
    data = read_json_or_default(path, {})
    return {ticker: PendingPaperOrder(**fields) for ticker, fields in data.items()}


def save_pending_orders(orders: Dict[str, PendingPaperOrder], path: str = DEFAULT_PENDING_ORDERS_PATH) -> None:
    atomic_write_json(path, {ticker: asdict(order) for ticker, order in orders.items()})


def record_pending_order(
    ticker: str, side: str, target_price: float, shares: int, reason: str,
    path: str = DEFAULT_PENDING_ORDERS_PATH,
) -> None:
    orders = load_pending_orders(path)
    orders[ticker] = PendingPaperOrder(
        ticker=ticker, side=side, target_price=target_price, shares=shares, reason=reason
    )
    save_pending_orders(orders, path)


def remove_pending_order(ticker: str, path: str = DEFAULT_PENDING_ORDERS_PATH) -> None:
    orders = load_pending_orders(path)
    if ticker in orders:
        del orders[ticker]
        save_pending_orders(orders, path)


__all__ = [
    "DEFAULT_PENDING_ORDERS_PATH",
    "PendingPaperOrder",
    "load_pending_orders",
    "record_pending_order",
    "remove_pending_order",
    "save_pending_orders",
]
