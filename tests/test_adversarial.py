import sys
import os

# Add paths so imports work relative to src.
# options_morning_daemon.py lives in the skill dir — that's the canonical copy
# actually run by the scheduled task and run-options-daemon.sh (the old
# swing-trade-signal-engine/src copy was archived to archive/duplicate-daemons/
# after it was found to have diverged, unvalidated, from what actually trades).
sys.path.append(os.path.join(os.path.expanduser("~"), ".claude", "skills", "options-morning-agent", "scripts"))
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
import unittest
from datetime import datetime
from unittest.mock import patch, MagicMock
from zoneinfo import ZoneInfo
import pandas as pd

from gate.rules_schema import TradeSignal, AccountState
from gate.engine import pre_trade_gate, _get_paths

# Patch paths to ensure it doesn't edit live files
os.environ["STATE_DIR"] = "/tmp/trading_test_state"
os.makedirs(os.environ["STATE_DIR"], exist_ok=True)

# Import daemon logic to verify safety checks
import options_morning_daemon

class TestAdversarial(unittest.TestCase):
    
    def setUp(self):
        self.tz = ZoneInfo("America/New_York")
        
        # Override paths in options_morning_daemon to avoid touching live configurations
        self.temp_state_dir = "/tmp/trading_test_state"
        os.makedirs(self.temp_state_dir, exist_ok=True)
        options_morning_daemon.STATE_DIR = self.temp_state_dir
        options_morning_daemon.CONTROL_PATH = os.path.join(self.temp_state_dir, "control.json")
        options_morning_daemon.NAV_PATH = os.path.join(self.temp_state_dir, "nav_baseline_paper.json")
        options_morning_daemon.LEDGER_PATH = os.path.join(self.temp_state_dir, "ledger_paper.jsonl")
        options_morning_daemon.BUYS_PATH = os.path.join(self.temp_state_dir, "buys_today_paper.json")
        
        self.rules_path, self.blocks_path, self.control_path = _get_paths()
        
        # Backup existing rules.json if any
        self.rules_backup = None
        if os.path.exists(self.rules_path):
            with open(self.rules_path, "r") as f:
                self.rules_backup = f.read()
                
        # Backup control.json
        self.control_backup = None
        if os.path.exists(options_morning_daemon.CONTROL_PATH):
            with open(options_morning_daemon.CONTROL_PATH, "r") as f:
                self.control_backup = f.read()

        # Seed clean control.json with losses_acknowledged=False to test breaker blocks
        with open(options_morning_daemon.CONTROL_PATH, "w") as f:
            json.dump({"halted": False, "halt_reason": "", "live": False, "losses_acknowledged": False}, f)

        # Standard clean state
        self.account = AccountState(
            equity_usd=1000.00,
            open_positions=[],
            total_open_risk_usd=0.00,
            total_open_notional_usd=0.00,
            day_trades_rolling5=0,
            realized_pnl_today_usd=0.00,
            realized_pnl_week_usd=0.00
        )

    def tearDown(self):
        if self.rules_backup is not None:
            with open(self.rules_path, "w") as f:
                f.write(self.rules_backup)
        elif os.path.exists(self.rules_path):
            os.remove(self.rules_path)
            
        if self.control_backup is not None:
            with open(options_morning_daemon.CONTROL_PATH, "w") as f:
                f.write(self.control_backup)
        elif os.path.exists(options_morning_daemon.CONTROL_PATH):
            os.remove(options_morning_daemon.CONTROL_PATH)

    @patch("options_morning_daemon.PAPER_MODE", True)
    def test_adversarial_consecutive_loss_breaker(self):
        """
        Adversarial Test: Simulates sequential options losses inside the ledger
        to verify that the consecutive loss breaker trips and halts entries.
        """
        temp_ledger = os.path.join(options_morning_daemon.STATE_DIR, "ledger_paper.jsonl")
        if os.path.exists(temp_ledger):
            os.remove(temp_ledger)
            
        # Write clean ledger with a win and a loss
        with open(temp_ledger, "w") as f:
            f.write(json.dumps({"daemon": "options_morning", "realized_pl": 50.0}) + "\n")
            f.write(json.dumps({"daemon": "options_morning", "realized_pl": -20.0}) + "\n")
            
        # Tripped check should be false
        self.assertFalse(options_morning_daemon.check_consecutive_losses())
        
        # Write another loss -> 2 out of the last 3 are now losses
        with open(temp_ledger, "a") as f:
            f.write(json.dumps({"daemon": "options_morning", "realized_pl": -15.0}) + "\n")
            
        # Tripped check should be True
        self.assertTrue(options_morning_daemon.check_consecutive_losses())
        
        # Verify preflight safety halts the agent and halts new entry signals
        verdict = options_morning_daemon.check_preflight_safety(nav=1000.0, max_trades=2, disable_drawdown_limit=False)
        self.assertFalse(verdict["new_buys_allowed"])
        self.assertIn("consecutive loss", verdict["kill_switch_reason"].lower())

    def test_adversarial_out_of_bounds_inputs(self):
        """
        Adversarial Test: Fuzzes the pre-trade rule engine with extreme, out-of-bounds parameters
        to confirm the gate rejects anomalies.
        """
        # Create a signal with extreme malicious/out-of-bounds parameters
        wild_signal = TradeSignal(
            signal_id="wild-uuid-fuzz",
            daemon="options_morning",
            symbol="NVDA",
            instrument="option",
            side="buy_call",
            ts=datetime.now(self.tz),
            bid=-10.0,            # Negative price
            ask=0.0,              # Zero price
            mid=-5.0,
            spread_pct=5.50,      # Massive 550% spread
            qty=0,                # Zero quantity
            notional_usd=-500.0,
            max_loss_usd=-50.0,
            rsi=999.0,            # Impossible RSI
            vwap_distance_pct=0.95, # Extended by 95%
            gap_pct=0.80,
            minutes_since_open=120.0, # Outside regular market hours
            opening_range_break=True
        )
        # Should be blocked
        res = pre_trade_gate(wild_signal, self.account)
        self.assertFalse(res.allowed)

    def test_adversarial_corrupt_rules_fallback(self):
        """
        Adversarial Test: Writes corrupted config to rules.json to verify
        that the system falls back to the in-memory cache safely and flags degraded rules.
        """
        from gate.engine import load_rules
        
        with open(self.rules_path, "w") as f:
            f.write("{invalid_json_fuzz...")
            
        loaded = load_rules(self.rules_path, self.control_path)
        # Ensure it didn't crash and falls back
        with open(self.control_path, "r") as f:
            control = json.load(f)
        self.assertTrue(control.get("rules_degraded"))

if __name__ == '__main__':
    unittest.main()
