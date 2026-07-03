"""
Shared data models for the Kalshi Macro Edge Agent.

The Signal dataclass is the single normalized unit every sub-agent publishes to the
signal bus. The TrackedItem dataclass describes one watchlist entry (a commodity, BTC,
or a publicly-traded consumer company) and how each sub-agent should source data for it.

Written fresh for this repo — the reference project had no equivalent (it worked off a
single news classification, not a multi-agent normalized signal bus).
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone

# Canonical signal types. Quant is the mandatory anchor; the master agent never
# generates an edge combination that excludes it.
SIGNAL_TYPES = ("quant", "sentiment", "buzz", "calendar", "history")
DIRECTIONS = ("bullish", "bearish", "neutral")


@dataclass
class Signal:
    """A normalized reading published by a single sub-agent for a single tracked item.

    direction  — bullish/bearish/neutral (calendar is typically neutral; it contributes
                 timing/impact context rather than a directional vote)
    confidence — 0.0-1.0 (materiality for sentiment, |momentum| strength for quant,
                 trend strength for buzz, event impact for calendar, pattern strength for
                 history)
    detail     — free-form human-readable context (headline, momentum %, event name...)
    published_at — ISO-8601 UTC timestamp string
    """

    tracked_item: str
    signal_type: str
    direction: str
    confidence: float
    detail: str = ""
    published_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def __post_init__(self):
        if self.signal_type not in SIGNAL_TYPES:
            raise ValueError(f"invalid signal_type: {self.signal_type!r}")
        if self.direction not in DIRECTIONS:
            self.direction = "neutral"
        self.confidence = max(0.0, min(1.0, float(self.confidence)))

    def age_seconds(self, now: datetime | None = None) -> float:
        now = now or datetime.now(timezone.utc)
        try:
            pub = datetime.fromisoformat(self.published_at)
        except (ValueError, TypeError):
            return float("inf")
        if pub.tzinfo is None:
            pub = pub.replace(tzinfo=timezone.utc)
        return (now - pub).total_seconds()

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class TrackedItem:
    """One watchlist entry plus per-sub-agent sourcing hints.

    Every tracked item MUST have a continuously-quoted price (quant_symbol), because
    quant is a required signal — items without one are ineligible by design.
    """

    key: str                      # short id, e.g. "gold", "btc", "chipotle"
    name: str                     # display name
    asset_class: str              # "commodity" | "crypto" | "equity"
    quant_symbol: str             # yfinance ticker (GC=F) or crypto pair (BTC-USD)
    quant_source: str = "yfinance"  # "yfinance" | "coinbase"
    twelvedata_symbol: str = ""   # optional TwelveData symbol (e.g. "XAU/USD") — reliable backup
    market_keywords: list[str] = field(default_factory=list)  # for Kalshi matching
    # Kalshi series tickers whose markets track this item (e.g. ["KXGOLDW","KXGOLDD"]).
    # Market discovery fetches /markets?series_ticker=<s> per series — targeted, not a global
    # scan — since Kalshi's global market list is dominated by tens of thousands of sports
    # markets. Empty -> the item has no Kalshi markets (ineligible until series are added).
    kalshi_series: list[str] = field(default_factory=list)
    # Sentiment
    rss_feeds: list[str] = field(default_factory=list)
    x_accounts: list[str] = field(default_factory=list)       # curated — X deferred
    # Buzz
    stocktwits_symbol: str = ""
    reddit_query: str = ""
    google_trends_term: str = ""
    # Calendar
    earnings_symbol: str = ""     # equities only
    calendar_country: str = ""    # e.g. "US" for macro relevance

    def has_quant(self) -> bool:
        return bool(self.quant_symbol)
