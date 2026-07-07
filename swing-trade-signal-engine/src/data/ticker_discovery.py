"""
Ticker discovery: pulls a fresh, ephemeral candidate list each run from free
sources — Yahoo Finance's built-in movers/screener (via yfinance, no API key)
and the existing Finnhub earnings calendar (already used for the options
earnings-blackout filter).

Nothing here is persisted between runs. Each call recomputes today's
candidates from scratch and returns them; nothing is written back anywhere.
A ticker that was a mover yesterday simply won't reappear today unless it's
still a mover today — there's no accumulating list to prune.

Discovered tickers are meant to be UNIONED with a fixed curated list (see
main.py's --discover flag), then screened by the exact same downstream
pipeline (HeadAgent's ATR%/volume/trend filters, position caps, duplicate-
position guard) as the curated tickers — this module only widens the
candidate pool, it makes no trading decisions itself.
"""

from __future__ import annotations

import datetime
import re
import sys
from typing import TYPE_CHECKING, List, Optional, Set

import yfinance as yf
from yfinance.screener.query import EquityQuery

if TYPE_CHECKING:
    from config import DiscoveryConfig
    from data.calendar_client import CalendarClient

_TICKER_PATTERN = re.compile(r"^[A-Z]{1,5}$")  # plain US equity symbols only — excludes
# foreign-exchange suffixed symbols (e.g. "000725.SZ", "LTM.SN") that a broad
# region-filtered screen can still occasionally include.

_PREDEFINED_SCREENS = ["day_gainers", "day_losers", "most_actives"]


class TickerDiscoveryClient:
    """Pulls fresh candidate tickers from free Yahoo Finance + Finnhub sources."""

    def __init__(
        self,
        calendar_client: Optional["CalendarClient"] = None,
        min_price: float = 1.0,
        max_price: float = 75.0,
        min_volume: int = 3_000_000,
    ):
        self.calendar_client = calendar_client
        self.min_price = min_price
        self.max_price = max_price
        self.min_volume = min_volume

    def _is_valid_symbol(self, symbol: str) -> bool:
        return bool(symbol) and bool(_TICKER_PATTERN.match(symbol))

    def discover_from_movers(self, per_screen_count: int = 15) -> List[str]:
        """Today's day_gainers/day_losers/most_actives, filtered to price/volume bounds."""
        found: List[str] = []
        for screen_name in _PREDEFINED_SCREENS:
            try:
                result = yf.screen(screen_name, count=per_screen_count)
            except Exception as e:
                print(f"[TickerDiscoveryClient] Error pulling screen '{screen_name}': {e}", file=sys.stderr)
                continue

            for quote in result.get("quotes", []):
                symbol = quote.get("symbol", "")
                price = quote.get("regularMarketPrice")
                volume = quote.get("regularMarketVolume")
                if not self._is_valid_symbol(symbol):
                    continue
                if price is None or not (self.min_price <= price <= self.max_price):
                    continue
                if volume is None or volume < self.min_volume:
                    continue
                found.append(symbol)
        return found

    def discover_from_filtered_screen(self, count: int = 15) -> List[str]:
        """Custom query: US-listed equities directly within price/volume bounds."""
        try:
            # yfinance's own EquityQuery.__init__ type hint (List[QueryBase] | List[str] |
            # List[Real], homogeneous only) is stricter than what its internal gt/lt validator
            # actually accepts (List[Union[str, Real]] — verified in yfinance's own source,
            # _validate_gt_lt). A [field_name, value] pair is the library's documented,
            # correct usage and works with real live data (confirmed) — the mismatch is an
            # imprecision in yfinance's bundled type stub, not a bug here.
            query = EquityQuery(
                "and",
                [
                    EquityQuery("gt", ["intradayprice", self.min_price]),  # type: ignore
                    EquityQuery("lt", ["intradayprice", self.max_price]),  # type: ignore
                    EquityQuery("gt", ["dayvolume", self.min_volume]),  # type: ignore
                    EquityQuery("eq", ["region", "us"]),
                ],
            )
            result = yf.screen(query, count=count, sortField="dayvolume", sortAsc=False)
        except Exception as e:
            print(f"[TickerDiscoveryClient] Error running filtered screen: {e}", file=sys.stderr)
            return []

        return [
            q.get("symbol", "")
            for q in result.get("quotes", [])
            if self._is_valid_symbol(q.get("symbol", ""))
        ]

    def discover_from_earnings_calendar(self, within_days: int = 7, limit: int = 15) -> List[str]:
        """Companies reporting earnings soon (requires FINNHUB_API_KEY on calendar_client)."""
        if self.calendar_client is None:
            return []

        today = datetime.date.today()
        horizon = today + datetime.timedelta(days=within_days)
        try:
            events = self.calendar_client.get_earnings_calendar(today, horizon)
        except Exception as e:
            print(f"[TickerDiscoveryClient] Error fetching earnings calendar: {e}", file=sys.stderr)
            return []

        symbols: List[str] = []
        for event in sorted(events, key=lambda e: e.date):
            if self._is_valid_symbol(event.ticker) and event.ticker not in symbols:
                symbols.append(event.ticker)
            if len(symbols) >= limit:
                break
        return symbols

    def discover(self, exclude: Optional[Set[str]] = None, max_total: int = 10) -> List[str]:
        """Union all sources, dedupe, drop anything already known, cap the total."""
        exclude = exclude or set()
        discovered: List[str] = []

        for source_fn in (
            self.discover_from_movers,
            self.discover_from_filtered_screen,
            self.discover_from_earnings_calendar,
        ):
            for symbol in source_fn():
                if symbol in exclude or symbol in discovered:
                    continue
                discovered.append(symbol)
                if len(discovered) >= max_total:
                    return discovered

        return discovered


def discover_extra_tickers(
    base_tickers: List[str],
    discovery_config: "DiscoveryConfig",
    finnhub_api_key: str = "",
    calendar_client: Optional["CalendarClient"] = None,
) -> List[str]:
    """
    Fresh, ephemeral candidate tickers for today only, logged to stdout.

    Shared by main.py's --discover flag and discover_and_evaluate.py so the
    discovery-client construction/logging isn't duplicated between them.
    Accepts an existing calendar_client so callers that need it for something
    else afterward (e.g. an earnings-blackout filter) can reuse the same
    instance instead of constructing a second one.
    """
    if calendar_client is None:
        from data.calendar_client import CalendarClient

        calendar_client = CalendarClient(finnhub_api_key=finnhub_api_key)

    discovery_client = TickerDiscoveryClient(
        calendar_client=calendar_client,
        min_price=discovery_config.min_price,
        max_price=discovery_config.max_price,
        min_volume=discovery_config.min_volume,
    )
    discovered = discovery_client.discover(
        exclude=set(base_tickers), max_total=discovery_config.max_tickers
    )
    if discovered:
        print(f"[discover] Found {len(discovered)} additional candidate(s) today: {discovered}")
    else:
        print("[discover] No new candidates found today.")
    return discovered
