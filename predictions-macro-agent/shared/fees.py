"""
Kalshi trading fees (so paper P/L is honest, not pre-fee).

Kalshi charges a trade fee per fill, roughly `ceil(rate * contracts * price * (1-price))`
rounded up to the cent (see docs.kalshi.com/getting_started/fee_rounding). It's charged on
every fill: on entry (the buy), and again on an early-exit sell — but NOT on settlement to
resolution (holding to expiry has no exit fee). `price*(1-price)` peaks at 0.5 and vanishes at
the extremes, so cheap/expensive contracts are nearly free while 50/50 contracts cost the most.
"""
from __future__ import annotations

import math

import config


def trade_fee(price: float, contracts: float) -> float:
    """Fee for a single fill of `contracts` at `price` (dollars, 0-1), rounded up to the cent."""
    p = min(max(price, 0.0), 1.0)
    raw = config.KALSHI_FEE_RATE * max(0.0, contracts) * p * (1.0 - p)
    # round(...,6) first so float noise (e.g. 42.0000000004) doesn't over-round the ceil up a cent.
    return math.ceil(round(raw * 100, 6)) / 100.0


def entry_fee(entry_price: float, amount_usd: float) -> float:
    """Entry-fill fee for buying `amount_usd` worth of a side priced at `entry_price`."""
    if entry_price <= 0:
        return 0.0
    return trade_fee(entry_price, amount_usd / entry_price)
