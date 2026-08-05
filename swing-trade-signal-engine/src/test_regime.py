"""
Unit tests for the Regime Classifier
"""

from __future__ import annotations

import unittest
from unittest.mock import patch, MagicMock
import pandas as pd
import sys
import os

# Add path so imports work relative to src
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from regime_classifier import (
    TradingRegime,
    calculate_daily_atr_pct,
    get_trading_config,
    classify_regime
)
from etf_scalper import calculate_bollinger_bands


class TestRegimeClassifier(unittest.TestCase):

    def test_calculate_bollinger_bands(self):
        # Create a mock dataframe
        data = {
            'High': [100.0] * 30,
            'Low': [100.0] * 30,
            'Close': [100.0] * 30
        }
        df = pd.DataFrame(data)
        upper, middle, lower = calculate_bollinger_bands(df, period=20, num_std_dev=2.0)
        self.assertEqual(middle, 100.0)
        self.assertEqual(upper, 100.0)
        self.assertEqual(lower, 100.0)
        
        # Test std dev calculation
        data_var = {
            'High': [105.0] * 30,
            'Low': [95.0] * 30,
            'Close': [100.0, 102.0] * 15
        }
        df_var = pd.DataFrame(data_var)
        upper_v, middle_v, lower_v = calculate_bollinger_bands(df_var, period=20, num_std_dev=2.0)
        self.assertEqual(middle_v, 101.0)
        self.assertGreater(upper_v, 101.0)
        self.assertLess(lower_v, 101.0)
    
    def test_calculate_daily_atr_pct(self):
        # Create a mock dataframe
        data = {
            'High': [100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 106.0, 107.0, 108.0, 109.0, 110.0, 111.0, 112.0, 113.0, 114.0],
            'Low': [99.0, 100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 106.0, 107.0, 108.0, 109.0, 110.0, 111.0, 112.0, 113.0],
            'Close': [99.5, 100.5, 101.5, 102.5, 103.5, 104.5, 105.5, 106.5, 107.5, 108.5, 109.5, 110.5, 111.5, 112.5, 113.5]
        }
        df = pd.DataFrame(data)
        atr_pct = calculate_daily_atr_pct(df, period=14)
        self.assertIsInstance(atr_pct, float)
        self.assertGreater(atr_pct, 0.0)

    def test_get_trading_config(self):
        # Test default/normal
        config_normal = get_trading_config({"regime": TradingRegime.NORMAL})
        self.assertEqual(config_normal["strategy"], "scalper")
        self.assertEqual(config_normal["tickers"], ["TQQQ", "SOXL"])
        
        # Test bearish trend
        config_bear = get_trading_config({"regime": TradingRegime.BEARISH_TREND})
        self.assertEqual(config_bear["strategy"], "scalper")
        self.assertEqual(config_bear["tickers"], ["SQQQ", "SOXS"])
        
        # Test high vol chop
        config_high_vol = get_trading_config({"regime": TradingRegime.HIGH_VOL_CHOP})
        self.assertEqual(config_high_vol["strategy"], "scalper")
        self.assertEqual(config_high_vol["allocation_fraction"], 0.25)
        
        # Test low vol chop
        config_low_vol = get_trading_config({"regime": TradingRegime.LOW_VOL_CHOP})
        self.assertEqual(config_low_vol["strategy"], "bb_scalper")
        self.assertEqual(config_low_vol["tickers"], ["TQQQ", "SOXL"])

    @patch('yfinance.Ticker')
    def test_classify_regime_high_vol(self, mock_ticker):
        # Configure VIX to be high
        mock_vix = MagicMock()
        mock_vix.history.return_value = pd.DataFrame({'Close': [25.0]})
        
        # Configure SPY
        spy_data = {
            'Open': [100.0] * 30,
            'High': [101.0] * 30,
            'Low': [99.0] * 30,
            'Close': [100.0] * 30
        }
        mock_spy = MagicMock()
        mock_spy.history.return_value = pd.DataFrame(spy_data)
        
        # Configure QQQ
        mock_qqq = MagicMock()
        mock_qqq.history.return_value = pd.DataFrame({'Open': [100.0, 100.0], 'Close': [100.0, 100.0]})
        
        def side_effect(symbol):
            if symbol == "^VIX":
                return mock_vix
            elif symbol == "SPY":
                return mock_spy
            elif symbol == "QQQ":
                return mock_qqq
            return MagicMock()
            
        mock_ticker.side_effect = side_effect
        
        result = classify_regime()
        self.assertEqual(result["regime"], TradingRegime.HIGH_VOL_CHOP)
        self.assertEqual(result["vix"], 25.0)

    @patch('yfinance.Ticker')
    def test_classify_regime_low_vol(self, mock_ticker):
        # Configure VIX to be low
        mock_vix = MagicMock()
        mock_vix.history.return_value = pd.DataFrame({'Close': [12.0]})
        
        # Configure SPY with flat gap
        spy_data = {
            'Open': [100.0] * 30,
            'High': [101.0] * 30,
            'Low': [99.0] * 30,
            'Close': [100.0] * 30  # Open 100, prev Close 100 -> gap 0.0%
        }
        mock_spy = MagicMock()
        mock_spy.history.return_value = pd.DataFrame(spy_data)
        
        # Configure QQQ
        mock_qqq = MagicMock()
        mock_qqq.history.return_value = pd.DataFrame({'Open': [100.0, 100.0], 'Close': [100.0, 100.0]})
        
        def side_effect(symbol):
            if symbol == "^VIX":
                return mock_vix
            elif symbol == "SPY":
                return mock_spy
            elif symbol == "QQQ":
                return mock_qqq
            return MagicMock()
            
        mock_ticker.side_effect = side_effect
        
        result = classify_regime()
        self.assertEqual(result["regime"], TradingRegime.LOW_VOL_CHOP)


if __name__ == '__main__':
    unittest.main()
