import os
import sys
import json
import unittest
import tempfile
import datetime
from zoneinfo import ZoneInfo
from unittest.mock import MagicMock, AsyncMock

# Setup paths
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(REPO_DIR)
sys.path.append(os.path.join(REPO_DIR, "src"))

from proposals.schema import TradeProposal, OptionDetails
from proposals.queue import ProposalQueue
from portfolio.portfolio_governor import check_portfolio_governor, GovernorVerdict
from execution.execution_engine import ExecutionEngine
from gate.rules_schema import AccountState
import accounting.database

class TestExecutionGovernor(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db_fd, self.temp_db_path = tempfile.mkstemp(suffix=".db")
        # Overwrite database DB_PATH for tests
        import accounting.database
        accounting.database.DB_PATH = self.temp_db_path
        accounting.database.init_db()

        self.tz = ZoneInfo("America/New_York")
        self.account = AccountState(
            equity_usd=1000.00,
            open_positions=[],
            total_open_risk_usd=0.00,
            total_open_notional_usd=0.00,
            day_trades_rolling5=0,
            realized_pnl_today_usd=0.00,
            realized_pnl_week_usd=0.00
        )
        
        self.risk_config = {
            "max_position_notional_pct": 0.20,
            "max_total_notional_pct": 0.60,
            "max_total_open_risk_pct": 0.15,
            "max_day_trades_rolling5": 3,
            "daily_loss_halt_pct": 0.03
        }

        self.proposal = TradeProposal(
            proposal_id="prop-test-exec",
            strategy_id="options_morning",
            strategy_version="1.0.0",
            feature_snapshot_id="snap-mock-123",
            symbol="AAPL",
            instrument="option",
            side="buy_call",
            qty=1,
            price=0.50, # Size = $50.00 (5% of equity)
            invalidation_price=0.42, # Risk = $8.00 (0.8% of equity)
            target_price=0.65,
            expected_r_multiple=1.875,
            signal_generated_at=datetime.datetime.now(self.tz).isoformat(),
            expires_at=(datetime.datetime.now(self.tz) + datetime.timedelta(minutes=5)).isoformat(),
            option_details=OptionDetails(
                option_id="opt-AAPL-12345",
                strike_price=150.0,
                expiration_date="2026-07-17",
                option_type="call",
                bid=0.48,
                ask=0.52,
                mid=0.50,
                spread_pct=0.08,
                open_interest=500,
                volume=120
            )
        )
        
        # Insert feature snapshot for foreign key constraint
        mock_snapshot = {
            "snapshot_id": "snap-mock-123",
            "symbol": "AAPL",
            "timestamp": datetime.datetime.now(self.tz).isoformat(),
            "feature_schema_version": "1.0"
        }
        accounting.database.insert_feature_snapshot(mock_snapshot)

    async def asyncTearDown(self):
        os.close(self.db_fd)
        if os.path.exists(self.temp_db_path):
            os.remove(self.temp_db_path)

    async def test_governor_approval(self):
        verdict = check_portfolio_governor(self.proposal, self.account, self.risk_config)
        self.assertTrue(verdict.allowed)

    async def test_governor_rejects_oversized_notional(self):
        # Quantity = 10, Size = $500 (50% of equity, exceeding 8% option premium limit)
        bad_prop = self.proposal.model_copy(update={"qty": 10})
        verdict = check_portfolio_governor(bad_prop, self.account, self.risk_config)
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.blocked_by, "governor:max_option_premium_pct")

    async def test_governor_rejects_oversized_risk(self):
        # Quantity = 1, Price = 0.50, Invalidation = 0.30, Target = 1.00 (planned loss = $20, exceeding 1% NAV limit of $10)
        bad_prop = self.proposal.model_copy(update={
            "qty": 1,
            "price": 0.50,
            "invalidation_price": 0.30,
            "target_price": 1.00,
            "expected_r_multiple": 2.5
        })
        verdict = check_portfolio_governor(bad_prop, self.account, self.risk_config)
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.blocked_by, "governor:max_planned_loss_pct")

    async def test_governor_rejects_low_r_multiple(self):
        # target_price = 0.51, invalidation_price = 0.30
        bad_prop = self.proposal.model_copy(update={
            "target_price": 0.51,
            "invalidation_price": 0.30,
            "expected_r_multiple": 0.05
        })
        verdict = check_portfolio_governor(bad_prop, self.account, self.risk_config)
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.blocked_by, "governor:min_r_multiple")

    async def test_execution_engine_dry_run(self):
        # Enqueue first
        ProposalQueue.enqueue(self.proposal)
        
        # Execute via dry run
        mock_client = MagicMock()
        engine = ExecutionEngine(mock_client)
        success = await engine.execute_proposal(self.proposal, dry_run=True)
        self.assertTrue(success)
        
        # Verify status in database is FILLED
        conn = accounting.database.get_connection()
        row = conn.execute("SELECT status FROM trade_proposals WHERE proposal_id = 'prop-test-exec'").fetchone()
        self.assertEqual(row["status"], "FILLED")
        
        # Verify execution is written to DB
        exec_row = conn.execute("SELECT * FROM executions WHERE broker_order_id = 'order-sim-prop-test-exec'").fetchone()
        self.assertIsNotNone(exec_row)
        self.assertEqual(float(exec_row["quantity"]), 1.0)
        conn.close()

if __name__ == '__main__':
    unittest.main()
