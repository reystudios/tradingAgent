"""
Configuration for the Polymarket Macro Edge Agent.

Ported and extended from polymarket-pipeline/config.py:
  - Kept: DRY_RUN, MAX_BET_USD, DAILY_LOSS_LIMIT_USD, EDGE_THRESHOLD,
    MAX_VOLUME_USD/MIN_VOLUME_USD niche filter, Anthropic + Polymarket CLOB keys.
  - Added: the tracked-item watchlist, per-signal freshness TTLs, per-combination
    evaluation thresholds and signal weights, curated-X account lists (deferred),
    and calendar/buzz data-source keys.

Every API key comes from the environment via .env — nothing is hardcoded or committed.
"""
from __future__ import annotations

import os

from dotenv import load_dotenv

from shared.models import TrackedItem

load_dotenv()


# ------------------------------------------------------------------ API keys
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")

# Polymarket CLOB (only needed for --live execution)
POLYMARKET_API_KEY = os.getenv("POLYMARKET_API_KEY", "")
POLYMARKET_API_SECRET = os.getenv("POLYMARKET_API_SECRET", "")
POLYMARKET_API_PASSPHRASE = os.getenv("POLYMARKET_API_PASSPHRASE", "")
POLYMARKET_PRIVATE_KEY = os.getenv("POLYMARKET_PRIVATE_KEY", "")
POLYMARKET_HOST = "https://clob.polymarket.com"

# Calendar agent — FMP economic + earnings calendar (free tier; ForexFactory scraping
# is disallowed by their terms, so we use an API instead).
FMP_API_KEY = os.getenv("FMP_API_KEY", "")

# Buzz agent — X is deferred (free tier can't read timelines / recent search). These
# keyless sources work now; X_BEARER_TOKEN enables the X source when set.
X_BEARER_TOKEN = os.getenv("X_BEARER_TOKEN", "")           # deferred / optional
REDDIT_CLIENT_ID = os.getenv("REDDIT_CLIENT_ID", "")       # optional (PRAW)
REDDIT_CLIENT_SECRET = os.getenv("REDDIT_CLIENT_SECRET", "")
REDDIT_USER_AGENT = os.getenv("REDDIT_USER_AGENT", "polymarket-macro-agent/0.1")

# Optional backup quant price source
TWELVEDATA_API_KEY = os.getenv("TWELVEDATA_API_KEY", "")


# ------------------------------------------------------------------ Models
CLASSIFICATION_MODEL = os.getenv("CLASSIFICATION_MODEL", "claude-haiku-4-5-20251001")


# ------------------------------------------------------------------ Risk / execution
DRY_RUN = os.getenv("DRY_RUN", "true").lower() == "true"
MAX_BET_USD = float(os.getenv("MAX_BET_USD", "25"))
DAILY_LOSS_LIMIT_USD = float(os.getenv("DAILY_LOSS_LIMIT_USD", "100"))
EDGE_THRESHOLD = float(os.getenv("EDGE_THRESHOLD", "0.10"))

# Niche-market volume filter (same idea as the reference repo)
MAX_VOLUME_USD = float(os.getenv("MAX_VOLUME_USD", "500000"))
MIN_VOLUME_USD = float(os.getenv("MIN_VOLUME_USD", "1000"))


# ------------------------------------------------------------------ Combination eval
# Minimum blended confidence a combination must clear before edge sizing.
COMBINATION_CONFIDENCE_FLOOR = float(os.getenv("COMBINATION_CONFIDENCE_FLOOR", "0.55"))

# Weights used to blend confidence across a combination's signals. Quant dominates;
# buzz is deliberately the smallest so it can never drive a combination on its own.
SIGNAL_WEIGHTS = {
    "quant": 1.0,
    "sentiment": 0.7,
    "calendar": 0.5,
    "buzz": 0.3,
}

# Freshness TTLs (seconds). A signal older than its TTL is ignored by the master agent.
# NOTE: "fresh" was undefined in the design doc — these are the concrete windows.
# Quant moves fast; buzz/calendar are slow trend/proximity reads.
SIGNAL_TTL_SECONDS = {
    "quant": int(os.getenv("QUANT_TTL_SECONDS", "900")),        # 15 min
    "sentiment": int(os.getenv("SENTIMENT_TTL_SECONDS", "21600")),  # 6 h
    "buzz": int(os.getenv("BUZZ_TTL_SECONDS", "86400")),        # 24 h
    "calendar": int(os.getenv("CALENDAR_TTL_SECONDS", "86400")),  # 24 h
}

# Quant momentum lookback / threshold for calling a direction
QUANT_MOMENTUM_LOOKBACK = int(os.getenv("QUANT_MOMENTUM_LOOKBACK", "20"))  # bars
QUANT_MOMENTUM_MIN_PCT = float(os.getenv("QUANT_MOMENTUM_MIN_PCT", "0.5"))  # % move

# Calendar blackout: don't open ahead of a high-impact event within this window unless
# the blended confidence clears an elevated bar.
CALENDAR_BLACKOUT_HOURS = float(os.getenv("CALENDAR_BLACKOUT_HOURS", "12"))
CALENDAR_BLACKOUT_CONF = float(os.getenv("CALENDAR_BLACKOUT_CONF", "0.70"))

# Daemon loop intervals (seconds)
QUANT_INTERVAL = int(os.getenv("QUANT_INTERVAL", "300"))
SENTIMENT_INTERVAL = int(os.getenv("SENTIMENT_INTERVAL", "900"))
BUZZ_INTERVAL = int(os.getenv("BUZZ_INTERVAL", "3600"))
CALENDAR_INTERVAL = int(os.getenv("CALENDAR_INTERVAL", "3600"))
MASTER_INTERVAL = int(os.getenv("MASTER_INTERVAL", "120"))


# ------------------------------------------------------------------ Shared RSS
# Broad financial RSS used as the sentiment feed's baseline (no key required).
FINANCIAL_RSS_FEEDS = [
    "https://feeds.a.dj.com/rss/RSSMarketsMain.xml",
    "https://feeds.marketwatch.com/marketwatch/topstories",
    "https://feeds.content.dowjones.io/public/rss/mw_topstories",
]


# ------------------------------------------------------------------ Watchlist
# Every item has a continuously-quoted price -> quant-eligible. Consumer names are
# picked where social/marketing buzz is plausibly a leading indicator.
WATCHLIST: list[TrackedItem] = [
    TrackedItem(
        key="gold", name="Gold", asset_class="commodity",
        quant_symbol="GC=F", quant_source="yfinance",
        market_keywords=["gold"],
        google_trends_term="gold price",
        calendar_country="US",
    ),
    TrackedItem(
        key="silver", name="Silver", asset_class="commodity",
        quant_symbol="SI=F", quant_source="yfinance",
        market_keywords=["silver"],
        google_trends_term="silver price",
        calendar_country="US",
    ),
    TrackedItem(
        key="copper", name="Copper", asset_class="commodity",
        quant_symbol="HG=F", quant_source="yfinance",
        market_keywords=["copper"],
        google_trends_term="copper price",
        calendar_country="US",
    ),
    TrackedItem(
        key="wti", name="WTI Crude Oil", asset_class="commodity",
        quant_symbol="CL=F", quant_source="yfinance",
        market_keywords=["oil", "crude", "wti"],
        google_trends_term="oil price",
        calendar_country="US",
    ),
    TrackedItem(
        key="btc", name="Bitcoin", asset_class="crypto",
        quant_symbol="BTC-USD", quant_source="coinbase",
        market_keywords=["bitcoin", "btc"],
        stocktwits_symbol="BTC.X",
        reddit_query="Bitcoin",
        google_trends_term="bitcoin",
    ),
    TrackedItem(
        key="chipotle", name="Chipotle", asset_class="equity",
        quant_symbol="CMG", quant_source="yfinance",
        market_keywords=["chipotle", "cmg"],
        stocktwits_symbol="CMG",
        reddit_query="Chipotle",
        google_trends_term="Chipotle",
        earnings_symbol="CMG",
    ),
    TrackedItem(
        key="starbucks", name="Starbucks", asset_class="equity",
        quant_symbol="SBUX", quant_source="yfinance",
        market_keywords=["starbucks", "sbux"],
        stocktwits_symbol="SBUX",
        reddit_query="Starbucks",
        google_trends_term="Starbucks",
        earnings_symbol="SBUX",
    ),
    TrackedItem(
        key="nike", name="Nike", asset_class="equity",
        quant_symbol="NKE", quant_source="yfinance",
        market_keywords=["nike", "nke"],
        stocktwits_symbol="NKE",
        reddit_query="Nike",
        google_trends_term="Nike",
        earnings_symbol="NKE",
    ),
]

# Phase-1 test subset: one commodity + BTC + two consumer companies.
TEST_WATCHLIST_KEYS = ["btc", "gold", "chipotle", "starbucks"]


def get_watchlist(keys: list[str] | None = None) -> list[TrackedItem]:
    if not keys:
        return WATCHLIST
    wanted = set(keys)
    return [t for t in WATCHLIST if t.key in wanted]


def get_item(key: str) -> TrackedItem | None:
    for t in WATCHLIST:
        if t.key == key:
            return t
    return None
