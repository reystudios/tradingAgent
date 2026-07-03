"""
Options Wheel Strategy CLI — cash-secured-put -> covered-call wheel.

Modes:
  --dry-run (default)  Pull chain data from yfinance (via OptionsDataClient), generate
                       trade plans, save a report. No brokerage connection required,
                       matching main.py's dry-run convention.
  --live               Connect to Robinhood via MCP to fetch positions and place orders
                       (strike/expiry selection still sourced from OptionsDataClient;
                       see options_data_client.py module docstring for why).

Spawnable by scheduler.dispatch — see scheduler/slots.yaml.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.head_agent import AccountConfig
from agents.options_agent import OptionsAgent
from config import (
    FINNHUB_API_KEY,
    FRED_API_KEY,
    BLOCK_OPTIONS_THROUGH_EARNINGS,
    load_account_config,
    load_options_config,
)
from data.calendar_client import CalendarClient
from data.options_data_client import OptionsDataClient
from execution.order_gateway import OrderGateway


async def _build_chains(data_client: OptionsDataClient, tickers: list[str], dte_min: int, dte_max: int) -> dict:
    chains = {}
    for ticker in tickers:
        chains[ticker] = await data_client.get_chain(ticker, dte_min, dte_max)
    return chains


async def run_dry(tickers: list[str], phase: str) -> None:
    print("=" * 80)
    print(f"OPTIONS WHEEL STRATEGY  [DRY-RUN — no brokerage connection]  phase={phase}")
    print(f"Tickers : {tickers}")
    print("=" * 80)

    account = load_account_config()
    options_config = load_options_config()
    calendar_client = CalendarClient(finnhub_api_key=FINNHUB_API_KEY, fred_api_key=FRED_API_KEY)
    agent = OptionsAgent(
        account_config=account,
        options_config=options_config,
        calendar_client=calendar_client,
        block_through_earnings=BLOCK_OPTIONS_THROUGH_EARNINGS,
    )

    data_client = OptionsDataClient()
    print(f"\n[1/2] Fetching option chains for {len(tickers)} tickers (DTE {options_config.min_dte}-{options_config.max_dte})...")
    chains = await _build_chains(data_client, tickers, options_config.min_dte, options_config.max_dte)

    print("\n[2/2] Screening and scoring wheel setups...")
    if phase == "csp":
        # Dry-run has no known live positions, so nothing is excluded as "already held".
        plans = agent.build_csp_plans(chains, held_equity_tickers=set())
    else:
        print("No known positions in dry-run mode — covered-call phase needs live position data. Skipping.")
        plans = []

    if not plans:
        print("\nNo setups passed the wheel screener.")
        return

    print(f"\nFound {len(plans)} qualifying wheel plan(s):")
    for p in plans:
        print(f"\n  {'='*60}")
        print(f"  {p.ticker}  |  {p.option_type.upper()} {p.action}  |  Strike: ${p.strike}  Exp: {p.expiration}")
        print(f"  {p.contracts} contract(s)  |  Limit: ${p.limit_price:.2f}  |  ~delta: {p.approx_delta}  |  {p.days_to_expiration} DTE")
        print(f"  Est. premium: ${p.premium_collected_estimate:.2f}  |  {p.max_risk_note}")
        print(f"  {p.reason}")

    print("\nDone. Review plans above before placing any trades (--live).")


async def run_live(tickers: list[str], phase: str) -> None:
    from data.robinhood_mcp_client import RobinhoodMCPClient
    from config import ROBINHOOD_MCP_URL

    print("=" * 80)
    print(f"OPTIONS WHEEL STRATEGY  [LIVE — connecting to Robinhood]  phase={phase}")
    print(f"Tickers : {tickers}")
    print("=" * 80)

    account = load_account_config()
    options_config = load_options_config()
    calendar_client = CalendarClient(finnhub_api_key=FINNHUB_API_KEY, fred_api_key=FRED_API_KEY)
    agent = OptionsAgent(
        account_config=account,
        options_config=options_config,
        calendar_client=calendar_client,
        block_through_earnings=BLOCK_OPTIONS_THROUGH_EARNINGS,
    )
    data_client = OptionsDataClient()

    async with RobinhoodMCPClient(server_url=ROBINHOOD_MCP_URL) as client:
        if not client.account_number:
            print("CRITICAL ERROR: No active agentic account found.")
            return

        buying_power = await client.get_buying_power()
        account = AccountConfig(
            account_balance=buying_power,
            max_risk_percent=account.max_risk_percent,
            max_open_trades=account.max_open_trades,
            max_position_percent=account.max_position_percent,
        )
        agent.account_config = account

        print("\n[1/4] Fetching equity positions (for held-shares / CSP-exclusion check)...")
        equity_positions_raw = await client.call_tool(
            "get_equity_positions", {"account_number": client.account_number}
        )
        import json as _json
        equity_data = _json.loads(equity_positions_raw.content[0].text)
        equity_positions = {}
        held_equity_tickers = set()
        for pos in equity_data.get("data", {}).get("positions", []):
            symbol = pos.get("symbol")
            qty = float(pos.get("quantity") or 0.0)
            if symbol and qty > 0:
                equity_positions[symbol] = {
                    "total_shares": qty,
                    "avg_price": float(pos.get("average_buy_price") or 0.0),
                }
                if qty >= 100:
                    held_equity_tickers.add(symbol)

        print("\n[2/4] Fetching existing option positions (duplicate-position guard)...")
        option_positions_raw = await client.get_option_positions()
        existing_option_tickers = set()
        for pos in option_positions_raw:
            symbol = pos.get("chain_symbol") or pos.get("symbol") or pos.get("underlying_symbol")
            if symbol:
                existing_option_tickers.add(symbol)
        if existing_option_tickers:
            print(f"  Existing option exposure (skipping these): {sorted(existing_option_tickers)}")

        print(f"\n[3/4] Fetching option chains for {len(tickers)} tickers (DTE {options_config.min_dte}-{options_config.max_dte})...")
        chains = await _build_chains(data_client, tickers, options_config.min_dte, options_config.max_dte)

        print("\n[4/4] Screening and scoring wheel setups...")
        if phase == "csp":
            plans = agent.build_csp_plans(
                chains,
                held_equity_tickers=held_equity_tickers,
                existing_option_tickers=existing_option_tickers,
                existing_open_position_count=len(existing_option_tickers),
            )
        else:
            plans = agent.build_cc_plans(
                chains,
                positions={t: p for t, p in equity_positions.items() if t in tickers},
                existing_option_tickers=existing_option_tickers,
                existing_open_position_count=len(existing_option_tickers),
            )

        if not plans:
            print("\nNo setups passed the wheel screener. No trades placed.")
            return

        print(f"\nFound {len(plans)} qualifying wheel plan(s):")
        for p in plans:
            print(f"  {p.ticker}  {p.option_type.upper()} {p.action}  strike=${p.strike}  exp={p.expiration}  {p.contracts}x  delta~{p.approx_delta}")

        gateway = OrderGateway(client)
        print(f"\nExecuting orders (mode={gateway.mode.value})...")
        for p in plans:
            print(f"\n  Placing {p.action.upper()}: {p.contracts}x {p.ticker} {p.expiration} ${p.strike} {p.option_type}...")
            try:
                result = await gateway.place_option_order(p)
                if result.get("status") == "success":
                    print(f"  SUCCESS: Order placed for {p.ticker}.")
                elif result.get("status") == "dry_run":
                    print(f"  DRY-RUN: No live order sent for {p.ticker}.")
                else:
                    print(f"  FAILED : {result.get('error')}")
            except Exception as e:
                print(f"  ERROR  : {e}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Options Wheel Strategy (CSP -> CC)")
    parser.add_argument("--tickers", type=str, default="F,SOFI,AAL",
                        help="Comma-separated ticker symbols")
    parser.add_argument("--phase", type=str, choices=["csp", "cc"], default="csp",
                        help="Wheel phase: csp (cash-secured put entries) or cc (covered call exits)")
    parser.add_argument("--live", action="store_true",
                        help="Connect to Robinhood and execute trades (default: dry-run)")
    args = parser.parse_args()

    tickers = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]

    try:
        if args.live:
            asyncio.run(run_live(tickers, args.phase))
        else:
            asyncio.run(run_dry(tickers, args.phase))
    except KeyboardInterrupt:
        print("\nInterrupted.")
    except Exception as e:
        print(f"\nError: {e}", file=sys.stderr)
        raise


if __name__ == "__main__":
    main()
