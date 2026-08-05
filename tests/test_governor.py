import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from gate.rules_schema import TradeSignal, AccountState
from gate.governor import check_governor

class TestGovernor(unittest.TestCase):
    
    def setUp(self):
        # Timezone for tests
        self.tz = ZoneInfo("America/New_York")
        
        # Valid 1000 equity state
        self.account = AccountState(
            equity_usd=1000.00,
            open_positions=[],
            total_open_risk_usd=0.00,
            total_open_notional_usd=0.00,
            day_trades_rolling5=0,
            realized_pnl_today_usd=0.00,
            realized_pnl_week_usd=0.00
        )
        
        # Valid signal within limits
        self.signal = TradeSignal(
            signal_id="test-uuid-gov",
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
            notional_usd=100.00, # 10% of equity
            max_loss_usd=20.00,   # 2% of equity, exactly on the limit
            rsi=68.0,
            vwap_distance_pct=0.012,
            gap_pct=0.008,
            iv=0.65,
            minutes_since_open=15.0,
            opening_range_break=False
        )

    def test_limits_pass(self):
        verdict = check_governor(self.signal, self.account)
        self.assertTrue(verdict.allowed, f"Expected allowed, got blocked by: {verdict.blocked_by} - {verdict.reason}")

    def test_fail_closed_on_missing_inputs(self):
        # None inputs
        v1 = check_governor(None, self.account)
        self.assertFalse(v1.allowed)
        self.assertEqual(v1.blocked_by, "governor:missing_inputs")
        
        v2 = check_governor(self.signal, None)
        self.assertFalse(v2.allowed)
        self.assertEqual(v2.blocked_by, "governor:missing_inputs")

    def test_clock_staleness(self):
        # Signal is 15 seconds in the past
        stale_sig = self.signal.model_copy(update={
            "ts": datetime.now(self.tz) - timedelta(seconds=15)
        })
        v = check_governor(stale_sig, self.account)
        self.assertFalse(v.allowed)
        self.assertEqual(v.blocked_by, "governor:max_data_staleness_sec")

    def test_daily_loss_halt(self):
        # 10% of 1000 is 100. Today's realized loss is -$100.01.
        bad_account = self.account.model_copy(update={"realized_pnl_today_usd": -100.01})
        v = check_governor(self.signal, bad_account)
        self.assertFalse(v.allowed)
        self.assertEqual(v.blocked_by, "governor:daily_loss_halt_pct")

    def test_weekly_loss_halt(self):
        # 15% of 1000 is 150. Week's realized loss is -$150.01.
        bad_account = self.account.model_copy(update={"realized_pnl_week_usd": -150.01})
        v = check_governor(self.signal, bad_account)
        self.assertFalse(v.allowed)
        self.assertEqual(v.blocked_by, "governor:weekly_loss_halt_pct")

    def test_pdt_day_trade_cap(self):
        # Rolling day trade limit blocks at or above limit
        pdt_account = self.account.model_copy(update={"day_trades_rolling5": 3})
        v = check_governor(self.signal, pdt_account)
        self.assertFalse(v.allowed)
        self.assertEqual(v.blocked_by, "governor:max_day_trades_rolling5")

    def test_position_notional_usd_cap(self):
        # Absolute limit is $400. Sizing says $410 notional.
        big_notional_sig = self.signal.model_copy(update={"notional_usd": 410.00})
        v = check_governor(big_notional_sig, self.account)
        self.assertFalse(v.allowed)
        self.assertEqual(v.blocked_by, "governor:max_position_notional_usd")

    def test_position_notional_pct_cap(self):
        # Limit is 15% of equity. Equity=1000, Limit=150. Proposed notional=210.
        high_pct_sig = self.signal.model_copy(update={"notional_usd": 210.00})
        v = check_governor(high_pct_sig, self.account)
        self.assertFalse(v.allowed)
        self.assertEqual(v.blocked_by, "governor:max_position_notional_pct")

    def test_single_position_risk_limit(self):
        # Limit is 2% of equity. Equity=1000, Limit=20. Proposed risk=20.01.
        high_risk_sig = self.signal.model_copy(update={"max_loss_usd": 20.01})
        v = check_governor(high_risk_sig, self.account)
        self.assertFalse(v.allowed)
        self.assertEqual(v.blocked_by, "governor:max_allowed_risk_per_trade_pct")

    def test_total_portfolio_open_risk_limit(self):
        # Total limit is 15% of equity ($150). Already holding $135 open risk.
        # Proposed trade has $20 open risk. Total projected risk = $155.
        risky_account = self.account.model_copy(update={"total_open_risk_usd": 135.00})
        v = check_governor(self.signal, risky_account)
        self.assertFalse(v.allowed)
        self.assertEqual(v.blocked_by, "governor:max_total_open_risk_pct")

    def test_total_portfolio_open_notional_limit(self):
        # Total limit is 45% of equity ($450). Already holding $510 open notional.
        # Proposed trade has $100 notional. Total projected notional = $610.
        overallocated_account = self.account.model_copy(update={"total_open_notional_usd": 510.00})
        v = check_governor(self.signal, overallocated_account)
        self.assertFalse(v.allowed)
        self.assertEqual(v.blocked_by, "governor:max_total_notional_pct")

    def test_sofi_regression_breach(self):
        # Account equity is $1,120.92 (SOFI trade conditions)
        sofi_account = AccountState(
            equity_usd=1120.92,
            open_positions=[],
            total_open_risk_usd=0.00,
            total_open_notional_usd=0.00,
            day_trades_rolling5=0,
            realized_pnl_today_usd=0.00,
            realized_pnl_week_usd=0.00
        )
        
        # Proposed SOFI trade: 13 contracts @ $0.50 ($650 notional)
        # Sizing risk at -20% exit stop-loss is 0.20 * $650 = $130
        sofi_signal = TradeSignal(
            signal_id="sofi-regression-uuid",
            daemon="options_morning",
            symbol="SOFI",
            instrument="option",
            side="buy_call",
            ts=datetime.now(self.tz),
            bid=0.48,
            ask=0.52,
            mid=0.50,
            spread_pct=0.08,
            qty=13,
            notional_usd=650.00,
            max_loss_usd=130.00, # 20% of $650
            rsi=68.0,
            vwap_distance_pct=0.012,
            gap_pct=0.008,
            iv=0.65,
            minutes_since_open=1.0,
            opening_range_break=False
        )

        v = check_governor(sofi_signal, sofi_account)
        self.assertFalse(v.allowed, "SOFI regression signal should have been blocked!")
        # The first breach in checking logic is max_position_notional_usd ($650 > $400)
        self.assertEqual(v.blocked_by, "governor:max_position_notional_usd")

if __name__ == '__main__':
    unittest.main()
