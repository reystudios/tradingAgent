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
import datetime
import os
import sys

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from agents.head_agent import HeadAgent, TradeBias, TradePlan, regime_blocks_longs
from config import (
    FINNHUB_API_KEY,
    PAPER_PORTFOLIO_PATH,
    PAPER_POSITIONS_STATE_PATH,
    PAPER_STARTING_BALANCE,
    ROBINHOOD_MCP_URL,
    AccountMode,
    get_account_mode,
    load_account_config,
    load_discovery_config,
    load_screener_config,
)
from data.market_regime import check_market_regime
from execution.position_state import (
    MAX_PENDING_ENTRY_DAYS,
    clear_pending_removal,
    confirm_fill,
    decide_exit,
    load_positions,
    mark_pending_removal,
    record_position,
    remove_position,
)
from reports.generate_watchlist import save_watchlist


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
    from data.ticker_discovery import discover_extra_tickers

    return discover_extra_tickers(base_tickers, load_discovery_config(), FINNHUB_API_KEY)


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

    market_in_uptrend = check_market_regime()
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


def _trading_days_since(opened_date: str) -> int:
    """
    Business days elapsed since opened_date (0 = same day, 1 = next business
    day, ...). Approximates backtest/fills.py's trading-day counting without a
    market-holiday calendar -- good enough for the exit-timing rules this
    mirrors (MAX_HOLDING_DAYS/MAX_PENDING_ENTRY_DAYS are themselves approximate
    trading-day windows, not to-the-day precise).
    """
    import pandas as pd

    start = pd.Timestamp(opened_date).normalize()
    today = pd.Timestamp.now().normalize()
    if today <= start:
        return 0
    return len(pd.bdate_range(start, today)) - 1


async def _cancel_resting_order(client, order_id: str) -> bool:
    """
    Best-effort cancel -- never raises, so one flaky API call can't abort the
    whole management step (or, propagated further, the whole scheduled run).
    Gated on TRADING_MODE like every other order-affecting call in this
    codebase (mirrors synthetic_wheel.py's existing `if dry_run: print(...)
    else: real cancel` pattern) -- cancel_equity_order is a real API call that
    OrderGateway's dry-run gate doesn't cover, since only place_equity_order/
    place_option_order route through it.
    """
    from execution.order_gateway import TradingMode, get_trading_mode

    if get_trading_mode() is TradingMode.DRY_RUN:
        print(f"    [DRY-RUN] Would cancel order {order_id}.")
        return True

    try:
        result = await client.call_tool(
            "cancel_equity_order", {"account_number": client.account_number, "order_id": order_id}
        )
        text_response = result.content[0].text
        # No documented success schema for this tool's response, so this
        # mirrors execute_trade()'s existing fallback heuristic (error/detail
        # text markers) rather than assuming any non-exception response means
        # the cancel actually succeeded -- a "can't cancel, already filled"
        # rejection is a normal (non-exception) response, not a transport
        # error, and must not be treated the same as a real cancel.
        if "API error" in text_response or '"detail"' in text_response or '"error"' in text_response:
            print(f"    Cancel FAILED for order {order_id}: {text_response}")
            return False
        return True
    except Exception as e:
        print(f"    Cancel FAILED for order {order_id}: {e}")
        return False


def _build_exit_plan(
    ticker: str, bias: TradeBias, entry_trigger: float, shares: int, exit_reason: str, current_price: float
) -> TradePlan:
    """
    Shared by _manage_open_positions (real) and _manage_paper_positions
    (paper) -- both need a TradePlan purely as an order-placement DTO for an
    automated exit, where the risk-sizing fields (stop_loss/target_1/etc.)
    are meaningless zeros since the position was already sized at entry.
    """
    return TradePlan(
        ticker=ticker, bias=bias, entry_trigger=entry_trigger, stop_loss=0.0,
        target_1=0.0, target_2=None, shares=shares, max_dollar_risk=0.0,
        risk_per_share=0.0, reward_to_risk_target_1=0.0, setup_score=100.0,
        reason=f"Automated {exit_reason} exit for {ticker} at ${current_price:.2f}.",
        invalidation="",
    )


async def _manage_open_positions(client, gateway, positions_data: dict, orders_data: dict) -> None:
    """
    Exit management for positions this system previously opened and recorded
    (execution/position_state.py). Cross-checks tracked state against
    already-fetched positions_data/orders_data (the duplicate-entry guard's
    fetch, reused here -- no refetch) rather than re-querying Robinhood.
    """
    positions = load_positions()
    if not positions:
        return

    quantity_by_ticker = {
        pos.get("symbol"): float(pos.get("quantity") or 0.0)
        for pos in positions_data.get("data", {}).get("positions", [])
    }
    held_tickers = {ticker for ticker, qty in quantity_by_ticker.items() if qty > 0}
    open_orders_by_ticker = {
        order.get("symbol"): order
        for order in orders_data.get("data", {}).get("orders", [])
        if order.get("state") not in ["filled", "cancelled", "rejected", "failed", "partially_filled_cancelled"]
    }
    # Narrowed to sell orders specifically -- used below to avoid placing a
    # duplicate exit while a previously-placed exit sell is still resting.
    # (open_orders_by_ticker itself stays unfiltered by side for the pending-
    # entry staleness check just below, which only ever applies to not-yet-
    # held tickers where an open order is virtually always the entry buy.)
    open_sell_orders_by_ticker = {
        ticker: order for ticker, order in open_orders_by_ticker.items() if order.get("side") == "sell"
    }

    today = datetime.date.today().isoformat()
    tickers_needing_exit_check = []
    for ticker, state in list(positions.items()):
        try:
            if ticker in held_tickers:
                confirm_fill(ticker, today)
                clear_pending_removal(ticker)
                tickers_needing_exit_check.append(ticker)
                continue

            if ticker in open_orders_by_ticker:
                clear_pending_removal(ticker)
                holding_days = _trading_days_since(state.opened_date)
                if holding_days >= MAX_PENDING_ENTRY_DAYS:
                    order_id = open_orders_by_ticker[ticker].get("id") or state.order_id
                    print(f"  {ticker}: pending entry stale ({holding_days}d) — cancelling order {order_id}.")
                    if await _cancel_resting_order(client, order_id):
                        remove_position(ticker)
                continue

            # Not held, not pending. This could mean the position was
            # manually closed OR that our own automated exit sell (placed on
            # a prior run) just filled -- either way, no sell attempt here.
            # A single absent observation isn't trusted alone (a transient
            # thin/empty get_equity_positions response would otherwise
            # permanently wipe tracking for a position that's still
            # genuinely held) -- only remove once this ticker has been
            # observed absent on two separate runs.
            if mark_pending_removal(ticker, today):
                print(f"  {ticker}: confirmed absent for a second consecutive run — clearing tracked state.")
                remove_position(ticker)
            else:
                print(f"  {ticker}: not held or pending this run (first observation) — will confirm next run before clearing.")
        except Exception as e:
            print(f"  {ticker}: ERROR during position management, skipping this ticker this run: {e}")

    if not tickers_needing_exit_check:
        return

    # Reload: confirm_fill() above may have updated fill_confirmed_date.
    positions = load_positions()
    snapshots = await client.get_snapshots(tickers_needing_exit_check)
    price_by_ticker = {s.ticker: s.current_price for s in snapshots}

    for ticker in tickers_needing_exit_check:
        try:
            state = positions[ticker]
            current_price = price_by_ticker.get(ticker)
            if current_price is None:
                print(f"  {ticker}: quote fetch failed — exit check skipped this run.")
                continue

            if ticker in open_sell_orders_by_ticker:
                # An exit sell from a prior run is still resting -- wait for
                # it to fill or genuinely disappear (get_equity_orders would
                # then no longer list it) rather than stacking a duplicate.
                print(f"  {ticker}: exit order already resting (order {open_sell_orders_by_ticker[ticker].get('id')}) — awaiting fill.")
                continue

            holding_days = _trading_days_since(state.fill_confirmed_date or state.opened_date)
            exit_reason = decide_exit(state, current_price, holding_days)
            if exit_reason is None:
                continue

            # Sell the actually-held quantity, not the originally-recorded entry
            # size -- a partial fill means these can differ.
            shares_to_sell = int(quantity_by_ticker.get(ticker, state.shares))
            if shares_to_sell <= 0:
                print(
                    f"  {ticker}: exit triggered ({exit_reason}) but held quantity "
                    f"({quantity_by_ticker.get(ticker, 0.0)}) is a fractional remainder below "
                    "1 whole share -- cannot place a whole-share exit order. Leaving tracked; "
                    "check manually."
                )
                continue

            print(f"  {ticker}: exit triggered ({exit_reason}) at ${current_price:.2f} — selling {shares_to_sell} shares.")

            # Closing a LONG position is a sell (TradeBias.SHORT, per
            # execute_trade's bias->side mapping); closing a SHORT position is a
            # buy-to-cover (TradeBias.LONG). Dormant branch today (no real SHORT
            # equity entries exist while ALLOW_SHORT_SELLING=false) but kept
            # correct rather than hardcoded to SHORT.
            exit_bias = TradeBias.SHORT if state.bias == TradeBias.LONG.value else TradeBias.LONG
            exit_price = round(current_price * 0.95, 2)
            exit_plan = _build_exit_plan(ticker, exit_bias, exit_price, shares_to_sell, exit_reason, current_price)
            result = await gateway.place_equity_order(exit_plan)
            status = result.get("status")
            if status in ("success", "dry_run"):
                # Accepted, not yet confirmed filled -- a GTC limit order can
                # sit unfilled (gap, halt, illiquidity). Tracking is left in
                # place; the position-management loop above will confirm the
                # ticker is genuinely no longer held (two consecutive absent
                # observations) once the sell actually fills, and clear it
                # then. Removing it here on mere acceptance would make an
                # unfilled sell permanently invisible to future stop/target/
                # time-stop checks.
                print(f"    Exit order placed (status={status}) — will confirm fully closed on a later run.")
            else:
                print(f"    FAILED to place exit order: {result.get('error')}")
        except Exception as e:
            print(f"  {ticker}: ERROR during exit check, skipping this ticker this run: {e}")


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

        print("\n[1/5] Checking for existing positions/pending orders (duplicate-entry guard)...")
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

        gateway = OrderGateway(client)

        print("\n[2/5] Managing tracked positions (automated stop/target/time-stop exits)...")
        await _manage_open_positions(client, gateway, positions_data, orders_data)

        already_exposed = (held_tickers | open_order_tickers) & set(tickers)
        eligible_tickers = [t for t in tickers if t not in already_exposed]
        if already_exposed:
            print(f"  Skipping (already held or pending order): {sorted(already_exposed)}")
        if not eligible_tickers:
            print("\nNo tickers eligible for new entries — all candidates already held or pending. No trades placed.")
            return

        print(f"\n[3/5] Fetching live quotes for {len(eligible_tickers)} eligible tickers...")
        snapshots = await client.get_snapshots(eligible_tickers)

        print(f"\nSnapshots received ({len(snapshots)}):")
        for s in snapshots:
            print(f"  {s.ticker:6s}  price=${s.current_price:.2f}  ATR%={s.atr_percent:.2f}  avgVol={s.average_volume:,}")

        market_in_uptrend = check_market_regime()
        print(_format_regime_status(market_in_uptrend, screener.use_regime_filter))

        print("\n[4/5] Screening and scoring setups...")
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

        print(f"\n[5/5] Executing orders on Robinhood (mode={gateway.mode.value})...")
        today = datetime.date.today().isoformat()
        for p in watchlist:
            print(f"\n  Placing {p.bias.value.upper()} order: {p.shares}x {p.ticker} @ ${p.entry_trigger:.2f}...")
            try:
                result = await gateway.place_equity_order(p)
            except Exception as e:
                print(f"  ERROR  : {e}")
                continue

            if result.get("status") == "success":
                print(f"  SUCCESS: Order placed for {p.ticker}.")
                # A real order now exists on Robinhood regardless of what happens
                # below -- a parsing failure here must never look like a
                # placement failure, since it would otherwise leave a real,
                # unmanaged position with no automated exit and no clear signal
                # that something needs manual attention.
                try:
                    order_id = _json.loads(result["response"])["data"]["order"]["id"]
                    record_position(p.ticker, p, order_id=order_id, opened_date=today)
                except Exception as e:
                    print(
                        f"  WARNING: Order for {p.ticker} placed successfully but its order id "
                        f"could not be parsed for tracking ({e}) -- this position will NOT get "
                        f"automated exit management. Check Robinhood and track it manually."
                    )
            elif result.get("status") == "dry_run":
                print(f"  DRY-RUN: No live order sent for {p.ticker}.")
            else:
                print(f"  FAILED : {result.get('error')}")

        output_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "output")
        md_path, csv_path = save_watchlist(watchlist, macro_context, output_dir)
        print(f"\nReport saved → {md_path}")


async def _manage_paper_positions(gateway, portfolio, price_by_ticker: dict) -> None:
    """
    Exit management for main.py's paper-mode positions. Paper fills are
    immediate, so there's no "pending vs. confirmed-held" distinction to track
    the way real orders need (PositionState.fill_confirmed_date is set at
    record time, right when the position is opened) -- a tracked ticker is
    either still in portfolio.positions (check for exit) or it isn't
    (state drift, e.g. the paper_portfolio.json file was edited by hand;
    clean up, no sell attempt).
    """
    positions = load_positions(PAPER_POSITIONS_STATE_PATH)
    if not positions:
        return

    for ticker, state in list(positions.items()):
        try:
            if ticker not in portfolio.positions:
                print(f"  {ticker}: no longer held in paper portfolio (state drift) — clearing tracked state.")
                remove_position(ticker, path=PAPER_POSITIONS_STATE_PATH)
                continue

            current_price = price_by_ticker.get(ticker)
            if current_price is None:
                print(f"  {ticker}: quote fetch failed — exit check skipped this run.")
                continue

            holding_days = _trading_days_since(state.fill_confirmed_date or state.opened_date)
            exit_reason = decide_exit(state, current_price, holding_days)
            if exit_reason is None:
                continue

            shares_to_sell = portfolio.positions[ticker].shares
            print(f"  {ticker}: exit triggered ({exit_reason}) at ${current_price:.2f} — selling {shares_to_sell} shares.")

            # Closing a LONG paper position is a sell; closing a SHORT would be
            # a buy-to-cover. Dormant branch in practice -- PaperPortfolio has
            # no short-selling model at all (fill_sell requires an existing
            # long position), matching ALLOW_SHORT_SELLING=false -- but kept
            # correct rather than hardcoded, mirroring _manage_open_positions.
            exit_bias = TradeBias.SHORT if state.bias == TradeBias.LONG.value else TradeBias.LONG
            # No marketable-limit discount needed -- unlike a real broker,
            # PaperPortfolio.fill_sell/fill_buy always fills exactly at
            # entry_trigger with no order-book/urgency concept, so the current
            # price itself is the fill price.
            exit_plan = _build_exit_plan(ticker, exit_bias, current_price, shares_to_sell, exit_reason, current_price)
            result = await gateway.place_equity_order(exit_plan)
            if result.get("status") == "paper_filled":
                print("    Exit order filled.")
                remove_position(ticker, path=PAPER_POSITIONS_STATE_PATH)
            else:
                print(f"    Exit REJECTED: {result.get('reason')}")
        except Exception as e:
            print(f"  {ticker}: ERROR during exit check, skipping this ticker this run: {e}")


async def run_paper(tickers: list[str], macro_context: str, force_shares: int | None) -> None:
    from data.robinhood_mcp_client import RobinhoodMCPClient
    from execution.paper_order_gateway import PaperOrderGateway
    from execution.paper_portfolio import load_portfolio

    print("=" * 80)
    print("SWING TRADE SIGNAL ENGINE  [PAPER — simulated portfolio, real quotes]")
    print(f"Tickers : {tickers}")
    print(f"Macro   : {macro_context}")
    print("=" * 80)

    portfolio = load_portfolio(PAPER_PORTFOLIO_PATH, PAPER_STARTING_BALANCE)
    account = dataclasses.replace(load_account_config(), account_balance=portfolio.cash)
    screener = load_screener_config()
    today = datetime.date.today().isoformat()
    print(f"\nPaper cash : ${portfolio.cash:.2f}  (starting balance ${portfolio.starting_balance:.2f})")

    async with RobinhoodMCPClient(server_url=ROBINHOOD_MCP_URL) as client:
        held_tickers = set(portfolio.positions.keys())
        eligible_tickers = [t for t in tickers if t not in held_tickers]
        if held_tickers & set(tickers):
            print(f"  Skipping (already held in paper portfolio): {sorted(held_tickers & set(tickers))}")

        quote_tickers = sorted(set(eligible_tickers) | held_tickers)
        if not quote_tickers:
            print("\nNo tickers to quote — nothing held and nothing eligible.")
            return

        print(f"\n[1/5] Fetching live quotes for {len(quote_tickers)} tickers...")
        snapshots = await client.get_snapshots(quote_tickers)

        print(f"\nSnapshots received ({len(snapshots)}):")
        for s in snapshots:
            print(f"  {s.ticker:6s}  price=${s.current_price:.2f}  ATR%={s.atr_percent:.2f}  avgVol={s.average_volume:,}")
        price_by_ticker = {s.ticker: s.current_price for s in snapshots}

        market_in_uptrend = check_market_regime()
        print(_format_regime_status(market_in_uptrend, screener.use_regime_filter))

        gateway = PaperOrderGateway(portfolio, PAPER_PORTFOLIO_PATH)

        print("\n[2/5] Managing tracked paper positions (automated stop/target/time-stop exits)...")
        await _manage_paper_positions(gateway, portfolio, price_by_ticker)

        # A ticker exited above is no longer in portfolio.positions -- but
        # held_tickers/eligible_tickers (computed before this step) are left
        # as-is: excluding it from re-entry this run is the conservative,
        # safe-direction outcome (mirrors the same tradeoff in run_live()).
        eligible_snapshots = [s for s in snapshots if s.ticker in eligible_tickers]
        watchlist = []
        if eligible_snapshots:
            print("\n[3/5] Screening and scoring setups...")
            agent = HeadAgent(account_config=account, screener_config=screener)
            watchlist = agent.build_watchlist(
                eligible_snapshots, macro_context=macro_context, market_in_uptrend=market_in_uptrend
            )

            if force_shares is not None:
                watchlist = [dataclasses.replace(p, shares=force_shares) for p in watchlist]

            if watchlist:
                print(f"\nFound {len(watchlist)} qualifying setup(s):")
                for p in watchlist:
                    print(f"  {p.ticker}  {p.bias.value.upper()}  entry=${p.entry_trigger:.2f}  stop=${p.stop_loss:.2f}  {p.shares}sh  score={p.setup_score}")
            else:
                print("\nNo setups passed the screener.")

        if watchlist:
            print("\n[4/5] Filling paper orders...")
            for p in watchlist:
                print(f"\n  Placing {p.bias.value.upper()} order: {p.shares}x {p.ticker} @ ${p.entry_trigger:.2f}...")
                result = await gateway.place_equity_order(p)
                if result.get("status") == "paper_filled":
                    print(f"  FILLED : {p.ticker}.")
                    record_position(
                        p.ticker, p, order_id="paper", opened_date=today,
                        fill_confirmed_date=today, path=PAPER_POSITIONS_STATE_PATH,
                    )
                else:
                    print(f"  REJECTED: {result.get('reason')}")

        print("\n[5/5] Mark-to-market summary")
        price_by_ticker = {s.ticker: s.current_price for s in snapshots}
        positions_value = sum(
            pos.shares * price_by_ticker.get(ticker, pos.avg_cost)
            for ticker, pos in portfolio.positions.items()
        )
        total_equity = portfolio.cash + positions_value
        print(f"  Cash=${portfolio.cash:.2f}  Realized P&L=${portfolio.realized_pnl:.2f}  Total equity=${total_equity:.2f}")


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
            if get_account_mode() is AccountMode.PAPER:
                asyncio.run(run_paper(tickers, args.macro, args.force_shares))
            else:
                asyncio.run(run_live(tickers, args.macro, args.force_shares))
        else:
            if get_account_mode() is AccountMode.PAPER:
                print(
                    "ACCOUNT_MODE=paper needs --live to open the quote connection; "
                    "falling back to offline dry-run."
                )
            asyncio.run(run_dry(tickers, args.macro, args.force_shares))
    except KeyboardInterrupt:
        print("\nInterrupted.")
    except Exception as e:
        print(f"\nError: {e}", file=sys.stderr)
        raise


if __name__ == "__main__":
    main()
