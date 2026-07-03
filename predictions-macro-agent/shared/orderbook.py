"""
Order-book fill simulation (NEW).

For realistic dry-run accounting, the recorded entry price should be what we'd actually FILL
at when buying a side — the volume-weighted price of walking the live order book — not
the mid/last price. This closes the last gap in the paper-PnL model (spread/slippage).

This module queries Kalshi's public /orderbook endpoint to simulate fills using binary reciprocity:
  - Buying YES is filled by selling NO to the highest NO bids (YES ask price = 1.0 - NO bid price).
  - Buying NO is filled by selling YES to the highest YES bids (NO ask price = 1.0 - YES bid price).
"""
from __future__ import annotations

import logging
import config

log = logging.getLogger(__name__)


def fetch_book(ticker: str) -> dict | None:
    """Fetch the public Kalshi order book for a ticker. None on any failure."""
    try:
        from shared import kalshi
        return kalshi.fetch_orderbook(ticker)
    except Exception as e:
        log.debug("[orderbook] fetch %s: %s", ticker, e)
        return None


def vwap_buy(bids: list[list[str]], dollars: float) -> tuple[float, float]:
    """Volume-weighted fill price to BUY `dollars` worth of contracts,
    walking bids of the OPPOSITE side (reciprocity: YES asks = 1 - NO bids; NO asks = 1 - YES bids).
    Bids are pairs of [price_dollars_str, count_fp_str].
    Returns (vwap_price, dollars_filled)."""
    levels = []
    for bid in bids:
        try:
            bid_price = float(bid[0])
            count = float(bid[1])
            ask_price = 1.0 - bid_price
            if ask_price > 0 and count > 0:
                levels.append((ask_price, count))
        except (ValueError, IndexError, TypeError):
            continue

    levels.sort(key=lambda x: x[0])  # sort ascending by ask price (cheapest first)
    spent = 0.0
    shares = 0.0
    for price, size in levels:
        take = min(dollars - spent, price * size)
        if take <= 0:
            break
        shares += take / price
        spent += take
        if spent >= dollars - 1e-9:
            break
    if shares <= 0:
        return 0.0, 0.0
    return spent / shares, spent


def simulated_fill_price(ticker: str, side: str, dollars: float, fallback: float) -> float:
    """Book-aware fill price for buying `dollars` of YES or NO on `ticker`;
    `fallback` (the mid) on any failure, thin/empty book, or bad input."""
    if not ticker or dollars <= 0 or side.upper() not in ("YES", "NO"):
        return fallback
    book = fetch_book(ticker)
    if not book or not isinstance(book, dict):
        return fallback

    # To buy YES, we walk the NO bids
    # To buy NO, we walk the YES bids
    bids = book.get("no_dollars", []) if side.upper() == "YES" else book.get("yes_dollars", [])
    if not bids:
        return fallback

    vwap, filled = vwap_buy(bids, dollars)
    if vwap <= 0 or filled <= 0:
        return fallback
    return round(vwap, 4)
