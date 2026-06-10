"""
Main Orchestration Script for Swing Trade Signal Engine.

This script ties together the Robinhood MCP client and the HeadAgent signal engine:
1. Connects to the Robinhood MCP Server.
2. Fetches real-time market snapshots for target tickers.
3. Runs the HeadAgent signal generator to screen and score trade plans.
4. Automatically executes orders on the Robinhood Agentic Trading account for approved plans.
"""

from __future__ import annotations

import anyio
import argparse
import asyncio
import os
import sys

# Add path so imports work relative to src
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from agents.head_agent import HeadAgent, AccountConfig, ScreenerConfig
from data.robinhood_mcp_client import RobinhoodMCPClient


import dataclasses

async def run_trading_flow(tickers: list[str], macro_context: str, force_shares: int | None = None) -> None:
    """Run the end-to-end signal engine and execution flow."""
    print("=" * 80)
    print("STARTING SWING TRADE SIGNAL ENGINE (AUTOMATED RUN)")
    print(f"Target Tickers: {tickers}")
    print(f"Macro Context: {macro_context}")
    if force_shares is not None:
        print(f"Forced Position Size: {force_shares} shares (Testing Mode)")
    print("=" * 80)

    # Initialize and connect the Robinhood MCP client
    async with RobinhoodMCPClient() as client:
        # Fetch actual available buying power dynamically from your Robinhood account
        buying_power = await client.get_buying_power()
        print(f"Discovered actual buying power from portfolio: ${buying_power:.2f}")

        # Initialize HeadAgent (orchestrator with risk limits)
        agent = HeadAgent(
            account_config=AccountConfig(
                account_balance=buying_power,
                max_risk_percent=0.02,     # 2% risk per trade (e.g. $5 risk for a $250 account)
                max_open_trades=2
            ),
            screener_config=ScreenerConfig(
                min_atr_percent=3.0,       # Widen to 3.0% to capture stocks like Ford/F
                max_atr_percent=6.5,       # Widen to 6.5% to capture stocks like SOFI/PLTR
                min_average_volume=500_000,
                min_reward_to_risk=1.5
            )
        )

        # 1. Fetch real-time market snapshots from Robinhood MCP Server
        print(f"\n[Step 1/3] Fetching market snapshots for {len(tickers)} tickers...")
        snapshots = await client.get_snapshots(tickers)
        
        print(f"\nFetched {len(snapshots)} snapshots:")
        for snap in snapshots:
            print(f" - {snap.ticker}: Price=${snap.current_price:.2f}, Avg Vol={snap.average_volume:,}, ATR%={snap.atr_percent}%")

        # 2. Feed snapshots to HeadAgent to build trade plans
        print("\n[Step 2/3] Running Technical Screener & Position Sizing...")
        watchlist = agent.build_watchlist(snapshots, macro_context=macro_context)

        if not watchlist:
            print("\nNo setups passed the screener and risk management criteria. No trades executed.")
            return

        # Override shares if force_shares is provided
        if force_shares is not None:
            watchlist = [dataclasses.replace(plan, shares=force_shares) for plan in watchlist]

        print(f"\nFound {len(watchlist)} trade plans that passed all criteria:")
        for plan in watchlist:
            print(f" + Ticker: {plan.ticker} | Bias: {plan.bias.value.upper()} | Score: {plan.setup_score}/100")
            print(f"   Entry trigger: ${plan.entry_trigger:.2f} | Stop loss: ${plan.stop_loss:.2f}")
            print(f"   Targets: T1=${plan.target_1:.2f}, T2=${plan.target_2 if plan.target_2 else 'N/A'}")
            print(f"   Position: {plan.shares} shares (Risking ${plan.shares * plan.risk_per_share:.2f})")
            print(f"   Reason: {plan.reason}")

        # 3. Automatically execute orders via MCP client
        print("\n[Step 3/3] Executing automated trades on Robinhood...")
        for plan in watchlist:
            print("-" * 50)
            try:
                execution_result = await client.execute_trade(plan)
                if execution_result.get("status") == "success":
                    print(f"SUCCESS: Automated order placed for {plan.ticker} ({plan.shares} shares).")
                else:
                    print(f"FAILED: Order execution failed for {plan.ticker}: {execution_result.get('error')}")
            except Exception as e:
                print(f"CRITICAL ERROR: Exception during execution for {plan.ticker}: {e}")
            print("-" * 50)


def main() -> None:
    """Parse arguments and start the async event loop."""
    parser = argparse.ArgumentParser(description="Swing Trade Signal & Execution Engine")
    parser.add_argument(
        "--tickers",
        type=str,
        default="SMCI,USO,AAPL,MSFT,TSLA",
        help="Comma-separated list of ticker symbols to screen and trade"
    )
    parser.add_argument(
        "--macro",
        type=str,
        default="war_escalation",
        help="Macro event override (e.g. war_escalation, risk_off, risk_on, recession)"
    )
    parser.add_argument(
        "--force-shares",
        type=int,
        default=None,
        help="Force a specific number of shares (override risk sizing, e.g. 1 for testing)"
    )
    
    args = parser.parse_args()
    ticker_list = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]

    try:
        asyncio.run(run_trading_flow(ticker_list, args.macro, args.force_shares))
    except KeyboardInterrupt:
        print("\nEngine execution interrupted by user.")
    except Exception as e:
        print(f"\nEngine execution failed: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
