"""
Trading calendar client: macro economic events (CPI, NFP, GDP, etc. — the
ForexFactory-style "high impact" calendar) and company earnings dates.

Macro economic events: FRED (St. Louis Fed) — free, no paid tier, government-run.
Finnhub's own economic-calendar endpoint was tried first but is premium-only as
of this writing (confirmed via a live 403), so it isn't used here. FRED tracks
data *release* schedules for a curated list of major indicators (see
_FRED_RELEASES below) rather than a single unified feed, and it does not cover
FOMC meeting/rate-decision dates (those aren't a FRED "release") — a known gap.
JBlanked (aggregates MQL5/ForexFactory/FxStreet, covers 8 major currencies and
FOMC-style events) was evaluated as a closer ForexFactory clone but its free
tier is limited to 1 request/day, so it's left for future exploration rather
than wired in now.

Earnings dates: Finnhub free tier (works fine), with a yfinance fallback
requiring zero API key so the earnings-blackout filter in options_agent.py
still works with no external credentials configured at all.
"""

from __future__ import annotations

import datetime
import sys
from dataclasses import dataclass
from typing import List, Optional

import requests

FINNHUB_BASE_URL = "https://finnhub.io/api/v1"
FRED_BASE_URL = "https://api.stlouisfed.org/fred"
REQUEST_TIMEOUT_SECONDS = 10

# Curated FRED release IDs for major US macro indicators, with a manually
# assigned impact level (FRED doesn't provide impact ratings — these are the
# releases that reliably move markets, roughly matching ForexFactory's "red/
# orange folder" USD events). FOMC decisions are intentionally absent — see
# module docstring.
_FRED_RELEASES = [
    (10, "Consumer Price Index (CPI)", "high"),
    (50, "Employment Situation (NFP)", "high"),
    (53, "Gross Domestic Product (GDP)", "high"),
    (54, "Personal Income and Outlays (PCE)", "high"),
    (46, "Producer Price Index (PPI)", "medium"),
    (9, "Advance Retail Sales", "medium"),
    (180, "Unemployment Insurance Weekly Claims", "medium"),
    (27, "New Residential Construction (Housing Starts)", "medium"),
]


@dataclass(frozen=True)
class EconomicEvent:
    """A single macro economic calendar entry."""

    event: str
    country: str
    impact: str  # "high" | "medium" | "low"
    date: datetime.date
    event_time: Optional[datetime.datetime]  # None when only the date is known (e.g. FRED)
    actual: Optional[float]
    estimate: Optional[float]
    previous: Optional[float]


@dataclass(frozen=True)
class EarningsEvent:
    """A single company earnings calendar entry."""

    ticker: str
    date: datetime.date
    hour: Optional[str]  # "bmo" (before market open) | "amc" (after close) | "dmh"
    eps_estimate: Optional[float]
    source: str  # "finnhub" | "yfinance"


class CalendarClient:
    """Macro economic events (FRED) + company earnings (Finnhub, yfinance fallback)."""

    def __init__(self, finnhub_api_key: str = "", fred_api_key: str = ""):
        self.finnhub_api_key = finnhub_api_key
        self.fred_api_key = fred_api_key
        self._warned_no_finnhub_key = False
        self._warned_no_fred_key = False

    def _warn_no_finnhub_key_once(self) -> None:
        if not self._warned_no_finnhub_key:
            print(
                "[CalendarClient] No FINNHUB_API_KEY configured — earnings dates "
                "will fall back to yfinance.",
                file=sys.stderr,
            )
            self._warned_no_finnhub_key = True

    def _warn_no_fred_key_once(self) -> None:
        if not self._warned_no_fred_key:
            print(
                "[CalendarClient] No FRED_API_KEY configured — macro economic "
                "calendar is unavailable (get a free key: "
                "https://fred.stlouisfed.org/docs/api/api_key.html).",
                file=sys.stderr,
            )
            self._warned_no_fred_key = True

    def get_economic_events(
        self,
        from_date: datetime.date,
        to_date: datetime.date,
        country: str = "US",
    ) -> List[EconomicEvent]:
        """Fetch macro economic calendar events (CPI, NFP, GDP, etc.) in a date range."""
        if country and country != "US":
            return []  # FRED only covers US releases.
        if not self.fred_api_key:
            self._warn_no_fred_key_once()
            return []

        events: List[EconomicEvent] = []
        for release_id, name, impact in _FRED_RELEASES:
            try:
                resp = requests.get(
                    f"{FRED_BASE_URL}/release/dates",
                    params={
                        "release_id": release_id,
                        "api_key": self.fred_api_key,
                        "file_type": "json",
                        "realtime_start": from_date.isoformat(),
                        "realtime_end": to_date.isoformat(),
                        "include_release_dates_with_no_data": "true",
                    },
                    timeout=REQUEST_TIMEOUT_SECONDS,
                )
                if resp.status_code != 200:
                    print(
                        f"[CalendarClient] FRED release {release_id} ({name}) request "
                        f"failed: HTTP {resp.status_code} — {resp.text[:200]}",
                        file=sys.stderr,
                    )
                    continue

                for item in resp.json().get("release_dates", []) or []:
                    date_str = item.get("date")
                    if not date_str:
                        continue
                    try:
                        event_date = datetime.date.fromisoformat(date_str)
                    except ValueError:
                        continue
                    events.append(
                        EconomicEvent(
                            event=name,
                            country="US",
                            impact=impact,
                            date=event_date,
                            event_time=None,  # FRED gives dates, not release times
                            actual=None,
                            estimate=None,
                            previous=None,
                        )
                    )
            except Exception as e:
                print(f"[CalendarClient] Error fetching FRED release {release_id} ({name}): {e}", file=sys.stderr)

        return sorted(events, key=lambda e: (e.date, e.event))

    def get_high_impact_events(
        self, from_date: datetime.date, to_date: datetime.date, country: str = "US"
    ) -> List[EconomicEvent]:
        """Convenience filter: only impact == 'high' events in the date range."""
        return [
            e for e in self.get_economic_events(from_date, to_date, country)
            if e.impact == "high"
        ]

    def get_earnings_calendar(
        self,
        from_date: datetime.date,
        to_date: datetime.date,
        tickers: Optional[List[str]] = None,
    ) -> List[EarningsEvent]:
        """
        Fetch company earnings dates in a date range, optionally filtered to `tickers`.
        Uses Finnhub if an API key is configured; otherwise falls back to yfinance
        per-ticker lookups (requires `tickers` to be provided in that case).
        """
        if self.finnhub_api_key:
            events = self._get_earnings_from_finnhub(from_date, to_date)
            if events is not None:
                if tickers:
                    wanted = {t.upper() for t in tickers}
                    events = [e for e in events if e.ticker.upper() in wanted]
                return events

            # `None` (not `[]`) means the Finnhub request itself failed — not that
            # there were legitimately no earnings in range. Falling straight back to
            # yfinance here (rather than treating the failure as "no earnings") is
            # what keeps options_agent.py's earnings-blackout filter from silently
            # going dark on a transient Finnhub outage.
            print(
                "[CalendarClient] Finnhub earnings request failed — falling back to yfinance.",
                file=sys.stderr,
            )
            if not tickers:
                return []
            return self._get_earnings_from_yfinance(tickers, from_date, to_date)

        self._warn_no_finnhub_key_once()
        if not tickers:
            return []
        return self._get_earnings_from_yfinance(tickers, from_date, to_date)

    def _get_earnings_from_finnhub(
        self, from_date: datetime.date, to_date: datetime.date
    ) -> Optional[List[EarningsEvent]]:
        """Returns None on request failure (HTTP error/exception) — distinct from
        a successful response with no earnings in range, which returns []."""
        try:
            resp = requests.get(
                f"{FINNHUB_BASE_URL}/calendar/earnings",
                params={
                    "from": from_date.isoformat(),
                    "to": to_date.isoformat(),
                    "token": self.finnhub_api_key,
                },
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            if resp.status_code != 200:
                print(
                    f"[CalendarClient] Earnings calendar request failed: "
                    f"HTTP {resp.status_code} — {resp.text[:200]}",
                    file=sys.stderr,
                )
                return None

            raw_events = resp.json().get("earningsCalendar", []) or []
            events: List[EarningsEvent] = []
            for item in raw_events:
                date_str = item.get("date")
                if not date_str:
                    continue
                try:
                    event_date = datetime.date.fromisoformat(date_str)
                except ValueError:
                    continue
                events.append(
                    EarningsEvent(
                        ticker=item.get("symbol", ""),
                        date=event_date,
                        hour=item.get("hour"),
                        eps_estimate=item.get("epsEstimate"),
                        source="finnhub",
                    )
                )
            return events
        except Exception as e:
            print(f"[CalendarClient] Error fetching earnings calendar: {e}", file=sys.stderr)
            return None

    def _get_earnings_from_yfinance(
        self, tickers: List[str], from_date: datetime.date, to_date: datetime.date
    ) -> List[EarningsEvent]:
        import yfinance as yf

        events: List[EarningsEvent] = []
        for ticker in tickers:
            try:
                dates_df = yf.Ticker(ticker).get_earnings_dates(limit=8)
                if dates_df is None or dates_df.empty:
                    continue
                for ts in dates_df.index:
                    event_date = ts.date()
                    if from_date <= event_date <= to_date:
                        events.append(
                            EarningsEvent(
                                ticker=ticker,
                                date=event_date,
                                hour=None,
                                eps_estimate=None,
                                source="yfinance",
                            )
                        )
            except Exception as e:
                print(f"[CalendarClient] yfinance earnings lookup failed for {ticker}: {e}", file=sys.stderr)
        return events

    def ticker_next_earnings_date(
        self, ticker: str, within_days: int = 90
    ) -> Optional[datetime.date]:
        """Return the next known earnings date for `ticker` within `within_days`, if any."""
        today = datetime.date.today()
        horizon = today + datetime.timedelta(days=within_days)
        events = self.get_earnings_calendar(today, horizon, tickers=[ticker])
        if not events:
            return None
        return min(e.date for e in events)
