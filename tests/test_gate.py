import os
import json
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo
from gate.rules_schema import TradeSignal, AccountState
from gate.engine import pre_trade_gate, load_rules, _get_paths

class TestGate(unittest.TestCase):
    
    def setUp(self):
        self.tz = ZoneInfo("America/New_York")
        self.rules_path, self.blocks_path, self.control_path = _get_paths()
        
        # Backup existing rules.json if any
        self.rules_backup = None
        if os.path.exists(self.rules_path):
            with open(self.rules_path, "r") as f:
                self.rules_backup = f.read()
                
        # Backup control.json
        self.control_backup = None
        if os.path.exists(self.control_path):
            with open(self.control_path, "r") as f:
                self.control_backup = f.read()

        # Backup blocks.jsonl if any
        self.blocks_backup = None
        if os.path.exists(self.blocks_path):
            with open(self.blocks_path, "r") as f:
                self.blocks_backup = f.read()
            os.remove(self.blocks_path)

        # Seed clean control.json
        with open(self.control_path, "w") as f:
            json.dump({"halted": False, "halt_reason": "", "live": False, "rules_degraded": False}, f)

        # Standard inputs
        self.account = AccountState(
            equity_usd=1000.00,
            open_positions=[],
            total_open_risk_usd=0.00,
            total_open_notional_usd=0.00,
            day_trades_rolling5=0,
            realized_pnl_today_usd=0.00,
            realized_pnl_week_usd=0.00
        )
        
        self.signal = TradeSignal(
            signal_id="test-gate-uuid",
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
            opening_range_break=False
        )

    def tearDown(self):
        # Restore backups
        if self.rules_backup is not None:
            with open(self.rules_path, "w") as f:
                f.write(self.rules_backup)
        elif os.path.exists(self.rules_path):
            os.remove(self.rules_path)
            
        if self.control_backup is not None:
            with open(self.control_path, "w") as f:
                f.write(self.control_backup)
        elif os.path.exists(self.control_path):
            os.remove(self.control_path)
            
        if os.path.exists(self.blocks_path):
            os.remove(self.blocks_path)
        if self.blocks_backup is not None:
            with open(self.blocks_path, "w") as f:
                f.write(self.blocks_backup)

    def test_governor_priority(self):
        # Governor should reject trade before rules are even evaluated
        bad_account = self.account.model_copy(update={"realized_pnl_today_usd": -101.00})
        res = pre_trade_gate(self.signal, bad_account)
        self.assertFalse(res.allowed)
        self.assertEqual(res.blocked_by, "governor:daily_loss_halt_pct")

    def test_active_rule_block(self):
        # Setup an active rule that blocks spread_pct > 3%
        active_rules_config = {
            "version": 1,
            "updated_at": datetime.now().isoformat(),
            "rules": [
                {
                    "id": "test_active_spread",
                    "lesson_category": "slippage",
                    "status": "active",
                    "applies_to": ["options_morning"],
                    "condition": {"field": "spread_pct", "op": ">", "value": 0.03},
                    "action": "block_entry",
                    "rationale": "High spread"
                }
            ]
        }
        with open(self.rules_path, "w") as f:
            json.dump(active_rules_config, f)
            
        res = pre_trade_gate(self.signal, self.account)
        self.assertFalse(res.allowed)
        self.assertEqual(res.blocked_by, "test_active_spread")
        
        # Verify block is logged
        self.assertTrue(os.path.exists(self.blocks_path))
        with open(self.blocks_path, "r") as f:
            lines = f.readlines()
        self.assertEqual(len(lines), 1)
        log = json.loads(lines[0])
        self.assertEqual(log["rule_id"], "test_active_spread")
        self.assertEqual(log["rule_status"], "active")

    def test_shadow_rule_logging(self):
        # Setup a shadow rule that triggers on spreads > 3%
        shadow_rules_config = {
            "version": 1,
            "updated_at": datetime.now().isoformat(),
            "rules": [
                {
                    "id": "test_shadow_spread",
                    "lesson_category": "slippage",
                    "status": "shadow",
                    "applies_to": ["options_morning"],
                    "condition": {"field": "spread_pct", "op": ">", "value": 0.03},
                    "action": "block_entry",
                    "rationale": "High spread shadow"
                }
            ]
        }
        with open(self.rules_path, "w") as f:
            json.dump(shadow_rules_config, f)
            
        res = pre_trade_gate(self.signal, self.account)
        self.assertTrue(res.allowed)
        self.assertIsNone(res.blocked_by)
        self.assertEqual(res.shadow_hits, ["test_shadow_spread"])
        
        # Verify shadow hit is logged
        self.assertTrue(os.path.exists(self.blocks_path))
        with open(self.blocks_path, "r") as f:
            lines = f.readlines()
        self.assertEqual(len(lines), 1)
        log = json.loads(lines[0])
        self.assertEqual(log["rule_id"], "test_shadow_spread")
        self.assertEqual(log["rule_status"], "shadow")

    def test_hot_reload_degraded_fallback(self):
        # 1. Write clean config
        clean_config = {
            "version": 1,
            "updated_at": datetime.now().isoformat(),
            "rules": [
                {
                    "id": "test_clean",
                    "lesson_category": "slippage",
                    "status": "shadow",
                    "applies_to": ["options_morning"],
                    "condition": {"field": "rsi", "op": ">", "value": 90},
                    "action": "block_entry",
                    "rationale": "Overbought"
                }
            ]
        }
        with open(self.rules_path, "w") as f:
            json.dump(clean_config, f)
            
        # Trigger load
        load_rules(self.rules_path, self.control_path)
        
        # Verify rules_degraded is False
        with open(self.control_path, "r") as f:
            control = json.load(f)
        self.assertFalse(control.get("rules_degraded"))
        
        # 2. Overwrite rules.json with invalid JSON
        with open(self.rules_path, "w") as f:
            f.write("{invalid_json: true")
            
        # Trigger load (must fallback to clean_config in memory and set rules_degraded)
        loaded = load_rules(self.rules_path, self.control_path)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.rules[0].id, "test_clean")
        
        # Verify control.json has rules_degraded=True
        with open(self.control_path, "r") as f:
            control = json.load(f)
        self.assertTrue(control.get("rules_degraded"))

if __name__ == '__main__':
    unittest.main()
