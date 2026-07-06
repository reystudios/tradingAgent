"""
Swing Trade Signal Engine — Main Entry Point

Modes:
  --dry-run (default)  Pull data from Yahoo Finance, generate trade plans, save report.
                       No brokerage connection required.
  --live               Connect to Robinhood via MCP, fetch live quotes, execute orders.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import os
import sys

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from agents.head_agent import HeadAgent, regime_blocks_longs
from config import (
    FINNHUB_API_KEY,
    ROBINHOOD_MCP_URL,
    load_account_config,
    load_discovery_config,
    load_screener_config,
)
from reports.generate_watchlist import save_watchlist


def _check_market_regime() -> bool | None:
    """
    Whether SPY itself is in an uptrend right now — see
    indicators.calculations.is_market_in_uptrend. Returns None (unknown, never
    blocks anything) if the SPY fetch itself fails, so a transient network/API
    hiccup on this one independent check can't take down the whole scan.
    """
    import yfinance as yf

    from indicators.calculations import is_market_in_uptrend

    try:
        spy_df = yf.Ticker("SPY").history(period="1y")
        if spy_df.empty:
            return None
        return is_market_in_uptrend(spy_df)
    except Exception as e:
        print(f"[regime] Could not fetch SPY for market-regime check: {e}")
        return None


def _format_regime_status(market_in_uptrend: bool | None, use_regime_filter: bool) -> str:
    """
    Human-readable regime line that's honest about whether this is actually
    gating anything — printing "SPY NOT in an uptrend" with no qualifier would
    read as active risk management even when use_regime_filter is off (the
    default) and nothing is actually being blocked.
    """
    if market_in_uptrend is None:
        state = "unknown (SPY fetch failed)"
    elif market_in_uptrend:
        state = "SPY in an uptrend"
    else:
        state = "SPY NOT in an uptrend"

    is_actually_blocking = regime_blocks_longs(use_regime_filter, market_in_uptrend)
    if is_actually_blocking:
        gate_note = "blocking new longs"
    elif use_regime_filter:
        gate_note = "not blocking — market is up" if market_in_uptrend else "not blocking — regime unknown"
    else:
        gate_note = "informational only, filter is OFF"
    return f"Market regime   : {state} ({gate_note})"


def _discover_extra_tickers(base_tickers: list[str]) -> list[str]:
    """Fresh, ephemeral candidate tickers for today only — see data/ticker_discovery.py."""
    from data.calendar_client import CalendarClient
    from data.ticker_discovery import TickerDiscoveryClient

    discovery_config = load_discovery_config()
    calendar_client = CalendarClient(finnhub_api_key=FINNHUB_API_KEY)
    discovery_client = TickerDiscoveryClient(
        calendar_client=calendar_client,
        min_price=discovery_config.min_price,
        max_price=discovery_config.max_price,
        min_volume=discovery_config.min_volume,
    )
    discovered = discovery_client.discover(
        exclude=set(base_tickers), max_total=discovery_config.max_tickers
    )
    if discovered:
        print(f"[discover] Found {len(discovered)} additional candidate(s) today: {discovered}")
    else:
        print("[discover] No new candidates found today.")
    return discovered


async def run_dry(tickers: list[str], macro_context: str, force_shares: int | None) -> None:
    from data.market_data_client import MarketDataClient

    print("=" * 80)
    print("SWING TRADE SIGNAL ENGINE  [DRY-RUN — no brokerage connection]")
    print(f"Tickers : {tickers}")
    print(f"Macro   : {macro_context}")
    print("=" * 80)

    account = load_account_config()
    screener = load_screener_config()
    print(f"\nAccount balance : ${account.account_balance:.2f}")
    print(f"Max risk/trade  : ${account.max_dollar_risk:.2f}  ({account.max_risk_percent*100:.0f}%)")

    client = MarketDataClient()
    print(f"\n[1/3] Fetching market data for {len(tickers)} tickers...")
    snapshots = await client.get_snapshots(tickers)

    print(f"\nSnapshots received ({len(snapshots)}):")
    for s in snapshots:
        print(f"  {s.ticker:6s}  price=${s.current_price:.2f}  ATR%={s.atr_percent:.2f}  avgVol={s.average_volume:,}")

    market_in_uptrend = _check_market_regime()
    print(_format_regime_status(market_in_uptrend, screener.use_regime_filter))

    print("\n[2/3] Screening and scoring setups...")
    agent = HeadAgent(account_config=account, screener_config=screener)
    watchlist = agent.build_watchlist(snapshots, macro_context=macro_context, market_in_uptrend=market_in_uptrend)

    if not watchlist:
        print("\nNo setups passed the screener. Try widening ATR% range or adding more tickers.")
        return

    if force_shares is not None:
        watchlist = [dataclasses.replace(p, shares=force_shares) for p in watchlist]

    print(f"\nFound {len(watchlist)} qualifying setup(s):")
    for p in watchlist:
        t2 = f"${p.target_2:.2f}" if p.target_2 else "N/A"
        print(f"\n  {'='*60}")
        print(f"  {p.ticker}  |  {p.bias.value.upper()}  |  Score: {p.setup_score}/100")
        print(f"  Entry: ${p.entry_trigger:.2f}  Stop: ${p.stop_loss:.2f}  T1: ${p.target_1:.2f}  T2: {t2}")
        print(f"  {p.shares} shares  |  Risk/share: ${p.risk_per_share:.2f}  |  R:R {p.reward_to_risk_target_1}R")
        print(f"  {p.reason}")

    print("\n[3/3] Saving watchlist report...")
    output_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "output")
    md_path, csv_path = save_watchlist(watchlist, macro_context, output_dir)
    print(f"  Markdown : {md_path}")
    print(f"  CSV      : {csv_path}")
    print("\nDone. Review the output files before placing any trades.")


async def run_live(tickers: list[str], macro_context: str, force_shares: int | None) -> None:
    from data.robinhood_mcp_client import RobinhoodMCPClient
    from execution.order_gateway import OrderGateway

    print("=" * 80)
    print("SWING TRADE SIGNAL ENGINE  [LIVE — connecting to Robinhood]")
    print(f"Tickers : {tickers}")
    print(f"Macro   : {macro_context}")
    print("=" * 80)

    account = load_account_config()
    screener = load_screener_config()

    async with RobinhoodMCPClient(server_url=ROBINHOOD_MCP_URL) as client:
        buying_power = await client.get_buying_power()
        print(f"\nLive buying power: ${buying_power:.2f}")
        account = dataclasses.replace(account, account_balance=buying_power)

        print("\n[1/4] Checking for existing positions/pending orders (duplicate-entry guard)...")
        import json as _json

        positions_res = await client.call_tool(
            "get_equity_positions", {"account_number": client.account_number}
        )
        positions_data = _json.loads(positions_res.content[0].text)
        held_tickers = {
            pos.get("symbol")
            for pos in positions_data.get("data", {}).get("positions", [])
            if float(pos.get("quantity") or 0.0) > 0
        }

        orders_res = await client.call_tool(
            "get_equity_orders", {"account_number": client.account_number}
        )
        orders_data = _json.loads(orders_res.content[0].text)
        open_order_tickers = {
            order.get("symbol")
            for order in orders_data.get("data", {}).get("orders", [])
            if order.get("state") not in ["filled", "cancelled", "rejected", "failed", "partially_filled_cancelled"]
        }

        already_exposed = (held_tickers | open_order_tickers) & set(tickers)
        eligible_tickers = [t for t in tickers if t not in already_exposed]
        if already_exposed:
            print(f"  Skipping (already held or pending order): {sorted(already_exposed)}")
        if not eligible_tickers:
            print("\nNo tickers eligible for new entries — all candidates already held or pending. No trades placed.")
            return

        print(f"\n[2/4] Fetching live quotes for {len(eligible_tickers)} eligible tickers...")
        snapshots = await client.get_snapshots(eligible_tickers)

        print(f"\nSnapshots received ({len(snapshots)}):")
        for s in snapshots:
            print(f"  {s.ticker:6s}  price=${s.current_price:.2f}  ATR%={s.atr_percent:.2f}  avgVol={s.average_volume:,}")

        market_in_uptrend = _check_market_regime()
        print(_format_regime_status(market_in_uptrend, screener.use_regime_filter))

        print("\n[3/4] Screening and scoring setups...")
        agent = HeadAgent(account_config=account, screener_config=screener)
        watchlist = agent.build_watchlist(snapshots, macro_context=macro_context, market_in_uptrend=market_in_uptrend)

        if not watchlist:
            print("\nNo setups passed the screener. No trades placed.")
            return

        if force_shares is not None:
            watchlist = [dataclasses.replace(p, shares=force_shares) for p in watchlist]

        print(f"\nFound {len(watchlist)} qualifying setup(s):")
        for p in watchlist:
            print(f"  {p.ticker}  {p.bias.value.upper()}  entry=${p.entry_trigger:.2f}  stop=${p.stop_loss:.2f}  {p.shares}sh  score={p.setup_score}")

        gateway = OrderGateway(client)
        print(f"\n[4/4] Executing orders on Robinhood (mode={gateway.mode.value})...")
        for p in watchlist:
            print(f"\n  Placing {p.bias.value.upper()} order: {p.shares}x {p.ticker} @ ${p.entry_trigger:.2f}...")
            try:
                result = await gateway.place_equity_order(p)
                if result.get("status") == "success":
                    print(f"  SUCCESS: Order placed for {p.ticker}.")
                elif result.get("status") == "dry_run":
                    print(f"  DRY-RUN: No live order sent for {p.ticker}.")
                else:
                    print(f"  FAILED : {result.get('error')}")
            except Exception as e:
                print(f"  ERROR  : {e}")

        output_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "output")
        md_path, csv_path = save_watchlist(watchlist, macro_context, output_dir)
        print(f"\nReport saved → {md_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Swing Trade Signal & Execution Engine")
    parser.add_argument(
        "--tickers", type=str,
        default="F,SOFI,AAL,CCL,T,VZ,PYPL,LYFT,RIVN,KGC,DKNG,SIRI,NIO",
        help="Comma-separated ticker symbols (default: cheap/liquid names sized for small accounts)",
    )
    parser.add_argument("--macro", type=str, default="risk_off",
                        help="Macro context: risk_off, risk_on, war_escalation, recession, ai_bubble_pressure")
    parser.add_argument("--live", action="store_true",
                        help="Connect to Robinhood and execute trades (default: dry-run)")
    parser.add_argument("--force-shares", type=int, default=None,
                        help="Override position sizing (e.g. 1 for safe testing)")
    parser.add_argument(
        "--discover", action="store_true",
        help=(
            "Add fresh, ephemeral daily-discovered tickers (Yahoo movers, a filtered "
            "liquid/price screen, and Finnhub earnings-soon) on top of --tickers. "
            "Nothing discovered is persisted — recomputed from scratch every run."
        ),
    )
    args = parser.parse_args()

    tickers = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]

    if args.discover:
        tickers = tickers + _discover_extra_tickers(tickers)

    try:
        if args.live:
            asyncio.run(run_live(tickers, args.macro, args.force_shares))
        else:
            asyncio.run(run_dry(tickers, args.macro, args.force_shares))
    except KeyboardInterrupt:
        print("\nInterrupted.")
    except Exception as e:
        print(f"\nError: {e}", file=sys.stderr)
        raise


if __name__ == "__main__":
    main()
