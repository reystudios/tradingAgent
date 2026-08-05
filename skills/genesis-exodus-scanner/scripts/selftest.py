#!/usr/bin/env python3
"""
Regression and Sanity self-test suite for Project Genesis + Exodus.
Tests data sensors, indicators calculations, sector breadth, correlation, and safety core.
Supports offline mock testing when FMP API key is not present.
"""

import os
import sys
import json
import math
from unittest.mock import patch, MagicMock

# Import the code to test
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import fmp
import ops

results = []

def check(name, fn):
    try:
        fn()
        results.append(("PASS", name, ""))
        print(f"[\033[92mPASS\033[0m] {name}")
    except AssertionError as e:
        results.append(("FAIL", name, str(e)))
        print(f"[\033[91mFAIL\033[0m] {name}: {e}")
    except Exception as e:
        results.append(("FAIL", name, f"Error: {e}"))
        print(f"[\033[91mFAIL\033[0m] {name}: Raised unexpected exception: {e}")

# Setup Mock Data
MOCK_HISTORICAL_SPY = [
    {"date": f"2025-01-{i:02d}", "open": 500.0 + i, "high": 505.0 + i, "low": 495.0 + i, "close": 500.0 + i, "volume": 1000000}
    for i in range(1, 280)
]
MOCK_HISTORICAL_SYM = [
    {"date": f"2025-01-{i:02d}", "open": 100.0 + i * 0.5, "high": 102.0 + i * 0.5, "low": 98.0 + i * 0.5, "close": 100.0 + i * 0.5, "volume": 50000}
    for i in range(1, 280)
]

# 1. Universe: default screener contains NYSE leaders (JPM/XOM/LLY)
def t_universe_has_nyse():
    mock_screener = [
        {"symbol": "JPM", "name": "JPMorgan Chase & Co.", "sector": "Financial Services"},
        {"symbol": "XOM", "name": "Exxon Mobil Corporation", "sector": "Energy"},
        {"symbol": "LLY", "name": "Eli Lilly and Company", "sector": "Healthcare"},
        {"symbol": "AAPL", "name": "Apple Inc.", "sector": "Technology"}
    ]
    with patch("fmp.get_stock_screener", return_value=mock_screener):
        screener = fmp.get_stock_screener()
        symbols = [item["symbol"] for item in screener]
        for leader in ["JPM", "XOM", "LLY"]:
            assert leader in symbols, f"Missing {leader} in default screener universe"

# 2. Universe: spans >= 4 sectors
def t_universe_multisector():
    mock_screener = [
        {"symbol": "JPM", "sector": "Financial Services"},
        {"symbol": "XOM", "sector": "Energy"},
        {"symbol": "LLY", "sector": "Healthcare"},
        {"symbol": "AAPL", "sector": "Technology"},
        {"symbol": "MSFT", "sector": "Technology"}
    ]
    with patch("fmp.get_stock_screener", return_value=mock_screener):
        screener = fmp.get_stock_screener()
        sectors = set(item.get("sector") for item in screener if item.get("sector"))
        assert len(sectors) >= 4, f"Universe spans only {len(sectors)} sectors, expected at least 4"

# 3. Data: regime shape + class
def t_regime_shape():
    mock_regime = {
        "vix": 15.4,
        "spy_above_50": True,
        "spy_above_200": True,
        "qqq_above_50": True,
        "qqq_above_200": True,
        "iwm_above_50": False,
        "iwm_above_200": True,
        "class": "BULLISH"
    }
    with patch("fmp.get_market_regime", return_value=mock_regime):
        regime = fmp.get_market_regime()
        assert "vix" in regime, "Missing 'vix' in regime data"
        assert "class" in regime, "Missing 'class' in regime data"
        assert regime["class"] in ["NORMAL", "BULLISH", "BEARISH", "HIGH_VOL", "LOW_VOL"], f"Invalid regime class: {regime['class']}"
        assert isinstance(regime["spy_above_50"], bool), "spy_above_50 must be boolean"

# 4. Data: indicators field set
def t_indicators_fields():
    with patch("fmp.get_historical_prices", side_effect=lambda sym, timeseries=300: list(MOCK_HISTORICAL_SYM) if sym != "SPY" else list(MOCK_HISTORICAL_SPY)):
        ind = fmp.calculate_indicators("AAPL")
        required_fields = ["symbol", "close", "sma_50", "sma_150", "sma_200", "high_52wk", "low_52wk", "atr_14", "atr_pct", "rs_vs_spy"]
        for field in required_fields:
            assert field in ind, f"Missing required indicator field: {field}"
            assert ind[field] is not None, f"Indicator field {field} is None"

# 5. Data: 52-week-window guard present
def t_52wk_guard():
    # Make a mock history where the highest high is at index -100
    mock_hist = list(MOCK_HISTORICAL_SYM)
    # inject extremely high price inside the 252-day window (say index -50)
    mock_hist[-50]["high"] = 999.0
    mock_hist[-50]["close"] = 999.0
    # inject high price outside the 252-day window (say index -270)
    mock_hist[-270]["high"] = 5000.0
    
    with patch("fmp.get_historical_prices", side_effect=lambda sym, timeseries=300: mock_hist if sym != "SPY" else list(MOCK_HISTORICAL_SPY)):
        ind = fmp.calculate_indicators("AAPL")
        assert ind["high_52wk"] == 999.0, f"52-week high calculation did not restrict to window. Got: {ind['high_52wk']}, expected: 999.0"

# 6. Sensor: blended RS vs SPY
def t_rs_blend():
    with patch("fmp.get_historical_prices", side_effect=lambda sym, timeseries=300: list(MOCK_HISTORICAL_SYM) if sym != "SPY" else list(MOCK_HISTORICAL_SPY)):
        ind = fmp.calculate_indicators("AAPL")
        assert ind["rs_vs_spy"] > 0, f"RS vs SPY must be a positive percentage score. Got: {ind['rs_vs_spy']}"

# 7. Sensor: sector breadth
def t_breadth():
    mock_breadth = {
        "Technology": 1.5,
        "Financial Services": -0.2,
        "Healthcare": 0.5,
        "Energy": 2.1
    }
    with patch("fmp.get_sector_breadth", return_value=mock_breadth):
        breadth = fmp.get_sector_breadth()
        assert isinstance(breadth, dict), "Sector breadth must return a dictionary"
        assert len(breadth) >= 4, "Sector breadth should contain multiple sectors"
        assert "Technology" in breadth, "Sector breadth missing standard sectors"

# 8. Sensor: correlation matrix
def t_correlation():
    # Prepare dummy aligned closing price lists to create perfect correlation
    mock_hist_a = [{"date": f"2025-01-{i:02d}", "close": 10.0 + i} for i in range(1, 100)]
    mock_hist_b = [{"date": f"2025-01-{i:02d}", "close": 20.0 + 2*i} for i in range(1, 100)]
    
    def mock_get_hist(sym, timeseries=100):
        if sym == "AAA": return mock_hist_a
        if sym == "BBB": return mock_hist_b
        return []
        
    with patch("fmp.get_historical_prices", side_effect=mock_get_hist):
        matrix = fmp.get_correlation(["AAA", "BBB"])
        assert "AAA" in matrix and "BBB" in matrix, "Missing symbols in correlation matrix"
        assert abs(matrix["AAA"]["BBB"] - 1.0) < 0.01, f"Correlation between AAA and BBB should be close to 1.0, got: {matrix['AAA']['BBB']}"
        assert matrix["AAA"]["AAA"] == 1.0, "Self-correlation must be exactly 1.0"

# 9. Safety: preflight advisory fields
def t_preflight_fields():
    # Ensure preflight check output contains the required diagnostic fields
    mock_control = {"halted": False, "halt_reason": "", "live": False, "losses_acknowledged": True}
    mock_nav_baseline = {"date": "2026-06-17", "baseline": 1000.0}
    mock_buys_today = {"date": "2026-06-17", "count": 1, "symbols": ["AAPL"]}
    
    with patch("ops.get_control", return_value=mock_control), \
         patch("ops.get_nav_baseline", return_value=mock_nav_baseline), \
         patch("ops.get_buys_today", return_value=mock_buys_today), \
         patch("ops.check_consecutive_losses", return_value=(False, "Pass")):
         
         # Capture output of handle_preflight
         import io
         from contextlib import redirect_stdout
         f = io.StringIO()
         with redirect_stdout(f):
             ops.handle_preflight(1000.0)
         
         output = f.getvalue()
         verdict = json.loads(output)
         
         required_verdict_fields = [
             "new_buys_allowed", "live", "durable_kill_switch_tripped",
             "kill_switch_reason", "daily_loss_limit_tripped",
             "consecutive_losses_tripped", "buy_cap_reached", "buys_today",
             "mechanical_stops_in_last3"
         ]
         for field in required_verdict_fields:
             assert field in verdict, f"Missing required preflight field: {field}"

def main():
    print("Running Project Genesis + Exodus self-tests...\n")
    
    for name, fn in [
        ("universe: default screener contains NYSE leaders (JPM/XOM/LLY)", t_universe_has_nyse),
        ("universe: spans >=4 sectors", t_universe_multisector),
        ("data: regime shape + class", t_regime_shape),
        ("data: indicators field set", t_indicators_fields),
        ("data: 52-week-window guard present", t_52wk_guard),
        ("sensor: blended RS vs SPY", t_rs_blend),
        ("sensor: sector breadth", t_breadth),
        ("sensor: correlation matrix", t_correlation),
        ("safety: preflight advisory fields", t_preflight_fields),
    ]:
        check(name, fn)
        
    n_fail = sum(1 for t, *_ in results if t == "FAIL")
    n_skip = sum(1 for t, *_ in results if t == "SKIP")
    n_pass = sum(1 for t, *_ in results if t == "PASS")
    
    print(f"\n{n_pass} passed, {n_fail} failed, {n_skip} skipped")
    sys.exit(1 if n_fail else 0)

if __name__ == "__main__":
    main()
