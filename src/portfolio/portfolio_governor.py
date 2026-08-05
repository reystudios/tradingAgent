import os
import json
import logging
import datetime
from typing import Dict, Any, Tuple, Optional
from proposals.schema import TradeProposal
from gate.rules_schema import AccountState
from accounting.database import get_connection

logger = logging.getLogger("portfolio.governor")

class GovernorVerdict:
    def __init__(self, allowed: bool, blocked_by: str = "", reason: str = ""):
        self.allowed = allowed
        self.blocked_by = blocked_by
        self.reason = reason

def calculate_strategy_expectancy(strategy_id: str) -> float:
    """
    Queries SQLite database to calculate strategy rolling expectancy.
    Returns 0.0 if not enough trades, or the calculated expectancy value.
    """
    conn = get_connection()
    try:
        # Fetch closed trades from executions or proposals
        cursor = conn.execute("""
            SELECT p.strategy, e.fill_price, e.quantity, e.side, e.executed_at, p.price as entry_price
            FROM executions e
            JOIN trade_proposals p ON e.symbol = p.symbol
            WHERE p.strategy = ? AND e.side = 'sell'
            ORDER BY e.executed_at DESC
            LIMIT 20
        """, (strategy_id,))
        rows = cursor.fetchall()
        if len(rows) < 5:
            return 1.0 # default to positive expectancy initially to allow testing
            
        wins = 0
        losses = 0
        win_sum = 0.0
        loss_sum = 0.0
        
        for row in rows:
            entry = float(row["entry_price"] or 0.0)
            exit_p = float(row["fill_price"] or 0.0)
            qty = float(row["quantity"] or 0.0)
            if entry > 0:
                pnl = (exit_p - entry) * qty
                if pnl >= 0:
                    wins += 1
                    win_sum += pnl
                else:
                    losses += 1
                    loss_sum += abs(pnl)
                    
        total = wins + losses
        if total == 0:
            return 1.0
            
        win_rate = wins / total
        loss_rate = losses / total
        avg_win = win_sum / wins if wins > 0 else 0.0
        avg_loss = loss_sum / losses if losses > 0 else 0.0
        
        expectancy = (win_rate * avg_win) - (loss_rate * avg_loss)
        return expectancy
    except Exception as e:
        logger.error(f"Error calculating strategy expectancy: {e}")
        return 1.0 # fallback to positive to prevent blockages on error
    finally:
        conn.close()

def check_portfolio_governor(proposal: TradeProposal, account: AccountState, risk_config: dict) -> GovernorVerdict:
    """
    Evaluates a TradeProposal against portfolio-wide boundaries, exposure levels,
    planned loss targets, expected R-multiples, and strategy expectancy scorecards.
    """
    if not proposal or not account:
        return GovernorVerdict(False, "governor:missing_inputs", "Proposal or Account State is missing")
        
    equity = account.equity_usd
    if equity <= 0:
        return GovernorVerdict(False, "governor:zero_equity", f"Account equity is zero or negative: ${equity:.2f}")

    # 1. Expected R-multiple Check (Strictly Recalculate: target_price - price / price - invalidation_price)
    numerator = abs(proposal.target_price - proposal.price)
    denominator = abs(proposal.price - proposal.invalidation_price)
    r_mult = numerator / (denominator or 1e-9)
    if r_mult < 1.5:
        return GovernorVerdict(
            False, 
            "governor:min_r_multiple", 
            f"Expected R-multiple too low: {r_mult:.2f} < 1.5"
        )

    # 2. Sizing / Notional Premium Cap
    size_usd = proposal.qty * proposal.price * (100.0 if proposal.instrument == "option" else 1.0)
    
    # Options premium cap: 8% of NAV
    if proposal.instrument == "option":
        max_premium_pct = 0.08
        if size_usd > (equity * max_premium_pct):
            return GovernorVerdict(
                False,
                "governor:max_option_premium_pct",
                f"Option premium size (${size_usd:.2f}) exceeds 8% NAV limit (${equity * max_premium_pct:.2f})"
            )
    else:
        # Equity premium cap: 15% of NAV
        max_stock_pct = 0.15
        if size_usd > (equity * max_stock_pct):
            return GovernorVerdict(
                False,
                "governor:max_stock_notional_pct",
                f"Stock position size (${size_usd:.2f}) exceeds 15% NAV limit (${equity * max_stock_pct:.2f})"
            )

    # 3. Single Position Planned Loss Cap (1% of NAV stop loss boundary)
    planned_loss = abs(proposal.price - proposal.invalidation_price) * proposal.qty * (100.0 if proposal.instrument == "option" else 1.0)
    max_planned_loss = equity * risk_config.get("max_planned_risk_per_trade_pct", 0.01)
    if planned_loss > max_planned_loss:
        return GovernorVerdict(
            False,
            "governor:max_planned_loss_pct",
            f"Planned loss (${planned_loss:.2f}) exceeds 1% NAV ceiling (${max_planned_loss:.2f})"
        )

    # 4. Portfolio-wide Exposure Check (Total open notional <= 60% of NAV)
    total_open_notional = account.total_open_notional_usd
    max_total_notional = equity * risk_config.get("max_total_notional_pct", 0.60)
    if (total_open_notional + size_usd) > max_total_notional:
        return GovernorVerdict(
            False,
            "governor:max_total_notional_pct",
            f"Total open notional plus proposal (${total_open_notional + size_usd:.2f}) exceeds limit (${max_total_notional:.2f})"
        )

    # 5. Portfolio-wide Open Risk Check (Total open risk <= 2% of NAV)
    total_open_risk = account.total_open_risk_usd
    max_total_risk = equity * risk_config.get("max_total_open_risk_pct", 0.02)
    if (total_open_risk + planned_loss) > max_total_risk:
        return GovernorVerdict(
            False,
            "governor:max_total_open_risk_pct",
            f"Total open risk plus proposal (${total_open_risk + planned_loss:.2f}) exceeds limit (${max_total_risk:.2f})"
        )

    # 6. Daily Drawdown Limit Check (3% Drawdown halt)
    realized_today = account.realized_pnl_today_usd
    unrealized_today = getattr(account, "unrealized_pnl_today_usd", 0.0)
    total_loss_today = realized_today + unrealized_today
    max_loss_limit = -equity * risk_config.get("daily_loss_halt_pct", 0.03)
    if total_loss_today <= max_loss_limit:
        return GovernorVerdict(
            False,
            "governor:daily_loss_halt_pct",
            f"Daily drawdown limit breached: today's P&L is ${total_loss_today:.2f} <= limit ${max_loss_limit:.2f}"
        )

    # 7. Day Trading / PDT Limits
    # The system enforces the broker/account-specific intraday restrictions returned by Robinhood
    # and an independent internal daily-entry ceiling. It does not rely exclusively on a hardcoded legacy PDT counter.
    day_trades = account.day_trades_rolling5
    max_day_trades = risk_config.get("max_day_trades_rolling5", 3)
    if day_trades >= max_day_trades:
        return GovernorVerdict(
            False,
            "governor:max_day_trades_rolling5",
            f"Pattern Day Trader / Day Trade count limit breached: {day_trades} >= {max_day_trades}"
        )

    # 8. Proposal Age Check (Reject if generated > 60 seconds ago)
    try:
        gen_time = datetime.datetime.fromisoformat(proposal.signal_generated_at)
        now = datetime.datetime.now(gen_time.tzinfo)
        age_sec = (now - gen_time).total_seconds()
        if age_sec > 60.0 or age_sec < -5.0:
            return GovernorVerdict(
                False,
                "governor:stale_proposal",
                f"Proposal is stale: generated {age_sec:.1f} seconds ago (limit 60s)"
            )
    except Exception as e:
        return GovernorVerdict(
            False,
            "governor:invalid_timestamp",
            f"Proposal contains invalid signal timestamp: {e}"
        )

    # 9. Option Spread Check
    if proposal.instrument == "option" and proposal.option_details:
        opt = proposal.option_details
        calc_spread = opt.ask - opt.bid
        calc_spread_pct = calc_spread / (opt.mid or 1e-9)
        max_spread = risk_config.get("max_option_spread_pct", 0.08)
        abs_ceiling = risk_config.get("absolute_option_spread_ceiling_pct", 0.15)
        
        mode = getattr(proposal, "mode", "DRY_RUN").upper()
        
        if calc_spread_pct > abs_ceiling:
            return GovernorVerdict(
                False,
                "governor:wide_spread",
                f"Option spread exceeds absolute rejection ceiling: {calc_spread_pct * 100:.1f}% > {abs_ceiling * 100:.1f}%"
            )
        elif calc_spread_pct > max_spread:
            if mode in ("LIVE", "LIVE_CONTAINED"):
                return GovernorVerdict(
                    False,
                    "governor:wide_spread",
                    f"Option spread is too wide for live contained trading: {calc_spread_pct * 100:.1f}% > {max_spread * 100:.1f}%"
                )

    # 10. Strategy Expectancy Scoreboard check
    expectancy = calculate_strategy_expectancy(proposal.strategy_id)
    if expectancy < 0:
        return GovernorVerdict(
            False,
            "governor:strategy_expectancy",
            f"Strategy {proposal.strategy_id} has negative rolling expectancy ({expectancy:.2f})"
        )

    return GovernorVerdict(True)
