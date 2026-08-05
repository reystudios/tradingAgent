import unittest
from datetime import datetime
from zoneinfo import ZoneInfo
from gate.rules_schema import TradeSignal
from gate.conditions import evaluate_condition

class TestConditions(unittest.TestCase):
    
    def setUp(self):
        # Create a standard mock signal
        self.signal = TradeSignal(
            signal_id="test-uuid-1",
            daemon="options_morning",
            symbol="SOFI",
            instrument="option",
            side="buy_call",
            ts=datetime(2026, 7, 6, 9, 30, tzinfo=ZoneInfo("America/New_York")),
            bid=0.50,
            ask=0.52,
            mid=0.51,
            spread_pct=0.039,
            qty=4,
            notional_usd=200.00,
            max_loss_usd=40.00,
            rsi=68.0,
            vwap_distance_pct=0.012,
            gap_pct=0.008,
            iv=0.65,
            minutes_since_open=0.0,
            opening_range_break=False
        )

    def test_leaf_comparisons(self):
        # Greater Than
        cond_gt_true = {"field": "rsi", "op": ">", "value": 65}
        cond_gt_false = {"field": "rsi", "op": ">", "value": 70}
        self.assertTrue(evaluate_condition(cond_gt_true, self.signal, "rule-gt"))
        self.assertFalse(evaluate_condition(cond_gt_false, self.signal, "rule-gt"))

        # Less Than or Equal
        cond_lte_true = {"field": "spread_pct", "op": "<=", "value": 0.04}
        cond_lte_false = {"field": "spread_pct", "op": "<=", "value": 0.03}
        self.assertTrue(evaluate_condition(cond_lte_true, self.signal, "rule-lte"))
        self.assertFalse(evaluate_condition(cond_lte_false, self.signal, "rule-lte"))
        
        # Equal
        cond_eq_true = {"field": "symbol", "op": "==", "value": "SOFI"}
        cond_eq_false = {"field": "symbol", "op": "==", "value": "AAPL"}
        self.assertTrue(evaluate_condition(cond_eq_true, self.signal, "rule-eq"))
        self.assertFalse(evaluate_condition(cond_eq_false, self.signal, "rule-eq"))

        # Inclusion in a list
        cond_in_true = {"field": "symbol", "op": "in", "value": ["SOFI", "TQQQ"]}
        cond_in_false = {"field": "symbol", "op": "in", "value": ["AAPL", "NVDA"]}
        self.assertTrue(evaluate_condition(cond_in_true, self.signal, "rule-in"))
        self.assertFalse(evaluate_condition(cond_in_false, self.signal, "rule-in"))

    def test_missing_fields_fail_open(self):
        # A field that doesn't exist on TradeSignal should evaluate to False (fail-open for dynamic rules)
        cond_missing = {"field": "nonexistent_field", "op": ">", "value": 10}
        self.assertFalse(evaluate_condition(cond_missing, self.signal, "rule-missing"))
        
        # A field that is None (e.g. gap_pct set to None)
        signal_none = self.signal.model_copy(update={"gap_pct": None})
        cond_none = {"field": "gap_pct", "op": ">", "value": 0.005}
        self.assertFalse(evaluate_condition(cond_none, signal_none, "rule-none"))

    def test_composite_nesting(self):
        # ALL true
        cond_all_true = {
            "all": [
                {"field": "rsi", "op": ">", "value": 60},
                {"field": "spread_pct", "op": "<", "value": 0.05}
            ]
        }
        self.assertTrue(evaluate_condition(cond_all_true, self.signal, "rule-all-t"))
        
        # ALL false (one fails)
        cond_all_false = {
            "all": [
                {"field": "rsi", "op": ">", "value": 70}, # fails
                {"field": "spread_pct", "op": "<", "value": 0.05}
            ]
        }
        self.assertFalse(evaluate_condition(cond_all_false, self.signal, "rule-all-f"))

        # ANY true (one passes)
        cond_any_true = {
            "any": [
                {"field": "rsi", "op": ">", "value": 70}, # fails
                {"field": "spread_pct", "op": "<", "value": 0.05} # passes
            ]
        }
        self.assertTrue(evaluate_condition(cond_any_true, self.signal, "rule-any-t"))

        # NOT operator
        cond_not_true = {
            "not": {"field": "symbol", "op": "==", "value": "AAPL"}
        }
        self.assertTrue(evaluate_condition(cond_not_true, self.signal, "rule-not-t"))

    def test_outside_window(self):
        # Outside window checks if timestamp falls outside start and end HH:MM
        # Signal is at 9:30 AM
        cond_window_outside = {"field": "ts", "op": "outside_window", "value": ["09:35", "10:30"]}
        self.assertTrue(evaluate_condition(cond_window_outside, self.signal, "rule-window-out"))
        
        # Signal at 9:45 AM (inside window, so outside_window should be False)
        sig_inside = self.signal.model_copy(update={
            "ts": datetime(2026, 7, 6, 9, 45, tzinfo=ZoneInfo("America/New_York"))
        })
        self.assertFalse(evaluate_condition(cond_window_outside, sig_inside, "rule-window-in"))

        # Signal at 11:00 AM (outside window, so outside_window should be True)
        sig_after = self.signal.model_copy(update={
            "ts": datetime(2026, 7, 6, 11, 0, tzinfo=ZoneInfo("America/New_York"))
        })
        self.assertTrue(evaluate_condition(cond_window_outside, sig_after, "rule-window-after"))

if __name__ == '__main__':
    unittest.main()
