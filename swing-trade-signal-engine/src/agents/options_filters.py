"""
Shared option-contract filtering/selection helpers.

Extracted from OptionsAgent (the CSP/CC wheel) so DirectionalOptionsAgent (long
calls/puts) can reuse the exact same liquidity/earnings/delta-selection logic
without duplicating it or reaching into another class's private methods.
"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING, List, Optional

from data.options_data_client import OptionContractSnapshot

if TYPE_CHECKING:
    from data.calendar_client import CalendarClient


def filter_liquidity(
    contracts: List[OptionContractSnapshot],
    min_open_interest: int,
    max_bid_ask_spread_percent: float,
) -> List[OptionContractSnapshot]:
    return [
        c for c in contracts
        if c.open_interest >= min_open_interest
        and c.bid_ask_spread_percent <= max_bid_ask_spread_percent
    ]


def filter_earnings(
    ticker: str,
    contracts: List[OptionContractSnapshot],
    calendar_client: Optional["CalendarClient"],
    max_dte: int,
    earnings_blackout_days: int,
) -> List[OptionContractSnapshot]:
    if calendar_client is None or not contracts:
        return contracts

    horizon_days = max_dte + earnings_blackout_days + 5
    earnings_date = calendar_client.ticker_next_earnings_date(ticker, within_days=horizon_days)
    if earnings_date is None:
        return contracts

    blackout_start = earnings_date - datetime.timedelta(days=earnings_blackout_days)
    filtered = []
    for c in contracts:
        expiration_date = datetime.date.fromisoformat(c.expiration)
        if expiration_date >= blackout_start:
            continue  # contract's expiration crosses (or is too close to) the earnings date
        filtered.append(c)

    if len(filtered) < len(contracts):
        print(
            f"[options_filters] {ticker}: filtered {len(contracts) - len(filtered)} contract(s) "
            f"crossing earnings on {earnings_date.isoformat()} (blackout starts {blackout_start.isoformat()})."
        )
    return filtered


def select_closest_to_delta(
    contracts: List[OptionContractSnapshot], target_delta: float
) -> OptionContractSnapshot:
    """Closest |delta| to target; ties broken by highest open interest, then narrowest spread."""
    return sorted(
        contracts,
        key=lambda c: (
            round(abs(c.approx_delta - target_delta), 2),
            -c.open_interest,
            c.bid_ask_spread_percent,
        ),
    )[0]
