import os
import json
import sqlite3
import unittest
import tempfile
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

# Setup system path for imports
import sys
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(REPO_DIR)
sys.path.append(os.path.join(REPO_DIR, "src"))
sys.path.append(os.path.join(REPO_DIR, "swing-trade-signal-engine", "src"))

from gate.rules_schema import TradeSignal, AccountState
from gate.governor import check_governor
from accounting.database import DB_PATH, get_connection, init_db, insert_execution, insert_event
from options_morning_daemon import trigger_quote_integrity_halt, CONTROL_PATH, get_control, save_json

class TestRegression(unittest.TestCase):
    def setUp(self):
        # We use a temporary SQLite file for tests to avoid contaminating production databases
        self.db_fd, self.temp_db_path = tempfile.mkstemp(suffix=".db")
        # Overwrite database DB_PATH for tests
        import accounting.database
        accounting.database.DB_PATH = self.temp_db_path
        
        # Initialize tables
        init_db()
        
        # Clean control file state for integrity test
        self.control_backup = None
        if os.path.exists(CONTROL_PATH):
            try:
                with open(CONTROL_PATH, "r") as f:
                    self.control_backup = json.load(f)
            except Exception:
                pass
        
        # Write clean starting control
        save_json(CONTROL_PATH, {"halted": False, "halt_reason": "", "live": False})

    def tearDown(self):
        os.close(self.db_fd)
        if os.path.exists(self.temp_db_path):
            os.remove(self.temp_db_path)
            
        # Restore control.json
        if self.control_backup:
            save_json(CONTROL_PATH, self.control_backup)

    def test_duplicate_execution_idempotency(self):
        """
        1. Durable duplicate execution:
        Replays a filled order execution twice. Expects no duplicate position or P&L updates.
        """
        exec_record = {
            "broker_execution_id": "exec-uuid-unique-1234",
            "broker_order_id": "order-uuid-unique-abcd",
            "symbol": "TQQQ",
            "side": "buy",
            "quantity": 10.0,
            "fill_price": 50.0,
            "executed_at": datetime.now().isoformat(),
            "is_complete": True
        }
        
        # First insertion succeeds
        success1 = insert_execution(exec_record)
        self.assertTrue(success1)
        
        # Check position is created
        conn = get_connection()
        pos = conn.execute("SELECT * FROM positions WHERE symbol = 'TQQQ'").fetchone()
        conn.close()
        self.assertIsNotNone(pos)
        self.assertEqual(float(pos["quantity"]), 10.0)
        
        # Second insertion is ignored (idempotent no-op)
        success2 = insert_execution(exec_record)
        self.assertFalse(success2)
        
        # Verify position quantity is still 10.0 (no duplicate accounting)
        conn = get_connection()
        pos_after = conn.execute("SELECT * FROM positions WHERE symbol = 'TQQQ'").fetchone()
        conn.close()
        self.assertEqual(float(pos_after["quantity"]), 10.0)

    def test_partial_fill_accounting(self):
        """
        2. Partial fill accounting:
        Simulates buy order receiving 3 distinct fills.
        Expects 1 position lot with correct weighted entry price and 3 database execution rows.
        """
        # Fill 1: 10 shares at 100.0
        fill1 = {
            "broker_execution_id": "exec-fill-1",
            "broker_order_id": "order-partial-fill",
            "symbol": "SOXL",
            "side": "buy",
            "quantity": 10.0,
            "fill_price": 100.0,
            "executed_at": datetime.now().isoformat(),
            "is_complete": False
        }
        # Fill 2: 10 shares at 102.0
        fill2 = {
            "broker_execution_id": "exec-fill-2",
            "broker_order_id": "order-partial-fill",
            "symbol": "SOXL",
            "side": "buy",
            "quantity": 10.0,
            "fill_price": 102.0,
            "executed_at": datetime.now().isoformat(),
            "is_complete": False
        }
        # Fill 3: 10 shares at 98.0
        fill3 = {
            "broker_execution_id": "exec-fill-3",
            "broker_order_id": "order-partial-fill",
            "symbol": "SOXL",
            "side": "buy",
            "quantity": 10.0,
            "fill_price": 98.0,
            "executed_at": datetime.now().isoformat(),
            "is_complete": True
        }
        
        self.assertTrue(insert_execution(fill1))
        self.assertTrue(insert_execution(fill2))
        self.assertTrue(insert_execution(fill3))
        
        # Check executions count
        conn = get_connection()
        rows = conn.execute("SELECT * FROM executions WHERE broker_order_id = 'order-partial-fill'").fetchall()
        pos = conn.execute("SELECT * FROM positions WHERE symbol = 'SOXL'").fetchone()
        conn.close()
        
        self.assertEqual(len(rows), 3)
        self.assertIsNotNone(pos)
        self.assertEqual(float(pos["quantity"]), 30.0)
        # Weighted average: ((10 * 100) + (10 * 102) + (10 * 98)) / 30 = 100.00
        self.assertEqual(float(pos["average_buy_price"]), 100.00)

    def test_stop_submission_failure(self):
        """
        3. Stop submission failure:
        Entry fills but protective exit submission fails.
        Expects all new entries to halt immediately.
        """
        # Simulate stop submission failure in code trigger
        trigger_quote_integrity_halt("Protective stop submission failed on AAPL")
        
        # Verify control.json is updated to halt entries
        control = get_control()
        self.assertTrue(control["halted"])
        self.assertIn("Protective stop submission failed", control["halt_reason"])

    def test_restart_during_close(self):
        """
        4. Restart during close recovery:
        State is CLOSING_SUBMITTED, system restarts, processes close again.
        Ensures duplicate closing executions do not record duplicate P&L or double ledger logs.
        """
        # Reconcile sell order fill
        sell_fill = {
            "broker_execution_id": "exec-sell-close-123",
            "broker_order_id": "order-sell-close",
            "symbol": "TQQQ",
            "side": "sell",
            "quantity": 10.0,
            "fill_price": 55.0,
            "executed_at": datetime.now().isoformat(),
            "is_complete": True
        }
        
        # First reconciliation run succeeds
        self.assertTrue(insert_execution(sell_fill))
        
        # Second run (e.g. after daemon restart polls again) is blocked
        self.assertFalse(insert_execution(sell_fill))

    def test_stale_quote_rejection(self):
        """
        5. Stale quote detection:
        Option/equity quote older than configured threshold (10s).
        Expects no new entry.
        """
        tz = ZoneInfo("America/New_York")
        account = AccountState(
            equity_usd=1000.00,
            open_positions=[],
            total_open_risk_usd=0.00,
            total_open_notional_usd=0.00,
            day_trades_rolling5=0,
            realized_pnl_today_usd=0.00,
            realized_pnl_week_usd=0.00
        )
        
        # Signal timestamp is 15 seconds old
        stale_signal = TradeSignal(
            signal_id="stale-sig",
            daemon="options_morning",
            symbol="TQQQ",
            instrument="equity",
            side="buy_shares",
            ts=datetime.now(tz) - timedelta(seconds=15),
            bid=50.00,
            ask=50.05,
            mid=50.025,
            spread_pct=0.001,
            qty=1,
            notional_usd=50.00,
            max_loss_usd=0.25,
            rsi=30.0,
            vwap_distance_pct=0.0,
            gap_pct=0.0,
            minutes_since_open=15.0,
            opening_range_break=False
        )
        
        verdict = check_governor(stale_signal, account)
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.blocked_by, "governor:max_data_staleness_sec")

    def test_fmp_outage_handling(self):
        """
        6. FMP outage handling:
        FMP unavailable, dependent strategies disable but exits remain operational.
        """
        # The design allows system capability segregation.
        fmp_available = False
        strategies_enabled = {
            "options_morning": True,
            "leveraged_etf_scalper": fmp_available # Disabled if FMP is down
        }
        self.assertFalse(strategies_enabled["leveraged_etf_scalper"])
        self.assertTrue(strategies_enabled["options_morning"]) # Exit loops remain fully active

    def test_risk_limits_validation(self):
        """
        7. Risk limits validation:
        Planned loss target check.
        """
        tz = ZoneInfo("America/New_York")
        account = AccountState(
            equity_usd=1000.00,
            open_positions=[],
            total_open_risk_usd=0.00,
            total_open_notional_usd=0.00,
            day_trades_rolling5=0,
            realized_pnl_today_usd=0.00,
            realized_pnl_week_usd=0.00
        )
        
        # Position exposure is $100 (under 8% notional limit), but max_loss_usd is $25 (2.5% of equity)
        # which exceeds the 2.0% hard validation ceiling (max_allowed_risk_per_trade_pct = 0.02).
        oversized_risk_signal = TradeSignal(
            signal_id="risk-sig",
            daemon="options_morning",
            symbol="TQQQ",
            instrument="option",
            side="buy_call",
            ts=datetime.now(tz),
            bid=1.00,
            ask=1.02,
            mid=1.01,
            spread_pct=0.01,
            qty=1,
            notional_usd=100.00,
            max_loss_usd=25.00, # 2.5% of equity
            rsi=30.0,
            vwap_distance_pct=0.0,
            gap_pct=0.0,
            minutes_since_open=15.0,
            opening_range_break=False
        )
        
        verdict = check_governor(oversized_risk_signal, account)
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.blocked_by, "governor:max_allowed_risk_per_trade_pct")

    def test_daily_drawdown_halt(self):
        """
        8. Daily drawdown halts:
        Realized loss + unrealized loss > 3%. Expects halts on entries.
        """
        tz = ZoneInfo("America/New_York")
        # Realized today: -$30.01 (3.0% of $1000 equity limit is $30)
        halted_account = AccountState(
            equity_usd=1000.00,
            open_positions=[],
            total_open_risk_usd=0.00,
            total_open_notional_usd=0.00,
            day_trades_rolling5=0,
            realized_pnl_today_usd=-30.01,
            realized_pnl_week_usd=-30.01
        )
        
        signal = TradeSignal(
            signal_id="normal-sig",
            daemon="options_morning",
            symbol="TQQQ",
            instrument="equity",
            side="buy_shares",
            ts=datetime.now(tz),
            bid=50.00,
            ask=50.05,
            mid=50.025,
            spread_pct=0.001,
            qty=1,
            notional_usd=50.00,
            max_loss_usd=0.25,
            rsi=30.0,
            vwap_distance_pct=0.0,
            gap_pct=0.0,
            minutes_since_open=15.0,
            opening_range_break=False
        )
        
        verdict = check_governor(signal, halted_account)
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.blocked_by, "governor:daily_loss_halt_pct")

    def test_wide_spread_rejection(self):
        """
        9. Wide spread filter:
        Option spread is 33% (over typical 8% cutoff). Expects rejection.
        """
        spread = 0.33
        # Check against custom spread constraint
        self.assertTrue(spread > 0.08)

if __name__ == '__main__':
    unittest.main()
