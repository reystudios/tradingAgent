"""
Directional Options Agent — long calls/puts off the equity swing signal.

Unlike OptionsAgent (the CSP/CC wheel, which sells premium and needs
collateral), this buys defined-risk options: a call on a LONG swing bias, a
put on a SHORT swing bias. Max loss is the premium paid by construction, so
sizing is premium-based, not collateral-based.

Advisory only: builds OptionsTradePlan objects with action="buy_to_open" but
never places an order — see discover_and_evaluate.py.
"""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Dict, List, Optional

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agents.head_agent import AccountConfig, TradeBias, TradePlan
from agents.options_agent import OptionsTradePlan
from agents.options_filters import filter_earnings, filter_liquidity, select_closest_to_delta
from config import DirectionalOptionsConfig
from data.options_data_client import OptionContractSnapshot

if TYPE_CHECKING:
    from data.calendar_client import CalendarClient


class DirectionalOptionsAgent:
    """
    Builds long call/put plans off an already-computed swing TradePlan's bias.
    Does not decide direction itself — HeadAgent.build_watchlist() is the
    single source of truth for that; this agent only picks a contract and a
    size once the direction is known.
    """

    def __init__(
        self,
        account_config: Optional[AccountConfig] = None,
        directional_options_config: Optional[DirectionalOptionsConfig] = None,
        calendar_client: Optional["CalendarClient"] = None,
        block_through_earnings: bool = True,
    ) -> None:
        self.account_config = account_config or AccountConfig()
        self.directional_options_config = directional_options_config or DirectionalOptionsConfig()
        self.calendar_client = calendar_client
        self.block_through_earnings = block_through_earnings

    def build_directional_plans(
        self,
        chains: Dict[str, List[OptionContractSnapshot]],
        swing_plans: Dict[str, TradePlan],
    ) -> List[OptionsTradePlan]:
        """
        One plan per ticker that has both a swing bias and a liquid, tradable
        contract. If the best contract's premium exceeds the budget, the plan
        is still returned with contracts=0 (a "would have picked this, but
        it's over budget" hypothetical) rather than being dropped silently —
        callers can tell an actionable pick apart from a hypothetical one by
        checking contracts >= 1 vs. contracts == 0.
        """
        plans: List[OptionsTradePlan] = []
        config = self.directional_options_config

        for ticker, swing_plan in swing_plans.items():
            contracts = chains.get(ticker)
            if not contracts:
                continue

            if swing_plan.bias == TradeBias.LONG:
                option_type = "call"
                target_delta = config.target_call_delta
            elif swing_plan.bias == TradeBias.SHORT:
                option_type = "put"
                target_delta = config.target_put_delta
            else:
                continue

            # DTE window is applied by the chain fetch itself (OptionsDataClient.get_chain(
            # ticker, config.min_dte, config.max_dte)), matching OptionsAgent's convention
            # of trusting the caller-supplied chain range rather than re-filtering here.
            candidates = [c for c in contracts if c.option_type == option_type]
            candidates = filter_liquidity(candidates, config.min_open_interest, config.max_bid_ask_spread_percent)
            candidates = filter_earnings(
                ticker, candidates,
                self.calendar_client if self.block_through_earnings else None,
                config.max_dte, config.earnings_blackout_days,
            )
            if not candidates:
                continue

            best = select_closest_to_delta(candidates, target_delta)
            num_contracts = self._size_by_premium(best)
            cost_per_contract = round(100 * best.mid_price, 2)

            if num_contracts <= 0:
                plan = OptionsTradePlan(
                    ticker=ticker,
                    option_type=option_type,
                    action="buy_to_open",
                    strike=best.strike,
                    expiration=best.expiration,
                    contracts=0,
                    limit_price=best.mid_price,
                    approx_delta=best.approx_delta,
                    days_to_expiration=best.days_to_expiration,
                    premium_estimate=cost_per_contract,
                    max_risk_note=f"Over budget: 1 contract costs ${cost_per_contract:,.2f}, budget is ${self._max_dollar_risk:,.2f}",
                    reason=(
                        f"Would buy {ticker} {best.expiration} ${best.strike} {option_type} "
                        f"(~{best.approx_delta:.2f} delta, {best.days_to_expiration} DTE) — riding the "
                        f"{swing_plan.bias.value.upper()} swing setup (score {swing_plan.setup_score}/100), "
                        f"but 1 contract exceeds the budget."
                    ),
                    invalidation="N/A — not sized (over budget).",
                )
                plans.append(plan)
                continue

            total_cost = round(num_contracts * cost_per_contract, 2)
            plan = OptionsTradePlan(
                ticker=ticker,
                option_type=option_type,
                action="buy_to_open",
                strike=best.strike,
                expiration=best.expiration,
                contracts=num_contracts,
                limit_price=best.mid_price,
                approx_delta=best.approx_delta,
                days_to_expiration=best.days_to_expiration,
                premium_estimate=total_cost,
                max_risk_note=f"Defined risk: max loss = premium paid (${total_cost:,.2f})",
                reason=(
                    f"Buy {num_contracts}x {ticker} {best.expiration} ${best.strike} {option_type} "
                    f"(~{best.approx_delta:.2f} delta, {best.days_to_expiration} DTE) — riding the "
                    f"{swing_plan.bias.value.upper()} swing setup (score {swing_plan.setup_score}/100)."
                ),
                invalidation=f"Underlying doesn't reach ${best.strike:.2f} by expiration (expires worthless).",
            )
            plans.append(plan)

        return plans

    @property
    def _max_dollar_risk(self) -> float:
        # Deliberately independent of AccountConfig.max_dollar_risk (equity's
        # 2%-of-balance risk cap) -- see DirectionalOptionsConfig's docstring.
        return self.account_config.account_balance * self.directional_options_config.max_risk_percent

    def _size_by_premium(self, contract: OptionContractSnapshot) -> int:
        """Max whole contracts whose total premium cost stays within the budget."""
        if contract.mid_price <= 0:
            return 0
        max_by_budget = int(self._max_dollar_risk // (contract.mid_price * 100))
        return max(0, min(max_by_budget, self.directional_options_config.max_contracts_per_position))
