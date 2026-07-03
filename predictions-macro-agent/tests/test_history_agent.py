"""History agent — candlestick parsing + pure pattern detection (offline, no network)."""
from __future__ import annotations

import pytest

import config
from agents import history_agent as ha


def _candle(ts: int, yes_bid: float, yes_ask: float) -> dict:
    # Kalshi shape: OHLC sub-objects carry fixed-point `close_dollars` strings.
    return {"end_period_ts": ts,
            "yes_bid": {"close_dollars": f"{yes_bid:.4f}"},
            "yes_ask": {"close_dollars": f"{yes_ask:.4f}"}}


def test_yes_mid_closes_orders_and_averages():
    # Given out of order; mid = (bid+ask)/2, sorted oldest->newest.
    candles = [_candle(3, 0.60, 0.62), _candle(1, 0.40, 0.42), _candle(2, 0.50, 0.52)]
    assert ha.yes_mid_closes(candles) == pytest.approx([0.41, 0.51, 0.61])


def test_ohlc_close_normalizes_cents_and_rejects_bad():
    assert ha._ohlc_close({"close_dollars": "0.4200"}) == 0.42   # Kalshi fixed-point string
    assert ha._ohlc_close({"close": 56}) == 0.56                 # legacy cents -> dollars
    assert ha._ohlc_close({"close": "0.42"}) == 0.42
    assert ha._ohlc_close({"close_dollars": "0"}) is None
    assert ha._ohlc_close(None) is None


def test_momentum_pattern_up():
    closes = [0.40, 0.43, 0.46, 0.49, 0.52, 0.55, 0.58, 0.61]   # steady climb
    yes_dir, conf, pattern, meta = ha.detect_pattern(closes)
    assert pattern == "momentum"
    assert yes_dir == "bullish"
    assert 0 < conf <= config.HISTORY_MAX_CONFIDENCE


def test_reversion_pattern_fades_recent_spike():
    # Flat base, then a sharp late spike up -> expect a fade (bearish on YES).
    closes = [0.50, 0.50, 0.49, 0.51, 0.50, 0.50, 0.62, 0.74]
    yes_dir, conf, pattern, meta = ha.detect_pattern(closes)
    assert pattern == "reversion"
    assert yes_dir == "bearish"
    assert conf <= config.HISTORY_MAX_CONFIDENCE


def test_flat_series_is_neutral():
    closes = [0.50, 0.50, 0.50, 0.501, 0.499, 0.50, 0.50, 0.50]
    yes_dir, conf, pattern, _ = ha.detect_pattern(closes)
    assert yes_dir == "neutral" and conf == 0.0


def test_too_few_points_neutral():
    yes_dir, conf, pattern, _ = ha.detect_pattern([0.4, 0.6])
    assert yes_dir == "neutral" and pattern == "insufficient"


def test_to_item_direction_flips_on_inverted_market():
    # YES==item-down market: a bullish-YES read means the item is bearish.
    assert ha.to_item_direction("bullish", yes_is_bullish=False) == "bearish"
    assert ha.to_item_direction("bearish", yes_is_bullish=False) == "bullish"
    # Normal / unknown market keeps the YES direction.
    assert ha.to_item_direction("bullish", yes_is_bullish=True) == "bullish"
    assert ha.to_item_direction("bullish", yes_is_bullish=None) == "bullish"
    assert ha.to_item_direction("neutral", yes_is_bullish=False) == "neutral"
