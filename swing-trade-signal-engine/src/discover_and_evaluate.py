"""
Discovery + Dual Evaluation — Advisory Only

Finds fresh candidate tickers (data/ticker_discovery.py, the same
general-purpose discovery main.py's --discover flag uses) and evaluates each
one for both the equity swing signal (agents/head_agent.py) and a directional
long-options signal (agents/directional_options_agent.py — buy a call on a
LONG bias, a put on a SHORT bias).

This script contains no OrderGateway/RobinhoodMCPClient import and places no
orders of any kind, equity or options — it only writes a report. See
CLAUDE.md's "Known backlog" for why: unlike the equity engine, there is no
historical options chain data to backtest a "buy calls off the signal" rule
against, so there's no track record yet to justify autonomy. Wiring in actual
execution is a deliberate, separate future step once the picks here have been
watched and trusted.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import os
import sys

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from agents.directional_options_agent import DirectionalOptionsAgent
from agents.head_agent import HeadAgent, TradePlan
from agents.options_filters import filter_liquidity
from config import (
    FINNHUB_API_KEY,
    load_account_config,
    load_directional_options_config,
    load_discovery_config,
    load_screener_config,
)
from data.calendar_client import CalendarClient
from data.market_data_client import MarketDataClient
from data.market_regime import check_market_regime
from data.options_data_client import OptionsDataClient
from data.ticker_discovery import discover_extra_tickers
from reports.generate_discovery_report import DiscoveryEvalRow, save_discovery_report

DEFAULT_TICKERS = "F,SOFI,AAL,CCL,T,VZ,PYPL,LYFT,RIVN,KGC,DKNG,SIRI,NIO"


async def evaluate(base_tickers: list[str]) -> list[DiscoveryEvalRow]:
    account = load_account_config()
    discovery_config = load_discovery_config()
    directional_options_config = load_directional_options_config()
    # allow_short only exists to stop the equity engine from producing a plan
    # the broker would reject (cash accounts can't short shares) -- it's
    # irrelevant here since a SHORT bias becomes a long put, not a short
    # sale. Override it so bearish setups still surface as put candidates,
    # without touching the real ScreenerConfig used anywhere equity-facing.
    screener = dataclasses.replace(load_screener_config(), allow_short=True)

    # Reuse this same calendar_client afterward for DirectionalOptionsAgent's
    # earnings-blackout filter instead of constructing a second instance.
    calendar_client = CalendarClient(finnhub_api_key=FINNHUB_API_KEY)
    discovered = discover_extra_tickers(base_tickers, discovery_config, FINNHUB_API_KEY, calendar_client=calendar_client)
    tickers = base_tickers + discovered

    print(f"\n[1/4] Fetching market data for {len(tickers)} tickers...")
    market_client = MarketDataClient()
    snapshots = await market_client.get_snapshots(tickers)

    market_in_uptrend = check_market_regime()
    print(f"[regime] market_in_uptrend={market_in_uptrend}")

    print("\n[2/4] Screening for swing setups...")
    head_agent = HeadAgent(account_config=account, screener_config=screener)
    swing_plans_list = head_agent.build_watchlist(
        snapshots, market_in_uptrend=market_in_uptrend, limit=len(snapshots)
    )
    swing_plans: dict[str, TradePlan] = {p.ticker: p for p in swing_plans_list}
    print(f"  {len(swing_plans)} of {len(snapshots)} ticker(s) have a swing setup.")

    print("\n[3/4] Fetching options chains and evaluating directional plays...")
    options_client = OptionsDataClient()
    chains = {}
    for s in snapshots:
        chain = await options_client.get_chain(
            s.ticker, directional_options_config.min_dte, directional_options_config.max_dte
        )
        chains[s.ticker] = chain

    directional_agent = DirectionalOptionsAgent(
        account_config=account,
        directional_options_config=directional_options_config,
        calendar_client=calendar_client,
        block_through_earnings=directional_options_config.block_through_earnings,
    )
    directional_plans = {
        p.ticker: p
        for p in directional_agent.build_directional_plans(chains, swing_plans)
    }

    print("\n[4/4] Assembling report rows...")
    rows: list[DiscoveryEvalRow] = []
    for s in snapshots:
        swing_plan = swing_plans.get(s.ticker)
        chain = chains.get(s.ticker, [])
        options_plan = directional_plans.get(s.ticker)
        # Chain-quality only -- independent of whether a swing bias exists to
        # act on, so a ticker with no swing setup but a perfectly liquid chain
        # isn't mislabeled "too illiquid" (options_plan is None either way).
        liquidity_pass = bool(filter_liquidity(
            chain, directional_options_config.min_open_interest, directional_options_config.max_bid_ask_spread_percent
        ))

        row = DiscoveryEvalRow(
            ticker=s.ticker,
            swing_bias=swing_plan.bias.value if swing_plan else None,
            swing_score=swing_plan.setup_score if swing_plan else None,
            entry=swing_plan.entry_trigger if swing_plan else None,
            stop=swing_plan.stop_loss if swing_plan else None,
            target_1=swing_plan.target_1 if swing_plan else None,
            has_options_chain=bool(chain),
            liquidity_pass=liquidity_pass,
            option_type=options_plan.option_type if options_plan else None,
            strike=options_plan.strike if options_plan else None,
            expiration=options_plan.expiration if options_plan else None,
            contracts=options_plan.contracts if options_plan else None,
            premium_estimate=options_plan.premium_estimate if options_plan else None,
            delta=options_plan.approx_delta if options_plan else None,
            reason=options_plan.reason if options_plan else (swing_plan.reason if swing_plan else ""),
        )
        rows.append(row)
        if options_plan and options_plan.contracts >= 1:
            plan_status = "yes"
        elif options_plan:
            plan_status = "hypothetical (over budget)"
        else:
            plan_status = "no"
        print(f"  {s.ticker:6s}  swing={row.swing_bias or '-':5s}  options_plan={plan_status}")

    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Discovery + Dual Evaluation (advisory only, no orders placed)")
    parser.add_argument(
        "--tickers", type=str, default=DEFAULT_TICKERS,
        help="Comma-separated base ticker symbols to evaluate alongside discovered candidates",
    )
    args = parser.parse_args()
    base_tickers = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]

    print("=" * 80)
    print("DISCOVERY + DUAL EVALUATION  [advisory only — no orders placed]")
    print("=" * 80)

    rows = asyncio.run(evaluate(base_tickers))

    output_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "output")
    md_path, csv_path = save_discovery_report(rows, output_dir)
    print(f"\nReport saved:")
    print(f"  Markdown : {md_path}")
    print(f"  CSV      : {csv_path}")


if __name__ == "__main__":
    main()
