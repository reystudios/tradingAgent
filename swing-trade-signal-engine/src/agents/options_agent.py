"""
Options Agent — cash-secured-put -> covered-call wheel strategy.

Mirrors HeadAgent's constructor shape (account_config, a *_config) for
consistency with the existing equity screener. Builds OptionsTradePlan objects
from OptionContractSnapshot chain data; does not place orders itself (that's
execution.order_gateway.OrderGateway's job).
"""

from __future__ import annotations

import datetime
import os
import sys
from dataclasses import dataclass
from typing import AbstractSet, Dict, List, Optional

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agents.head_agent import AccountConfig
from config import OptionsConfig

try:
    from data.calendar_client import CalendarClient
except ImportError:
    CalendarClient = None  # type: ignore

from data.options_data_client import OptionContractSnapshot


@dataclass(frozen=True)
class OptionsTradePlan:
    """A complete, human-reviewable options trade plan for one wheel leg."""

    ticker: str
    option_type: str  # "put" | "call"
    action: str  # "sell_to_open" | "buy_to_close"
    strike: float
    expiration: str
    contracts: int
    limit_price: float
    approx_delta: float
    days_to_expiration: int
    premium_collected_estimate: float
    max_risk_note: str
    reason: str
    invalidation: str


class OptionsAgent:
    """
    Implements a cash-secured-put -> covered-call wheel:
      - CSP leg: sell puts on tickers we don't already hold >=100 shares of.
      - CC leg: sell calls against tickers we hold >=100 shares of, strike
        never below cost basis so assignment can't lock in a loss.

    Both legs filter out illiquid contracts and (by default) contracts whose
    expiration crosses a known earnings date for that ticker.
    """

    def __init__(
        self,
        account_config: Optional[AccountConfig] = None,
        options_config: Optional[OptionsConfig] = None,
        calendar_client: Optional["CalendarClient"] = None,
        block_through_earnings: bool = True,
    ) -> None:
        self.account_config = account_config or AccountConfig()
        self.options_config = options_config or OptionsConfig()
        self.calendar_client = calendar_client
        self.block_through_earnings = block_through_earnings

    def build_csp_plans(
        self,
        chains: Dict[str, List[OptionContractSnapshot]],
        held_equity_tickers: AbstractSet[str],
        existing_option_tickers: AbstractSet[str] = frozenset(),
        existing_open_position_count: int = 0,
    ) -> List[OptionsTradePlan]:
        """Build cash-secured-put plans for tickers we don't already have exposure to."""
        plans: List[OptionsTradePlan] = []
        remaining_budget = self.account_config.account_balance * self.options_config.max_options_allocation_percent
        open_count = existing_open_position_count

        for ticker, contracts in chains.items():
            if open_count >= self.options_config.max_concurrent_option_positions:
                break
            if ticker in held_equity_tickers or ticker in existing_option_tickers:
                continue

            puts = [c for c in contracts if c.option_type == "put"]
            puts = self._filter_liquidity(puts)
            puts = self._filter_earnings(ticker, puts)
            if not puts:
                continue

            best = self._select_closest_to_delta(puts, self.options_config.target_put_delta)
            num_contracts = self._size_csp(best, remaining_budget)
            if num_contracts <= 0:
                continue

            plan = OptionsTradePlan(
                ticker=ticker,
                option_type="put",
                action="sell_to_open",
                strike=best.strike,
                expiration=best.expiration,
                contracts=num_contracts,
                limit_price=best.mid_price,
                approx_delta=best.approx_delta,
                days_to_expiration=best.days_to_expiration,
                premium_collected_estimate=round(num_contracts * 100 * best.mid_price, 2),
                max_risk_note=f"Cash-secured: requires ${best.strike * 100 * num_contracts:,.2f} collateral",
                reason=(
                    f"Sell {num_contracts}x {ticker} {best.expiration} ${best.strike} put "
                    f"(~{best.approx_delta:.2f} delta, {best.days_to_expiration} DTE) — CSP wheel entry."
                ),
                invalidation=f"Underlying closes below ${best.strike:.2f} at expiration (assignment).",
            )
            plans.append(plan)
            remaining_budget -= best.strike * 100 * num_contracts
            open_count += 1

        return plans

    def build_cc_plans(
        self,
        chains: Dict[str, List[OptionContractSnapshot]],
        positions: Dict[str, dict],
        existing_option_tickers: AbstractSet[str] = frozenset(),
        existing_open_position_count: int = 0,
    ) -> List[OptionsTradePlan]:
        """Build covered-call plans against tickers we hold >=100 shares of."""
        plans: List[OptionsTradePlan] = []
        open_count = existing_open_position_count

        for ticker, pos in positions.items():
            if open_count >= self.options_config.max_concurrent_option_positions:
                break
            if ticker in existing_option_tickers:
                continue

            shares_held = int(pos.get("total_shares", 0))
            if shares_held < 100:
                continue

            cost_basis = float(pos.get("avg_price", 0.0))
            contracts_available = min(shares_held // 100, self.options_config.max_contracts_per_position)
            if contracts_available <= 0:
                continue

            calls = [c for c in chains.get(ticker, []) if c.option_type == "call"]
            calls = [c for c in calls if c.strike >= cost_basis]
            calls = self._filter_liquidity(calls)
            calls = self._filter_earnings(ticker, calls)
            if not calls:
                continue

            best = self._select_closest_to_delta(calls, self.options_config.target_call_delta)

            plan = OptionsTradePlan(
                ticker=ticker,
                option_type="call",
                action="sell_to_open",
                strike=best.strike,
                expiration=best.expiration,
                contracts=contracts_available,
                limit_price=best.mid_price,
                approx_delta=best.approx_delta,
                days_to_expiration=best.days_to_expiration,
                premium_collected_estimate=round(contracts_available * 100 * best.mid_price, 2),
                max_risk_note=f"Covered: requires {contracts_available * 100} shares held (cost basis ${cost_basis:.2f})",
                reason=(
                    f"Sell {contracts_available}x {ticker} {best.expiration} ${best.strike} call "
                    f"(~{best.approx_delta:.2f} delta, {best.days_to_expiration} DTE) against cost basis "
                    f"${cost_basis:.2f} — CC wheel exit leg."
                ),
                invalidation=f"Underlying closes above ${best.strike:.2f} at expiration (shares called away).",
            )
            plans.append(plan)
            open_count += 1

        return plans

    def _filter_liquidity(self, contracts: List[OptionContractSnapshot]) -> List[OptionContractSnapshot]:
        return [
            c for c in contracts
            if c.open_interest >= self.options_config.min_open_interest
            and c.bid_ask_spread_percent <= self.options_config.max_bid_ask_spread_percent
        ]

    def _filter_earnings(
        self, ticker: str, contracts: List[OptionContractSnapshot]
    ) -> List[OptionContractSnapshot]:
        if not self.block_through_earnings or self.calendar_client is None or not contracts:
            return contracts

        horizon_days = self.options_config.max_dte + self.options_config.earnings_blackout_days + 5
        earnings_date = self.calendar_client.ticker_next_earnings_date(ticker, within_days=horizon_days)
        if earnings_date is None:
            return contracts

        blackout_start = earnings_date - datetime.timedelta(days=self.options_config.earnings_blackout_days)
        filtered = []
        for c in contracts:
            expiration_date = datetime.date.fromisoformat(c.expiration)
            if expiration_date >= blackout_start:
                continue  # contract's expiration crosses (or is too close to) the earnings date
            filtered.append(c)

        if len(filtered) < len(contracts):
            print(
                f"[OptionsAgent] {ticker}: filtered {len(contracts) - len(filtered)} contract(s) "
                f"crossing earnings on {earnings_date.isoformat()} (blackout starts {blackout_start.isoformat()})."
            )
        return filtered

    def _select_closest_to_delta(
        self, contracts: List[OptionContractSnapshot], target_delta: float
    ) -> OptionContractSnapshot:
        """Closest |delta| to target; ties broken by highest open interest, then narrowest spread."""
        return sorted(
            contracts,
            key=lambda c: (
                round(abs(c.approx_delta - target_delta), 2),
                -c.open_interest,
                c.bid_ask_spread_percent,
            ),
        )[0]

    def _size_csp(self, contract: OptionContractSnapshot, remaining_budget: float) -> int:
        if contract.strike <= 0:
            return 0
        max_by_budget = int(remaining_budget // (contract.strike * 100))
        return max(0, min(max_by_budget, self.options_config.max_contracts_per_position))
