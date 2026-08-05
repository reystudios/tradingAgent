import os
import json
import unittest
from unittest.mock import AsyncMock, MagicMock
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from gate.rules_schema import TradeSignal
from gate.counterfactual import (
    register_counterfactual,
    update_counterfactuals,
    reconcile_pending_on_startup,
    _get_cf_paths
)

class TestCounterfactual(unittest.TestCase):
    
    def setUp(self):
        self.tz = ZoneInfo("America/New_York")
        self.pending_path, self.log_path = _get_cf_paths()
        
        # Ensure clean environment
        self._clear_files()
        
        self.signal = TradeSignal(
            signal_id="test-cf-signal-uuid",
            daemon="options_morning",
            symbol="SOFI",
            instrument="option",
            side="buy_call",
            ts=datetime.now(self.tz),
            bid=0.50,
            ask=0.52,
            mid=0.51,
            spread_pct=0.039,
            qty=2,
            notional_usd=100.00,
            max_loss_usd=20.00,
            rsi=68.0,
            vwap_distance_pct=0.012,
            gap_pct=0.008,
            iv=0.65,
            minutes_since_open=15.0,
            opening_range_break=False,
            option_id="opt-uuid-123"
        )
        
        # Setup mock client
        self.client = MagicMock()
        self.client.session = MagicMock()
        self.client.session.call_tool = AsyncMock()

    def tearDown(self):
        self._clear_files()

    def _clear_files(self):
        if os.path.exists(self.pending_path):
            os.remove(self.pending_path)
        if os.path.exists(self.log_path):
            os.remove(self.log_path)

    def test_register_and_limit_capacity(self):
        # 1. Register a valid counterfactual
        register_counterfactual(self.signal, "test_rule")
        self.assertTrue(os.path.exists(self.pending_path))
        
        with open(self.pending_path, "r") as f:
            pending = json.load(f)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["symbol"], "SOFI")
        self.assertEqual(pending[0]["option_id"], "opt-uuid-123")
        self.assertEqual(pending[0]["sim_tp"], 0.676)  # 0.52 * 1.3
        self.assertEqual(pending[0]["sim_sl"], 0.416)  # 0.52 * 0.8
        
        # 2. Test max capacity of 20
        for i in range(25):
            sig = self.signal.model_copy(update={"signal_id": f"uuid-{i}"})
            register_counterfactual(sig, "test_rule")
            
        with open(self.pending_path, "r") as f:
            pending = json.load(f)
        # Cap should prevent appending past 20 items (1 original + 19 additions)
        self.assertEqual(len(pending), 20)

    def test_reconcile_startup_ends_previous_day_trades(self):
        # Add a counterfactual dated yesterday
        yesterday = datetime.now(self.tz) - timedelta(days=1)
        old_cf = {
            "signal_id": "old-uuid",
            "rule_id": "test_rule",
            "symbol": "AAPL",
            "instrument": "equity",
            "side": "buy_shares",
            "daemon": "morning_scalp",
            "qty": 10,
            "multiplier": 1.0,
            "ts_entry": yesterday.isoformat(),
            "sim_entry": 200.0,
            "sim_tp": 201.6,
            "sim_sl": 199.0,
            "resolved": False
        }
        with open(self.pending_path, "w") as f:
            json.dump([old_cf], f)
            
        # Reconcile on startup (should move yesterday's trade to counterfactuals.jsonl as EOD)
        # Mock get_equity_quotes response
        mock_response = MagicMock()
        mock_response.content = [MagicMock(text=json.dumps({"data": [{"bid_price": "199.50", "last_trade_price": "199.80"}]}))]
        self.client.session.call_tool.return_value = mock_response

        # Run reconcile
        import asyncio
        asyncio.run(reconcile_pending_on_startup(self.client))
        
        # Verify pending is empty
        with open(self.pending_path, "r") as f:
            pending = json.load(f)
        self.assertEqual(len(pending), 0)
        
        # Verify logged in counterfactuals.jsonl
        self.assertTrue(os.path.exists(self.log_path))
        with open(self.log_path, "r") as f:
            lines = f.readlines()
        self.assertEqual(len(lines), 1)
        log = json.loads(lines[0])
        self.assertEqual(log["sim_exit_reason"], "eod")
        self.assertEqual(log["sim_exit"], 199.50) # bid price returned from mock
        self.assertEqual(log["sim_pnl_usd"], -5.0) # (199.50 - 200.0) * 10 shares

    def test_update_resolves_on_tp_and_sl_triggers(self):
        # Register two mock simulations
        # CF 1: option, entry 0.50, TP 0.65, SL 0.40. option_id: opt-1
        # CF 2: equity, entry 100.0, TP 100.80, SL 99.50.
        cf1 = {
            "signal_id": "uuid-option",
            "rule_id": "test_rule",
            "symbol": "SOFI",
            "instrument": "option",
            "side": "buy_call",
            "daemon": "options_morning",
            "qty": 2,
            "multiplier": 100.0,
            "ts_entry": datetime.now(self.tz).isoformat(),
            "sim_entry": 0.50,
            "sim_tp": 0.65,
            "sim_sl": 0.40,
            "resolved": False,
            "option_id": "opt-1"
        }
        cf2 = {
            "signal_id": "uuid-equity",
            "rule_id": "test_rule",
            "symbol": "TQQQ",
            "instrument": "equity",
            "side": "buy_shares",
            "daemon": "morning_scalp",
            "qty": 1,
            "multiplier": 1.0,
            "ts_entry": datetime.now(self.tz).isoformat(),
            "sim_entry": 100.00,
            "sim_tp": 100.80,
            "sim_sl": 99.50,
            "resolved": False
        }
        with open(self.pending_path, "w") as f:
            json.dump([cf1, cf2], f)
            
        # Mock API calls:
        # call 1 (option_quotes for opt-1): returns mark 0.66 (TP hit)
        # call 2 (equity_quotes for TQQQ): returns mark 99.0 (SL hit), bid 99.2
        mock_response_opt = MagicMock()
        mock_response_opt.content = [MagicMock(text=json.dumps({"data": [{"bid_price": "0.64", "mark_price": "0.66"}]}))]
        
        mock_response_eq = MagicMock()
        mock_response_eq.content = [MagicMock(text=json.dumps({"data": [{"bid_price": "99.20", "last_trade_price": "99.00"}]}))]
        
        self.client.session.call_tool.side_effect = [mock_response_opt, mock_response_eq]
        
        # Run updates
        import asyncio
        asyncio.run(update_counterfactuals(self.client))
        
        # Both should resolve and pending should be empty
        with open(self.pending_path, "r") as f:
            pending = json.load(f)
        self.assertEqual(len(pending), 0)
        
        # Verify resolved logs
        with open(self.log_path, "r") as f:
            lines = f.readlines()
        self.assertEqual(len(lines), 2)
        
        log_opt = json.loads(lines[0])
        log_eq = json.loads(lines[1])
        
        # CF 1 (option): exit reason is TP, exits at TP price
        self.assertEqual(log_opt["sim_exit_reason"], "tp")
        self.assertEqual(log_opt["sim_exit"], 0.65)
        self.assertEqual(log_opt["sim_pnl_usd"], 30.00) # (0.65 - 0.50) * 2 contracts * 100
        
        # CF 2 (equity): exit reason is stop, exits at current bid (99.20)
        self.assertEqual(log_eq["sim_exit_reason"], "stop")
        self.assertEqual(log_eq["sim_exit"], 99.20)
        self.assertEqual(log_eq["sim_pnl_usd"], -0.80) # (99.20 - 100.00) * 1 share

if __name__ == '__main__':
    unittest.main()
