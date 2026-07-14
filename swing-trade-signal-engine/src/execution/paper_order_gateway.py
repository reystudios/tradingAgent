"""
Order gateway for ACCOUNT_MODE=paper. Deliberately has no RobinhoodMCPClient
(or any client) reference at all -- a structural guarantee against real-account
contact, not just a runtime mode check. See
tests/test_paper_order_gateway.py's AST import-guard test, which fails loudly
if this module (or paper_portfolio.py) ever imports RobinhoodMCPClient/OrderGateway.
"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agents.head_agent import TradeBias, TradePlan
from execution.paper_portfolio import PaperPortfolio, save_portfolio


class PaperOrderGateway:
    """Routes fills into a persisted PaperPortfolio. Never touches a real broker."""

    def __init__(self, portfolio: PaperPortfolio, portfolio_path: str):
        self.portfolio = portfolio
        self.portfolio_path = portfolio_path

    async def place_equity_order(self, plan: TradePlan) -> Dict[str, Any]:
        if plan.bias is TradeBias.LONG:
            result = self.portfolio.fill_buy(plan)
        else:
            result = self.portfolio.fill_sell(plan)
        save_portfolio(self.portfolio, self.portfolio_path)
        return result

    async def place_option_order(self, plan: Any) -> Dict[str, Any]:
        raise NotImplementedError(
            "Options stay advisory-only under ACCOUNT_MODE=paper — no paper execution for options."
        )
