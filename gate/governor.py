import os
import json
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pydantic import BaseModel
from typing import Optional, Tuple
from gate.rules_schema import TradeSignal, AccountState

logger = logging.getLogger("gate.governor")

def get_realized_pnl_from_ledger() -> Tuple[float, float]:
    """
    Reads state/ledger.jsonl and calculates the sum of realized P&L for today and this week.
    Returns:
        (realized_pnl_today, realized_pnl_week)
    """
    repo_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ledger_path = os.path.join(repo_dir, "state", "ledger.jsonl")
    if not os.path.exists(ledger_path):
        return 0.0, 0.0
        
    ny_tz = ZoneInfo("America/New_York")
    now = datetime.now(ny_tz)
    today_date = now.date()
    start_of_week = now - timedelta(days=now.weekday()) # Monday of current week
    start_of_week_date = start_of_week.date()
    
    today_pnl = 0.0
    week_pnl = 0.0
    
    try:
        with open(ledger_path, "r") as f:
            for line in f:
                if not line.strip():
                    continue
                trade = json.loads(line)
                resolved_at_str = trade.get("ts") or trade.get("timestamp")
                if not resolved_at_str:
                    continue
                trade_dt = datetime.fromisoformat(resolved_at_str).astimezone(ny_tz)
                trade_date = trade_dt.date()
                trade_pnl = float(trade.get("realized_pl") or trade.get("realized_pnl") or 0.0)
                
                if trade_date == today_date:
                    today_pnl += trade_pnl
                if trade_date >= start_of_week_date:
                    week_pnl += trade_pnl
    except Exception as e:
        logger.error(f"Error calculating realized P&L from ledger: {e}")
        
    return today_pnl, week_pnl

def load_risk_config() -> dict:
    repo_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    config_path = os.path.join(repo_dir, "config", "risk.json")
    if not os.path.exists(config_path):
        raise ValueError(f"Risk configuration file missing at {config_path}")
    try:
        with open(config_path, "r") as f:
            config = json.load(f)
    except Exception as e:
        raise ValueError(f"Invalid JSON in risk config: {e}")
        
    # Hard validation ceilings.
    # These caps are deliberately close to the values below them — the previous
    # ceilings (15% / 50% / 20%) were loose enough that risk.json drifted right
    # up against them (to 15% daily / 45% weekly / 15% per-trade) without
    # tripping any check, and a 45%-equity weekly halt did not stop the
    # 2026-07-09 week that lost ~19%. Loosening these ceilings requires editing
    # this code, not just risk.json, so future "refinement" can't silently
    # widen the backstop again.
    if config.get("daily_loss_halt_pct", 0.99) > 0.10:
        raise ValueError("Unsafe daily_loss_halt_pct configured. Ceiling is 10% (0.10)")
    if config.get("weekly_loss_halt_pct", 0.99) > 0.20:
        raise ValueError("Unsafe weekly_loss_halt_pct configured. Ceiling is 20% (0.20)")
    if config.get("max_allowed_risk_per_trade_pct", 0.99) > 0.15:
        raise ValueError("Unsafe max_allowed_risk_per_trade_pct configured. Ceiling is 15% (0.15)")
    if config.get("max_position_notional_pct", 0.99) > 0.90:
        raise ValueError("Unsafe max_position_notional_pct configured. Ceiling is 90% (0.90)")
    if config.get("max_total_open_risk_pct", 0.99) > 0.25:
        raise ValueError("Unsafe max_total_open_risk_pct configured. Ceiling is 25% (0.25)")
    if config.get("max_total_notional_pct", 0.99) > 0.95:
        raise ValueError("Unsafe max_total_notional_pct configured. Ceiling is 95% (0.95)")
    max_day_trades = config.get("max_day_trades_rolling5")
    if max_day_trades is None or (max_day_trades > 5 and max_day_trades != 999):
        raise ValueError("Unsafe max_day_trades_rolling5 configured. Ceiling is 5 (or 999 for unlimited), and it must be set.")

    return config

LIMITS = load_risk_config()

class GovernorVerdict(BaseModel):
    allowed: bool
    blocked_by: Optional[str] = None
    reason: Optional[str] = None

def check_governor(signal: TradeSignal, account: AccountState) -> GovernorVerdict:
    """
    Enforces portfolio-wide risk rules and checks for limit breaches.
    Fails closed if any inputs are missing or invalid.
    """
    try:
        # Fail-closed if input states are missing
        if not signal or not account:
            return GovernorVerdict(
                allowed=False,
                blocked_by="governor:missing_inputs",
                reason="Signal or AccountState is None."
            )
            
        # Fail-closed on missing fields in AccountState
        required_fields = [
            "equity_usd", "open_positions", "total_open_risk_usd",
            "total_open_notional_usd", "day_trades_rolling5",
            "realized_pnl_today_usd", "realized_pnl_week_usd"
        ]
        for field in required_fields:
            if getattr(account, field) is None:
                return GovernorVerdict(
                    allowed=False,
                    blocked_by=f"governor:missing_{field}",
                    reason=f"AccountState is missing required field '{field}'."
                )

        # 1. Clock staleness check
        now = datetime.now(signal.ts.tzinfo)
        time_diff = (now - signal.ts).total_seconds()
        if time_diff > LIMITS["max_data_staleness_sec"]:
            return GovernorVerdict(
                allowed=False,
                blocked_by="governor:max_data_staleness_sec",
                reason=f"Signal data is stale by {time_diff:.1f}s (max allowed: {LIMITS['max_data_staleness_sec']}s)."
            )

        # 2. Daily Loss Halt
        daily_loss_threshold = -1 * (account.equity_usd * LIMITS["daily_loss_halt_pct"])
        if account.realized_pnl_today_usd <= daily_loss_threshold:
            return GovernorVerdict(
                allowed=False,
                blocked_by="governor:daily_loss_halt_pct",
                reason=f"Daily loss limit hit: Today's P&L ${account.realized_pnl_today_usd:.2f} is <= ${daily_loss_threshold:.2f} ({LIMITS['daily_loss_halt_pct']*100:.0f}% equity)."
            )

        # 3. Weekly Loss Halt
        weekly_loss_threshold = -1 * (account.equity_usd * LIMITS["weekly_loss_halt_pct"])
        if account.realized_pnl_week_usd <= weekly_loss_threshold:
            return GovernorVerdict(
                allowed=False,
                blocked_by="governor:weekly_loss_halt_pct",
                reason=f"Weekly loss limit hit: Week's P&L ${account.realized_pnl_week_usd:.2f} is <= ${weekly_loss_threshold:.2f} ({LIMITS['weekly_loss_halt_pct']*100:.0f}% equity)."
            )

        # 4. Pattern Day Trader check (Rolling 5-day Day Trades)
        # Block the 4th trade (index starting at 3)
        if LIMITS.get("max_day_trades_rolling5") is not None:
            if account.day_trades_rolling5 >= LIMITS["max_day_trades_rolling5"]:
                return GovernorVerdict(
                    allowed=False,
                    blocked_by="governor:max_day_trades_rolling5",
                    reason=f"Pattern Day Trader blocker: Rolling 5-day trade count is {account.day_trades_rolling5} (max allowed: {LIMITS['max_day_trades_rolling5']})."
                )

        # 5. Position notional hard-dollar cap. This was previously deleted
        # on the theory that "the percent cap is sufficient," but a
        # percent-only cap grows with equity and stops being a backstop the
        # moment the account recovers — restored so a single position can
        # never exceed a fixed dollar ceiling regardless of equity.
        if signal.notional_usd > LIMITS["max_position_notional_usd"]:
            return GovernorVerdict(
                allowed=False,
                blocked_by="governor:max_position_notional_usd",
                reason=f"Trade notional ${signal.notional_usd:.2f} exceeds hard cap ${LIMITS['max_position_notional_usd']:.2f}."
            )

        # 6. Position notional percent cap
        notional_pct_limit = account.equity_usd * LIMITS["max_position_notional_pct"]
        if signal.notional_usd > notional_pct_limit:
            return GovernorVerdict(
                allowed=False,
                blocked_by="governor:max_position_notional_pct",
                reason=f"Trade notional ${signal.notional_usd:.2f} exceeds max position limit ${notional_pct_limit:.2f} ({LIMITS['max_position_notional_pct']*100:.0f}% equity)."
            )

        # 7. Single position risk limit
        risk_pct_limit = account.equity_usd * LIMITS["max_allowed_risk_per_trade_pct"]
        if signal.max_loss_usd > risk_pct_limit:
            return GovernorVerdict(
                allowed=False,
                blocked_by="governor:max_allowed_risk_per_trade_pct",
                reason=f"Trade max risk ${signal.max_loss_usd:.2f} exceeds limit ${risk_pct_limit:.2f} ({LIMITS['max_allowed_risk_per_trade_pct']*100:.0f}% equity risk per trade)."
            )

        # 8. Total portfolio open risk check
        total_risk_limit = account.equity_usd * LIMITS["max_total_open_risk_pct"]
        projected_total_risk = account.total_open_risk_usd + signal.max_loss_usd
        if projected_total_risk > total_risk_limit:
            return GovernorVerdict(
                allowed=False,
                blocked_by="governor:max_total_open_risk_pct",
                reason=f"Projected portfolio open risk ${projected_total_risk:.2f} exceeds limit ${total_risk_limit:.2f} ({LIMITS['max_total_open_risk_pct']*100:.0f}% equity limit)."
            )

        # 9. Total portfolio open notional check
        total_notional_limit = account.equity_usd * LIMITS["max_total_notional_pct"]
        projected_total_notional = account.total_open_notional_usd + signal.notional_usd
        if projected_total_notional > total_notional_limit:
            return GovernorVerdict(
                allowed=False,
                blocked_by="governor:max_total_notional_pct",
                reason=f"Projected portfolio open notional ${projected_total_notional:.2f} exceeds limit ${total_notional_limit:.2f} ({LIMITS['max_total_notional_pct']*100:.0f}% equity limit)."
            )

        # All governor limits passed
        return GovernorVerdict(allowed=True)

    except Exception as e:
        logger.exception("Governor execution failed due to an unhandled exception. Failing closed.")
        return GovernorVerdict(
            allowed=False,
            blocked_by="governor:internal_error",
            reason=f"Unhandled governor error: {e}"
        )
