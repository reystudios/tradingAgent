"""
Configuration for the Kalshi Macro Edge Agent.

Ported and extended from the reference pipeline's config.py:
  - Kept: DRY_RUN, MAX_BET_USD, DAILY_LOSS_LIMIT_USD, EDGE_THRESHOLD,
    MAX_VOLUME_USD/MIN_VOLUME_USD niche filter, Anthropic + Kalshi keys.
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


# Make ALL libraries verify TLS against the OS trust store — not just our shared/http.py, but
# the Anthropic SDK, yfinance/requests, pytrends, etc. This way a TLS-intercepting antivirus or
# proxy (e.g. Avast Web Shield) whose root CA Windows trusts — but certifi doesn't — doesn't
# break outbound HTTPS. Runs first (config is imported early everywhere); no-op if truststore
# is missing or verification is explicitly disabled via MACRO_INSECURE_SSL.
if os.getenv("MACRO_INSECURE_SSL", "").lower() not in ("1", "true", "yes"):
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------------ API keys
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

# Kalshi API credentials (only needed for --live execution)
KALSHI_KEY_ID = os.getenv("KALSHI_KEY_ID", "")
# Can be the raw PEM private key string
KALSHI_PRIVATE_KEY = os.getenv("KALSHI_PRIVATE_KEY", "")
# Or the absolute path to the .pem private key file
KALSHI_PRIVATE_KEY_PATH = os.getenv("KALSHI_PRIVATE_KEY_PATH", "")
# Default to True/Demo for safety
KALSHI_USE_DEMO = os.getenv("KALSHI_USE_DEMO", "true").lower() == "true"

# Calendar agent — FMP economic + earnings calendar (free tier; ForexFactory scraping
# is disallowed by their terms, so we use an API instead).
FMP_API_KEY = os.getenv("FMP_API_KEY", "")

# Buzz agent — X is deferred (free tier can't read timelines / recent search). These
# keyless sources work now; X_BEARER_TOKEN enables the X source when set.
X_BEARER_TOKEN = os.getenv("X_BEARER_TOKEN", "")           # deferred / optional
REDDIT_CLIENT_ID = os.getenv("REDDIT_CLIENT_ID", "")       # optional (PRAW)
REDDIT_CLIENT_SECRET = os.getenv("REDDIT_CLIENT_SECRET", "")
REDDIT_USER_AGENT = os.getenv("REDDIT_USER_AGENT", "kalshi-macro-agent/0.1")

# Optional backup quant price source
TWELVEDATA_API_KEY = os.getenv("TWELVEDATA_API_KEY", "")


# ------------------------------------------------------------------ Models
# Default LLM provider ("claude" | "gemini"). This SEEDS the active provider; the UI toggle
# (stored in the SQLite settings table) overrides it at runtime when set. Used by
# shared/llm.get_provider() as the fallback and by the UI's /api/config default.
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "claude").lower()
if LLM_PROVIDER not in ("claude", "gemini"):
    LLM_PROVIDER = "claude"

# Sentiment classifier — high volume (per item per cycle), batched, so keep it cheap/fast.
CLASSIFICATION_MODEL = os.getenv("CLASSIFICATION_MODEL", "claude-haiku-4-5-20251001")
# Market-semantics interpreter — LOW volume (capped per item + cached across restarts) and
# correctness-critical (it decides `applies` and which side YES means), so it's worth a
# stronger model. Defaults to Sonnet; override with INTERPRETER_MODEL.
INTERPRETER_MODEL = os.getenv("INTERPRETER_MODEL", "claude-sonnet-5")

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

# Max headlines classified per item per cycle (one batched API call covers them all).
SENTIMENT_MAX_HEADLINES = int(os.getenv("SENTIMENT_MAX_HEADLINES", "8"))


# ------------------------------------------------------------------ Risk / execution
DRY_RUN = os.getenv("DRY_RUN", "true").lower() == "true"
# Record the volume-weighted order-book fill price (spread/slippage aware) as the trade
# entry price instead of the mid. Reads the public /book endpoint; falls back to mid on any
# failure. Set false for fully offline dry-run.
BOOK_AWARE_FILLS = os.getenv("BOOK_AWARE_FILLS", "true").lower() == "true"
MAX_BET_USD = float(os.getenv("MAX_BET_USD", "25"))
DAILY_LOSS_LIMIT_USD = float(os.getenv("DAILY_LOSS_LIMIT_USD", "100"))
EDGE_THRESHOLD = float(os.getenv("EDGE_THRESHOLD", "0.10"))
# Strike-aware edge: our probability estimate = the market's implied probability nudged in the
# signal's favor by (EDGE_SHIFT_STRENGTH * blended_confidence) in LOG-ODDS space. A directional
# read moves the odds most near 50/50 and barely at the extremes, so edge = p_ours - price peaks
# on near-money mispricings and vanishes on longshots — no cheap-bias. This shift is the
# log-odds move at full confidence (1.0 ≈ market 0.50 -> ~0.62 at blended=0.5).
EDGE_SHIFT_STRENGTH = float(os.getenv("EDGE_SHIFT_STRENGTH", "1.0"))
# Liquidity/sanity band (the strike-aware math already de-weights extremes; this is a hard cut
# so we never touch deep out-of-money/in-the-money strikes). Above 0.85 is priced in.
EDGE_PRICE_FLOOR = float(os.getenv("EDGE_PRICE_FLOOR", "0.15"))

# ------------------------------------------------------------------ Capital / risk (realistic)
# Real starting bankroll. Sizing and exposure are fractions of THIS, so the agent behaves as
# if it truly has this much — it won't dump the whole account at once. Start small ($100).
BANKROLL_USD = float(os.getenv("BANKROLL_USD", "100"))
MIN_BET_USD = float(os.getenv("MIN_BET_USD", "1"))
# Per-trade cap as a fraction of bankroll (quarter-Kelly on edge, also capped by MAX_BET_USD).
MAX_TRADE_FRACTION = float(os.getenv("MAX_TRADE_FRACTION", "0.10"))   # <= $10 on a $100 bankroll
# Never hold more than this fraction of bankroll in open positions at once.
MAX_OPEN_EXPOSURE_FRACTION = float(os.getenv("MAX_OPEN_EXPOSURE_FRACTION", "0.60"))  # <= $60 deployed
# Throttle churn: at most this many NEW trades per item per master cycle, and this many OPEN
# positions per item at a time (stops dozens of near-identical fires on one item).
MAX_TRADES_PER_ITEM_PER_CYCLE = int(os.getenv("MAX_TRADES_PER_ITEM_PER_CYCLE", "1"))
MAX_OPEN_PER_ITEM = int(os.getenv("MAX_OPEN_PER_ITEM", "3"))
# A combination needs a NON-quant signal that is directional AND at least this confident to
# count as real support — stops buzz@0.00 from propping up an effectively quant-only trade.
SUPPORT_MIN_CONF = float(os.getenv("SUPPORT_MIN_CONF", "0.15"))

# ------------------------------------------------------------------ Exits (position mgmt)
# Close an open position early when its RETURN on the side price paid hits these (dry-run books
# the current mark; live places the offsetting order). Net of fees.
TAKE_PROFIT_PCT = float(os.getenv("TAKE_PROFIT_PCT", "0.40"))   # +40% -> take profit
STOP_LOSS_PCT = float(os.getenv("STOP_LOSS_PCT", "0.30"))       # -30% -> cut the loss
# Also exit when the QUANT signal that opened the position has flipped to the opposite
# direction (the thesis is gone), regardless of price.
EXIT_ON_SIGNAL_FLIP = os.getenv("EXIT_ON_SIGNAL_FLIP", "true").lower() == "true"

# Retention: prune combination-evaluation and signal rows older than this (they grow fast —
# the master logs every evaluation). Trades/outcomes/calibration are kept.
PRUNE_KEEP_DAYS = int(os.getenv("PRUNE_KEEP_DAYS", "7"))

# ------------------------------------------------------------------ Fees
# Kalshi trade fee ≈ ceil(rate * contracts * price * (1-price)), charged per fill — on entry,
# and again on an early-exit sell (holding to resolution has no exit fee). Makes P/L honest.
KALSHI_FEE_RATE = float(os.getenv("KALSHI_FEE_RATE", "0.07"))

# ------------------------------------------------------------------ Churn / slippage / correlation
# Don't re-enter the SAME market within this many seconds (reduces churn).
MARKET_COOLDOWN_SECONDS = int(os.getenv("MARKET_COOLDOWN_SECONDS", "1800"))  # 30 min
# Subtract the market's implied bid/ask spread (round-trip book cost) from the edge before the
# EDGE_THRESHOLD, so wide-spread markets must show more raw edge to fire.
SLIPPAGE_AWARE = os.getenv("SLIPPAGE_AWARE", "true").lower() == "true"
# Cap combined open exposure across correlated items (grouped by asset_class, e.g. BTC+ETH
# crypto) as a fraction of bankroll, so one theme can't consume the whole book.
MAX_GROUP_EXPOSURE_FRACTION = float(os.getenv("MAX_GROUP_EXPOSURE_FRACTION", "0.40"))
# One event ladder (same series + close date, different strikes — e.g. the KXSILVERMON
# July strikes) settles off the SAME closing price, so several positions on it are one
# correlated bet, not diversification. Cap open positions per event.
MAX_OPEN_PER_EVENT = int(os.getenv("MAX_OPEN_PER_EVENT", "1"))

# ------------------------------------------------------------------ Horizon-aware learning
# Learn WHERE we win, not only which signal combination: calibration is ALSO bucketed by
# (tracked_item, horizon) where horizon buckets time-to-resolution (daily <=2d, weekly <=10d,
# else monthly). Once a bucket has HORIZON_MIN_SAMPLES resolved outcomes it vetoes below
# HORIZON_ACCURACY_FLOOR % accuracy and scales confidence by its record (gentler bounds than
# the per-combination adjust — buckets accrue data slowly). E.g. if silver monthlies keep
# losing while BTC dailies keep winning, silver-monthly edges get dampened then vetoed.
HORIZON_MIN_SAMPLES = int(os.getenv("HORIZON_MIN_SAMPLES", "8"))
HORIZON_ACCURACY_FLOOR = float(os.getenv("HORIZON_ACCURACY_FLOOR", "40"))
# Capital efficiency: discount size (and selection priority) by time-to-resolution. A daily
# market recycles capital and produces calibration feedback within hours; a monthly locks
# both for weeks before the agent learns anything from it.
HORIZON_SIZE_FACTORS = {
    "daily": float(os.getenv("HORIZON_SIZE_FACTOR_DAILY", "1.0")),
    "weekly": float(os.getenv("HORIZON_SIZE_FACTOR_WEEKLY", "0.8")),
    "monthly": float(os.getenv("HORIZON_SIZE_FACTOR_MONTHLY", "0.5")),
    "": 1.0,      # unknown close time -> no discount
}

# Time-in-force for LIVE Kalshi orders (create-order v2 allowed values). Default
# immediate_or_cancel: take whatever the book offers now and cancel the rest, so we never
# leave a dangling resting order the paper-fill model can't see. Other valid values:
# "fill_or_kill" (all-or-nothing) and "good_till_canceled" (rests until filled/canceled).
_TIF_ALLOWED = ("immediate_or_cancel", "fill_or_kill", "good_till_canceled")
KALSHI_TIME_IN_FORCE = os.getenv("KALSHI_TIME_IN_FORCE", "immediate_or_cancel").lower()
if KALSHI_TIME_IN_FORCE not in _TIF_ALLOWED:
    KALSHI_TIME_IN_FORCE = "immediate_or_cancel"

# Niche-market volume filter (kept for opt-in use; OFF by default — Kalshi price markets
# often report 0 recorded volume yet are tradable, so a volume floor drops everything).
MAX_VOLUME_USD = float(os.getenv("MAX_VOLUME_USD", "500000"))
MIN_VOLUME_USD = float(os.getenv("MIN_VOLUME_USD", "1000"))

# Cap on markets evaluated (and LLM-interpreted) per item per cycle. A price series can list
# hundreds of strike/date markets; we keep the most tradeable — those nearest 50/50, where an
# edge is most likely and priced-in extremes are skipped — to bound cost and noise.
MAX_MARKETS_PER_ITEM = int(os.getenv("MAX_MARKETS_PER_ITEM", "25"))


# ------------------------------------------------------------------ Combination eval
# Minimum blended confidence a combination must clear before edge sizing.
COMBINATION_CONFIDENCE_FLOOR = float(os.getenv("COMBINATION_CONFIDENCE_FLOOR", "0.55"))

# Calibration-aware edges: once a combination has a track record of at least
# CALIBRATION_MIN_SAMPLES resolved outcomes (seeded from history + accrued live), veto it if
# its accuracy is below CALIBRATION_ACCURACY_FLOOR, and scale its blended confidence by how
# its accuracy compares to the 60% go-live bar (favor proven combinations, dampen weak ones).
# Combos without enough data are left neutral so they can build a record.
CALIBRATION_MIN_SAMPLES = int(os.getenv("CALIBRATION_MIN_SAMPLES", "20"))
CALIBRATION_ACCURACY_FLOOR = float(os.getenv("CALIBRATION_ACCURACY_FLOOR", "50"))

# Weights used to blend confidence across a combination's signals. Quant dominates;
# buzz is deliberately the smallest so it can never drive a combination on its own.
SIGNAL_WEIGHTS = {
    "quant": 1.0,
    "sentiment": 0.7,
    "calendar": 0.6,
    "history": 0.5,     # pattern read on the market's own price history — supplementary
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
    "history": int(os.getenv("HISTORY_TTL_SECONDS", "21600")),  # 6 h (candlestick patterns move slowly)
}

# Quant momentum: a SHORT and a LONG lookback. When they agree the read is confirmed (boosted);
# when they conflict it's dampened toward neutral — more robust than a single timeframe.
QUANT_MOMENTUM_LOOKBACK = int(os.getenv("QUANT_MOMENTUM_LOOKBACK", "20"))       # short, bars
QUANT_MOMENTUM_LOOKBACK_LONG = int(os.getenv("QUANT_MOMENTUM_LOOKBACK_LONG", "50"))  # long, bars
QUANT_MOMENTUM_MIN_PCT = float(os.getenv("QUANT_MOMENTUM_MIN_PCT", "0.5"))      # % move

# Calendar blackout: don't open ahead of a high-impact event within this window unless
# the blended confidence clears an elevated bar.
CALENDAR_BLACKOUT_HOURS = float(os.getenv("CALENDAR_BLACKOUT_HOURS", "12"))
CALENDAR_BLACKOUT_CONF = float(os.getenv("CALENDAR_BLACKOUT_CONF", "0.70"))

# Daemon loop intervals (seconds)
QUANT_INTERVAL = int(os.getenv("QUANT_INTERVAL", "300"))
SENTIMENT_INTERVAL = int(os.getenv("SENTIMENT_INTERVAL", "900"))
BUZZ_INTERVAL = int(os.getenv("BUZZ_INTERVAL", "3600"))
CALENDAR_INTERVAL = int(os.getenv("CALENDAR_INTERVAL", "3600"))
HISTORY_INTERVAL = int(os.getenv("HISTORY_INTERVAL", "1800"))  # 30 min
MASTER_INTERVAL = int(os.getenv("MASTER_INTERVAL", "300"))

# History agent — pattern detection on the Kalshi market's own price candlesticks. Kalshi
# markets live days-to-weeks (not months), so we read HOURLY candles (period_interval=60);
# daily bars would give only a handful of points before a market resolves.
HISTORY_PERIOD_INTERVAL = int(os.getenv("HISTORY_PERIOD_INTERVAL", "60"))  # 1=min, 60=hour, 1440=day
HISTORY_LOOKBACK_DAYS = int(os.getenv("HISTORY_LOOKBACK_DAYS", "14"))
HISTORY_MIN_POINTS = int(os.getenv("HISTORY_MIN_POINTS", "8"))     # need enough candles to read a trend
HISTORY_MIN_MOVE = float(os.getenv("HISTORY_MIN_MOVE", "0.05"))    # min YES-price drift to call a trend (5¢)
HISTORY_MAX_CONFIDENCE = float(os.getenv("HISTORY_MAX_CONFIDENCE", "0.6"))  # supplementary — cap below quant
# Resolver checks for closed markets -> realized PnL. Markets resolve slowly (30 min).
RESOLVER_INTERVAL = int(os.getenv("RESOLVER_INTERVAL", "1800"))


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
        quant_symbol="GC=F", quant_source="yfinance", twelvedata_symbol="XAU/USD",
        market_keywords=["gold"],
        # Daily + weekly + monthly so there's coverage even when the shorter series are between
        # periods (they intermittently have 0 open markets; monthly fills the gap).
        kalshi_series=["KXGOLDD", "KXGOLDW", "KXGOLDMON"],
        google_trends_term="gold price",
        calendar_country="US",
    ),
    TrackedItem(
        key="silver", name="Silver", asset_class="commodity",
        quant_symbol="SI=F", quant_source="yfinance",
        market_keywords=["silver"],
        kalshi_series=["KXSILVERW", "KXSILVERMON"],   # weekly + monthly (coverage across gaps)
        google_trends_term="silver price",
        calendar_country="US",
    ),
    TrackedItem(
        key="copper", name="Copper", asset_class="commodity",
        quant_symbol="HG=F", quant_source="yfinance",
        market_keywords=["copper"],
        kalshi_series=["KXCOPPERD", "KXCOPPERMON"],   # daily + monthly (coverage across gaps)
        google_trends_term="copper price",
        calendar_country="US",
    ),
    TrackedItem(
        key="wti", name="WTI Crude Oil", asset_class="commodity",
        quant_symbol="CL=F", quant_source="yfinance",
        market_keywords=["oil", "crude", "wti"],
        kalshi_series=["KXWTIW", "KXWTIMONTHLY"],     # weekly + monthly (WTI listings are sparse)
        google_trends_term="oil price",
        calendar_country="US",
    ),
    TrackedItem(
        key="btc", name="Bitcoin", asset_class="crypto",
        quant_symbol="BTC-USD", quant_source="coinbase", twelvedata_symbol="BTC/USD",
        market_keywords=["bitcoin", "btc"],
        kalshi_series=["KXBTCD", "KXBTC"],        # daily + range Bitcoin price markets
        stocktwits_symbol="BTC.X",
        reddit_query="Bitcoin",
        google_trends_term="bitcoin",
    ),
    TrackedItem(
        key="eth", name="Ethereum", asset_class="crypto",
        quant_symbol="ETH-USD", quant_source="coinbase", twelvedata_symbol="ETH/USD",
        market_keywords=["ethereum", "eth"],
        kalshi_series=["KXETHD", "KXETH"],        # daily + range Ethereum price markets
        stocktwits_symbol="ETH.X",
        reddit_query="Ethereum",
        google_trends_term="ethereum",
    ),
]
# NOTE: equity items (Chipotle/Starbucks/Nike) were removed — Kalshi only lists KPI/earnings
# markets for them, not stock-price markets, so quant (stock momentum) doesn't map to the
# market's resolution. The watchlist is intentionally price-market only: metals, oil, crypto.

# Phase-1 test subset: a metal + oil + the two crypto.
TEST_WATCHLIST_KEYS = ["btc", "eth", "gold", "wti"]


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
