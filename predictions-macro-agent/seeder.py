"""
Historical calibration seeder.

Learns from RESOLVED Kalshi price markets (fetched per watchlist series) so the agent's
per-combination track record starts with real priors instead of zero. That track record is
what edge.evaluate_combination now consults to veto proven-poor combinations and favor
proven-good ones (see edge._calibration_adjust).

Only quant + history are historically reconstructable — quant from the underlying's real
price series (as-of each market's close) and history from the market's own candlesticks
(minus the resolution tail so we predict rather than peek). buzz/calendar/sentiment combos
have no reconstructable history and accrue their record live. Seeded rows carry a NULL
trade_id; they aggregate into the same per-combination calibration the resolver later adds
real resolved trades to.
"""
from __future__ import annotations

import logging
import time
from collections import defaultdict
from datetime import datetime, timezone

import config
import edge
import logger
from shared import http, kalshi
from shared.markets import Market
from shared.models import Signal
from agents import history_agent as ha
from agents.quant_agent import compute_momentum

log = logging.getLogger(__name__)


def _parse_dt(s: str) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def _price_history(item) -> list[tuple[datetime, float]]:
    """Daily (datetime, close) for the item's underlying, fetched once (yfinance handles both
    the commodity futures GC=F/CL=F and the crypto pairs BTC-USD/ETH-USD)."""
    try:
        import yfinance as yf
        sess = http.yfinance_session()
        t = yf.Ticker(item.quant_symbol, session=sess) if sess else yf.Ticker(item.quant_symbol)
        h = t.history(period="6mo", interval="1d")
        out: list[tuple[datetime, float]] = []
        for idx, c in zip(h.index, h["Close"].tolist()):
            try:
                if c != c:  # NaN
                    continue
                dt = idx.to_pydatetime()
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                out.append((dt, float(c)))
            except Exception:  # noqa: BLE001
                continue
        return out
    except Exception as e:  # noqa: BLE001
        log.warning("[seed] price history failed for %s: %s", item.key, e)
        return []


def _quant_asof(item, hist: list[tuple[datetime, float]], when: datetime | None) -> Signal | None:
    closes = [c for (d, c) in hist if when is None or d <= when]
    if len(closes) < 3:
        return None
    direction, conf, pct = compute_momentum(closes, config.QUANT_MOMENTUM_LOOKBACK)
    if direction == "neutral":
        return None
    return Signal(item.key, "quant", direction, conf, f"hist {pct:+.2f}%")


def _history_asof(item, ticker: str) -> Signal | None:
    candles = kalshi.fetch_candlesticks(ticker, lookback_days=config.HISTORY_LOOKBACK_DAYS,
                                        period_interval=config.HISTORY_PERIOD_INTERVAL)
    closes = ha.yes_mid_closes(candles)
    cut = max(config.HISTORY_MIN_POINTS, int(len(closes) * 0.75))  # drop the resolution tail
    closes = closes[:cut]
    if len(closes) < config.HISTORY_MIN_POINTS:
        return None
    ydir, conf, _pattern, _meta = ha.detect_pattern(closes)
    idir = ha.to_item_direction(ydir, True)  # price-above markets: YES==bullish (seed approx)
    if idir == "neutral" or conf <= 0:
        return None
    return Signal(item.key, "history", idir, conf, "hist")


def _resolved_markets(item, limit_per_series: int) -> list[dict]:
    out: list[dict] = []
    for st in item.kalshi_series:
        try:
            raw = kalshi.fetch_markets(limit=limit_per_series, status="settled", series_ticker=st)
        except Exception as e:  # noqa: BLE001
            log.warning("[seed] settled fetch %s: %s", st, e)
            continue
        for m in raw:
            res = str(m.get("result", "")).lower()
            if res not in ("yes", "no"):
                continue
            out.append({
                "ticker": m.get("ticker", ""),
                "title": m.get("title", ""),
                "resolved_yes": 1.0 if res == "yes" else 0.0,
                "close": m.get("close_time") or m.get("settlement_ts") or "",
            })
    return out


def run_seed(limit_per_series: int = 80, persist: bool = True) -> dict:
    """Replay resolved markets, reconstructing quant + history and scoring which combinations
    would have been right. With persist=True (the `seed` command) it writes calibration priors;
    with persist=False (the `backtest` command) it only reports. Returns
    {seeded, by_combo:{combo:{total,wins}}}."""
    items = config.get_watchlist()
    tally: dict[str, dict] = defaultdict(lambda: {"total": 0, "wins": 0})
    seeded = 0
    for item in items:
        hist = _price_history(item)
        markets = _resolved_markets(item, limit_per_series)
        log.info("[seed] %s: %d resolved markets, %d price points", item.key, len(markets), len(hist))
        for rm in markets:
            q = _quant_asof(item, hist, _parse_dt(rm["close"]))
            if q is None:
                continue
            signals = {"quant": q}
            h = _history_asof(item, rm["ticker"])
            if h is not None:
                signals["history"] = h
            actual = "bullish" if rm["resolved_yes"] > 0.5 else "bearish"
            market = Market(condition_id=rm["ticker"], question=rm["title"], yes_price=0.5,
                            no_price=0.5, volume=1, end_date=rm["close"], active=False, tokens=[])
            for combo in edge.enumerate_combinations(set(signals)):
                ev = edge.evaluate_combination(item.key, combo, signals, market)  # no gating while seeding
                if not ev.fired or not ev.candidate:
                    continue
                correct = ev.candidate.direction == actual
                label = edge.combo_label(combo)
                if persist:
                    logger.log_calibration(None, label, ev.candidate.direction, ev.blended_confidence,
                                           0.5, rm["resolved_yes"], actual, correct, rm["close"])
                tally[label]["total"] += 1
                tally[label]["wins"] += 1 if correct else 0
                seeded += 1
            time.sleep(0.25)   # be polite to the read rate-limit (candlestick fetches per market)
    return {"seeded": seeded, "by_combo": dict(tally)}
