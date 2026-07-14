"""
Synthetic Equity Wheel Strategy (The Wheelbarrow Method)

This script implements a stock-only options wheel strategy for Robinhood accounts:
1. "Put" Phase: Places a GTC limit buy order at a discount for target tickers we don't hold.
2. "Call" Phase: Places a GTC limit sell order at a profit target for tickers we currently hold.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import os
import sys
import uuid
from typing import Dict, List, Optional

# Add path so imports work relative to src
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from agents.head_agent import TradePlan, TradeBias
from config import (
    PAPER_PORTFOLIO_PATH,
    PAPER_STARTING_BALANCE,
    PAPER_WHEEL_ORDERS_PATH,
    ROBINHOOD_MCP_URL,
    AccountMode,
    get_account_mode,
    load_account_config,
)
from data.robinhood_mcp_client import RobinhoodMCPClient
from execution.order_gateway import OrderGateway, TradingMode


async def run_wheel_strategy_paper(
    tickers: List[str],
    profit_target_percent: float,
    entry_discount_percent: float,
    stop_loss_percent: Optional[float],
    trend_filter: bool,
    max_allocation: Optional[float],
) -> None:
    """
    Paper-mode equivalent of run_wheel_strategy(). Shares the SAME simulated
    portfolio as main.py's run_paper() (one imaginary account, exactly like
    the real account is shared by every strategy) -- a position opened by the
    swing scanner shows up as held here too, and vice versa.

    PaperOrderGateway fills are immediate, so a real GTC resting order has no
    direct equivalent -- execution/paper_pending_orders.py substitutes a
    poll-based simulation: record a target price, then each run check whether
    the market has crossed it yet and fill immediately if so (see that
    module's docstring). Unlike the real version, there's no "quantity
    mismatch, cancel and replace" handling needed for the call phase: paper
    share counts only ever change through this same script's own two phases,
    so a pending sell order can never silently drift out of sync with the
    position it targets.
    """
    from execution.paper_order_gateway import PaperOrderGateway
    from execution.paper_pending_orders import load_pending_orders, record_pending_order, remove_pending_order
    from execution.paper_portfolio import load_portfolio

    print("=" * 80)
    print("SYNTHETIC EQUITY WHEEL STRATEGY  [PAPER — simulated portfolio, real quotes]")
    print(f"Target Tickers: {tickers}")
    print(f"Profit Target: {profit_target_percent}%")
    print(f"Entry Discount: {entry_discount_percent}%")
    print(f"Stop Loss: {stop_loss_percent}%" if stop_loss_percent is not None else "Stop Loss: Disabled")
    print(f"Trend Filter Safety Gate: {'Enabled' if trend_filter else 'Disabled'}")
    print("=" * 80)

    portfolio = load_portfolio(PAPER_PORTFOLIO_PATH, PAPER_STARTING_BALANCE)
    gateway = PaperOrderGateway(portfolio, PAPER_PORTFOLIO_PATH)
    pending = load_pending_orders(PAPER_WHEEL_ORDERS_PATH)
    print(f"\nPaper cash : ${portfolio.cash:.2f}")

    async with RobinhoodMCPClient(server_url=ROBINHOOD_MCP_URL) as client:
        held_tickers = set(portfolio.positions.keys())
        quote_tickers = sorted(set(tickers) | held_tickers | set(pending.keys()))
        if not quote_tickers:
            print("\nNo tickers to quote.")
            return

        print(f"\n[1/5] Fetching quotes for {len(quote_tickers)} tickers...")
        snapshots = await client.get_snapshots(quote_tickers)
        snapshot_by_ticker = {s.ticker: s for s in snapshots}

        print("\n[2/5] Evaluating stop-loss triggers...")
        if stop_loss_percent is not None:
            for ticker, pos in list(portfolio.positions.items()):
                snap = snapshot_by_ticker.get(ticker)
                if snap is None:
                    print(f" -> {ticker}: no quote available, stop-loss check skipped.")
                    continue
                stop_loss_price = round(pos.avg_cost * (1 - stop_loss_percent / 100), 2)
                print(f" -> {ticker}: Current=${snap.current_price:.2f}  AvgCost=${pos.avg_cost:.2f}  Stop=${stop_loss_price:.2f}")
                if snap.current_price <= stop_loss_price:
                    print(f"CRITICAL: {ticker} breached stop-loss ${stop_loss_price:.2f} -- exiting all {pos.shares} shares.")
                    remove_pending_order(ticker, path=PAPER_WHEEL_ORDERS_PATH)
                    exit_plan = TradePlan(
                        ticker=ticker, bias=TradeBias.SHORT, entry_trigger=snap.current_price, stop_loss=0.0,
                        target_1=0.0, target_2=None, shares=pos.shares, max_dollar_risk=0.0, risk_per_share=0.0,
                        reward_to_risk_target_1=0.0, setup_score=100.0,
                        reason=f"Paper stop-loss exit for {ticker} at ${snap.current_price:.2f} (avg cost ${pos.avg_cost:.2f}).",
                        invalidation="",
                    )
                    result = await gateway.place_equity_order(exit_plan)
                    if result.get("status") == "paper_filled":
                        print("    SUCCESS: stop-loss exit filled.")
                    else:
                        print(f"    REJECTED: {result.get('reason')}")

        print("\n[3/5] Checking resting sell (call-phase) orders...")
        for ticker, order in list(pending.items()):
            if order.side != "sell":
                continue
            if ticker not in portfolio.positions:
                print(f" -> {ticker}: pending sell but no longer held (state drift) -- clearing.")
                remove_pending_order(ticker, path=PAPER_WHEEL_ORDERS_PATH)
                continue
            snap = snapshot_by_ticker.get(ticker)
            if snap is None:
                continue
            if snap.current_price >= order.target_price:
                print(f" -> {ticker}: target ${order.target_price:.2f} reached at ${snap.current_price:.2f} -- selling.")
                sell_plan = TradePlan(
                    ticker=ticker, bias=TradeBias.SHORT, entry_trigger=order.target_price, stop_loss=0.0,
                    target_1=0.0, target_2=None, shares=order.shares, max_dollar_risk=0.0, risk_per_share=0.0,
                    reward_to_risk_target_1=0.0, setup_score=100.0, reason=order.reason, invalidation="",
                )
                result = await gateway.place_equity_order(sell_plan)
                if result.get("status") == "paper_filled":
                    remove_pending_order(ticker, path=PAPER_WHEEL_ORDERS_PATH)
                    print("    SUCCESS: target sell filled.")
                else:
                    print(f"    REJECTED: {result.get('reason')}")
            else:
                print(f" -> {ticker}: target ${order.target_price:.2f} not yet reached (current ${snap.current_price:.2f}).")

        print("\n[4/5] Checking resting buy (put-phase) orders...")
        pending = load_pending_orders(PAPER_WHEEL_ORDERS_PATH)  # refresh -- call phase above may have changed it
        for ticker, order in list(pending.items()):
            if order.side != "buy":
                continue
            if ticker in portfolio.positions:
                remove_pending_order(ticker, path=PAPER_WHEEL_ORDERS_PATH)  # already filled somehow -- stale
                continue
            snap = snapshot_by_ticker.get(ticker)
            if snap is None:
                continue
            if snap.current_price <= order.target_price:
                print(f" -> {ticker}: discount ${order.target_price:.2f} reached at ${snap.current_price:.2f} -- buying.")
                buy_plan = TradePlan(
                    ticker=ticker, bias=TradeBias.LONG, entry_trigger=order.target_price, stop_loss=0.0,
                    target_1=0.0, target_2=None, shares=order.shares, max_dollar_risk=0.0, risk_per_share=0.0,
                    reward_to_risk_target_1=0.0, setup_score=100.0, reason=order.reason, invalidation="",
                )
                result = await gateway.place_equity_order(buy_plan)
                if result.get("status") == "paper_filled":
                    remove_pending_order(ticker, path=PAPER_WHEEL_ORDERS_PATH)
                    print("    SUCCESS: discount buy filled.")
                else:
                    print(f"    REJECTED: {result.get('reason')}")
            else:
                print(f" -> {ticker}: discount ${order.target_price:.2f} not yet reached (current ${snap.current_price:.2f}).")

        print("\n[5/5] Placing new resting call/put orders...")
        held_tickers = set(portfolio.positions.keys())  # refresh after fills above
        pending = load_pending_orders(PAPER_WHEEL_ORDERS_PATH)  # refresh after fills above

        for ticker, pos in portfolio.positions.items():
            if ticker in pending:
                continue
            target_price = round(pos.avg_cost * (1 + profit_target_percent / 100), 2)
            if target_price <= pos.avg_cost:
                target_price = round(pos.avg_cost + 0.01, 2)
            record_pending_order(
                ticker, "sell", target_price, pos.shares,
                reason=f"Paper covered-call phase for {ticker} at {profit_target_percent}% profit target.",
                path=PAPER_WHEEL_ORDERS_PATH,
            )
            print(f" -> {ticker}: recorded target sell at ${target_price:.2f} for {pos.shares} shares.")

        max_alloc = max_allocation
        if max_alloc is None:
            max_position_percent = load_account_config().max_position_percent
            max_alloc = portfolio.cash * max_position_percent
            print(f"Computed max allocation per ticker: ${max_alloc:.2f} ({max_position_percent*100:.0f}% of ${portfolio.cash:.2f} paper cash)")

        # Local running total, decremented below as each new pending buy is
        # recorded -- mirrors run_wheel_strategy()'s `buying_power -=` so
        # multiple eligible tickers in one run don't each get sized against
        # the same undiminished cash (these are resting orders, not
        # immediate fills, but sizing them realistically avoids recording
        # buys that will just get silently rejected at fill time).
        remaining_cash = portfolio.cash

        for ticker in tickers:
            if ticker in held_tickers or ticker in pending:
                continue
            snap = snapshot_by_ticker.get(ticker)
            if snap is None:
                continue

            if trend_filter:
                sma_20, rsi, rel_strength = snap.sma_20, snap.rsi, snap.relative_strength_vs_spy
                if sma_20 is not None and snap.current_price < sma_20:
                    print(f" -> {ticker}: [SKIP] downtrend (price below 20-day SMA).")
                    continue
                if rsi is not None and rsi < 40:
                    print(f" -> {ticker}: [SKIP] weak momentum (RSI {rsi:.1f} < 40).")
                    continue
                if rel_strength is not None and rel_strength < -2.0:
                    print(f" -> {ticker}: [SKIP] underperforming SPY (RS {rel_strength:+.2f}%).")
                    continue

            buy_price = round(snap.current_price * (1 - entry_discount_percent / 100), 2)
            allocation = min(remaining_cash, max_alloc)
            shares = int(allocation // buy_price)
            if shares <= 0:
                print(f" -> {ticker}: allocation ${allocation:.2f} insufficient at ${buy_price:.2f}/share.")
                continue

            record_pending_order(
                ticker, "buy", buy_price, shares,
                reason=f"Paper cash-secured-put phase for {ticker} at {entry_discount_percent}% discount.",
                path=PAPER_WHEEL_ORDERS_PATH,
            )
            print(f" -> {ticker}: recorded discount buy at ${buy_price:.2f} for {shares} shares.")
            remaining_cash -= shares * buy_price


async def run_wheel_strategy(
    tickers: List[str],
    profit_target_percent: float,
    entry_discount_percent: float,
    stop_loss_percent: Optional[float],
    trend_filter: bool,
    max_allocation: Optional[float],
    dry_run: bool,
) -> None:
    print("=" * 80)
    print("STARTING SYNTHETIC EQUITY WHEEL STRATEGY (WHEELBARROW METHOD)")
    print(f"Target Tickers: {tickers}")
    print(f"Profit Target: {profit_target_percent}%")
    print(f"Entry Discount: {entry_discount_percent}%")
    if stop_loss_percent is not None:
        print(f"Stop Loss: {stop_loss_percent}%")
    else:
        print("Stop Loss: Disabled")
    print(f"Trend Filter Safety Gate: {'Enabled' if trend_filter else 'Disabled'}")
    if max_allocation is not None:
        print(f"Max Allocation Per Ticker: ${max_allocation:.2f} (fixed override)")
    else:
        print("Max Allocation Per Ticker: auto (% of live buying power — see account_config.max_position_percent)")
    print("=" * 80)

    async with RobinhoodMCPClient(server_url=ROBINHOOD_MCP_URL) as client:
        if not client.account_number:
            print("CRITICAL ERROR: No active agentic account found.")
            return

        gateway = OrderGateway(client, mode=TradingMode.DRY_RUN if dry_run else None)
        dry_run = gateway.mode is TradingMode.DRY_RUN  # single source of truth from here on
        print(f"Mode: {'DRY RUN (No execution)' if dry_run else 'LIVE EXECUTION'}")

        # 1. Fetch current positions
        print("\n[Step 1] Fetching active positions...")
        try:
            positions_res = await client.call_tool(
                "get_equity_positions", {"account_number": client.account_number}
            )
            positions_data = json.loads(positions_res.content[0].text)
            positions_list = positions_data.get("data", {}).get("positions", [])
        except Exception as e:
            print(f"Error fetching positions: {e}", file=sys.stderr)
            return

        # Map active positions by symbol
        active_positions = {}
        for pos in positions_list:
            symbol = pos.get("symbol")
            total_qty = float(pos.get("quantity") or 0.0)
            available_qty = float(pos.get("shares_available_for_sells") or 0.0)
            avg_price = float(pos.get("average_buy_price") or 0.0)
            if total_qty > 0 and symbol:
                active_positions[symbol] = {
                    "total_shares": total_qty,
                    "available_shares": available_qty,
                    "avg_price": avg_price,
                }

        print(f"Active Positions: {list(active_positions.keys())}")
        for sym, data in active_positions.items():
            print(f" - {sym}: {data['total_shares']} shares total ({data['available_shares']} available) @ ${data['avg_price']:.2f} (Value: ${data['total_shares'] * data['avg_price']:.2f})")

        # 2. Fetch active orders
        print("\n[Step 2] Fetching active orders...")
        try:
            orders_res = await client.call_tool(
                "get_equity_orders", {"account_number": client.account_number}
            )
            orders_data = json.loads(orders_res.content[0].text)
            orders_list = orders_data.get("data", {}).get("orders", [])
        except Exception as e:
            print(f"Error fetching orders: {e}", file=sys.stderr)
            return

        # Filter active (open) orders
        active_orders = []
        for order in orders_list:
            state = order.get("state")
            if state not in ["filled", "cancelled", "rejected", "failed", "partially_filled_cancelled"]:
                active_orders.append(order)

        # Group active orders by symbol and side
        buys_by_symbol = {}
        sells_by_symbol = {}
        for order in active_orders:
            symbol = order.get("symbol")
            side = order.get("side")
            qty = float(order.get("quantity") or 0.0)
            price = float(order.get("price") or 0.0)
            order_id = order.get("id")
            
            if not symbol:
                continue

            order_info = {"id": order_id, "quantity": qty, "price": price}
            if side == "buy":
                buys_by_symbol[symbol] = order_info
            elif side == "sell":
                sells_by_symbol[symbol] = order_info

        print(f"Active Buy Orders: {list(buys_by_symbol.keys())}")
        print(f"Active Sell Orders: {list(sells_by_symbol.keys())}")

        # Get quotes for owned positions to check for stop-loss
        current_prices = {}
        if active_positions:
            print(f"\nFetching quotes for active positions to evaluate stop-loss: {list(active_positions.keys())}...")
            pos_snapshots = await client.get_snapshots(active_positions.keys())
            for snap in pos_snapshots:
                current_prices[snap.ticker] = snap.current_price

        # 3. Check for Stop-Loss Breaches — deliberately runs before the buying-power
        # fetch below, since it only needs current_prices/active_positions (already
        # fetched above). A buying-power API failure must not be able to abort a run
        # before an existing stop-loss breach has been acted on.
        if stop_loss_percent is not None:
            print("\n[Step 2.5] Evaluating Stop-Loss triggers...")
            positions_to_exit = []
            for symbol, pos_data in list(active_positions.items()):
                avg_price = pos_data["avg_price"]
                current_price = current_prices.get(symbol)
                if not current_price:
                    print(f" -> {symbol}: No current price available (quote fetch failed or omitted) — stop-loss check SKIPPED for this run.", file=sys.stderr)
                    continue

                stop_loss_price = round(avg_price * (1 - stop_loss_percent / 100), 2)
                pnl_percent = ((current_price - avg_price) / avg_price) * 100
                print(f" -> {symbol}: Current Price = ${current_price:.2f} | Average Buy Price = ${avg_price:.2f} | PnL = {pnl_percent:+.2f}% | Stop Loss = ${stop_loss_price:.2f}")
                
                if current_price <= stop_loss_price:
                    print(f"!!! CRITICAL: {symbol} current price ${current_price:.2f} has breached stop-loss limit of ${stop_loss_price:.2f} (Breached by {stop_loss_percent}% threshold) !!!")
                    positions_to_exit.append((symbol, pos_data, current_price))

            for symbol, pos_data, current_price in positions_to_exit:
                total_shares = int(pos_data["total_shares"])
                print(f"Exiting position for {symbol}: selling all {total_shares} shares...")
                
                # 1. Cancel open limit sell order if it exists
                if symbol in sells_by_symbol:
                    order_id = sells_by_symbol[symbol]["id"]
                    if dry_run:
                        print(f" -> [DRY RUN] Would cancel open sell order {order_id} first.")
                    else:
                        print(f" -> Cancelling open sell order {order_id} first...")
                        try:
                            cancel_res = await client.call_tool("cancel_equity_order", {
                                "account_number": client.account_number,
                                "order_id": order_id
                            })
                            print(f" -> Cancel response: {cancel_res.content[0].text}")
                            # Remove from sells_by_symbol so we don't think it is still active
                            sells_by_symbol.pop(symbol, None)
                            await asyncio.sleep(2) # Give cancel time to propagate
                        except Exception as e:
                            print(f" -> Error cancelling sell order: {e}", file=sys.stderr)
                
                # 2. Place marketable limit order to exit immediately
                exit_price = round(current_price * 0.95, 2)
                plan = TradePlan(
                    ticker=symbol,
                    bias=TradeBias.SHORT, # Sell side
                    entry_trigger=exit_price,
                    stop_loss=0.0,
                    target_1=0.0,
                    target_2=None,
                    shares=total_shares,
                    max_dollar_risk=0.0,
                    risk_per_share=0.0,
                    reward_to_risk_target_1=0.0,
                    setup_score=100.0,
                    reason=f"Stop-Loss Exit for {symbol} at ${current_price:.2f} (Breached avg buy price ${pos_data['avg_price']:.2f} by {stop_loss_percent}%).",
                    invalidation=""
                )
                
                try:
                    exec_res = await gateway.place_equity_order(plan)
                    if exec_res.get("status") == "success":
                        print(f"SUCCESS: Stop-loss executed. Placed marketable limit sell order for {total_shares} shares of {symbol} at ${exit_price:.2f}")
                        # Remove from active positions since we exited
                        active_positions.pop(symbol, None)
                    elif exec_res.get("status") == "dry_run":
                        print(f"[DRY RUN] Would place marketable limit sell order for {total_shares} shares of {symbol} at ${exit_price:.2f}")
                        active_positions.pop(symbol, None)
                    else:
                        print(f"FAILED to place exit order for {symbol}: {exec_res.get('error')}")
                except Exception as e:
                    print(f"Exception during exit placement for {symbol}: {e}", file=sys.stderr)

        # 5. Process Call Phase (Sell Target for Owned Positions)
        print("\n[Step 3] Processing CALL Phase (Take-Profit Sell Orders)...")
        for symbol, pos_data in active_positions.items():
            shares = int(pos_data["available_shares"])
            avg_price = pos_data["avg_price"]
            total_shares = int(pos_data["total_shares"])
            
            # Check if there is an active sell order
            if symbol in sells_by_symbol:
                sell_info = sells_by_symbol[symbol]
                sell_qty = int(float(sell_info["quantity"]))
                
                if sell_qty == total_shares:
                    print(f" -> {symbol}: Active limit sell order already exists for the correct amount of {sell_qty} shares at ${sell_info['price']:.2f}")
                    continue
                else:
                    print(f" -> {symbol}: Quantity mismatch (owned {total_shares} shares total, but active sell order is for {sell_qty} shares). Cancelling and replacing...")
                    order_id = sell_info["id"]
                    if dry_run:
                        print(f" -> [DRY RUN] Would cancel mismatched sell order {order_id} and replace it.")
                        shares = total_shares
                    else:
                        try:
                            cancel_res = await client.call_tool("cancel_equity_order", {
                                "account_number": client.account_number,
                                "order_id": order_id
                            })
                            print(f" -> Cancel response: {cancel_res.content[0].text}")
                            sells_by_symbol.pop(symbol, None)
                            shares = total_shares # Now sell all owned shares
                            await asyncio.sleep(2)
                        except Exception as e:
                            print(f" -> Error cancelling mismatched order: {e}", file=sys.stderr)
                            # Fallback to available shares
                            shares = int(pos_data["available_shares"])

            if shares <= 0:
                print(f" -> {symbol}: No available shares to sell (all held in other orders).")
                continue

            # Calculate profit target limit price
            target_price = round(avg_price * (1 + profit_target_percent / 100), 2)
            # Ensure it is at least $0.01 above average buy price to avoid selling at a loss
            if target_price <= avg_price:
                target_price = round(avg_price + 0.01, 2)

            print(f" -> {symbol}: No active sell order found. Creating target sell order...")
            plan = TradePlan(
                ticker=symbol,
                bias=TradeBias.SHORT, # Short maps to 'sell' side in the client
                entry_trigger=target_price,
                stop_loss=0.0,
                target_1=0.0,
                target_2=None,
                shares=shares,
                max_dollar_risk=0.0,
                risk_per_share=0.0,
                reward_to_risk_target_1=0.0,
                setup_score=100.0,
                reason=f"Covered Call phase for {symbol} at {profit_target_percent}% profit target.",
                invalidation=""
            )
            
            try:
                exec_res = await gateway.place_equity_order(plan)
                if exec_res.get("status") == "success":
                    print(f"SUCCESS: Placed target sell limit order for {shares} shares of {symbol} at ${target_price:.2f}")
                elif exec_res.get("status") == "dry_run":
                    print(f"[DRY RUN] Would place target sell limit order for {shares} shares of {symbol} at ${target_price:.2f}")
                else:
                    print(f"FAILED to place sell order for {symbol}: {exec_res.get('error')}")
            except Exception as e:
                print(f"Exception during sell placement for {symbol}: {e}", file=sys.stderr)

        # 5. Process Put Phase (Limit Buy at a Discount)
        print("\n[Step 4] Processing PUT Phase (Discount Buy Orders)...")

        # Buying power is only needed from here on (allocation sizing for new entries),
        # so a failure here only aborts the Put phase — stop-loss and Call phase above
        # have already completed regardless.
        try:
            buying_power = await client.get_buying_power()
            print(f"Available Buying Power: ${buying_power:.2f}")
        except Exception as e:
            print(f"Error fetching buying power — skipping Put phase (new entries): {e}", file=sys.stderr)
            return

        if max_allocation is None:
            max_position_percent = load_account_config().max_position_percent
            max_allocation = buying_power * max_position_percent
            print(
                f"Computed Max Allocation Per Ticker: ${max_allocation:.2f} "
                f"({max_position_percent*100:.0f}% of ${buying_power:.2f} buying power)"
            )

        # Find tickers we don't currently own or have active buy orders for
        eligible_buy_tickers = []
        for t in tickers:
            if t in active_positions:
                print(f" -> {t}: Already owned (total shares: {active_positions[t]['total_shares']}). Skipping buy phase.")
            elif t in buys_by_symbol:
                print(f" -> {t}: Active buy limit order already exists. Skipping buy phase.")
            else:
                eligible_buy_tickers.append(t)

        if not eligible_buy_tickers:
            print("No tickers eligible for new buy orders.")
            return

        # Fetch market prices using client's get_snapshots
        print(f"Fetching quotes for eligible buy tickers: {eligible_buy_tickers}...")
        snapshots = await client.get_snapshots(eligible_buy_tickers)
        
        for snap in snapshots:
            symbol = snap.ticker
            current_price = snap.current_price
            
            # Apply trend filtering if enabled
            if trend_filter:
                sma_20 = snap.sma_20
                rsi = snap.rsi
                rel_strength = snap.relative_strength_vs_spy
                
                print(f" -> Checking trend safety for {symbol}: Price = ${current_price:.2f} | SMA_20 = {f'${sma_20:.2f}' if sma_20 else 'N/A'} | RSI = {f'{rsi:.1f}' if rsi else 'N/A'} | RS vs SPY = {f'{rel_strength:+.2f}%' if rel_strength is not None else 'N/A'}")
                
                # Filter 1: Price above SMA_20
                if sma_20 is not None and current_price < sma_20:
                    print(f"    [SKIP] {symbol} is in a downtrend (Price below 20-day SMA).")
                    continue
                
                # Filter 2: RSI >= 40
                if rsi is not None and rsi < 40:
                    print(f"    [SKIP] {symbol} has weak momentum (RSI is {rsi:.1f} < 40).")
                    continue
                
                # Filter 3: Relative Strength vs SPY >= -2.0%
                if rel_strength is not None and rel_strength < -2.0:
                    print(f"    [SKIP] {symbol} is underperforming SPY (RS is {rel_strength:+.2f}%).")
                    continue

            # Calculate buy limit price (discounted)
            buy_price = round(current_price * (1 - entry_discount_percent / 100), 2)
            
            # Calculate position allocation
            allocation = min(buying_power, max_allocation)
            shares = int(allocation // buy_price)
            
            if shares <= 0:
                print(f" -> {symbol}: Allocation of ${allocation:.2f} is insufficient to buy shares at ${buy_price:.2f} (needs at least ${buy_price:.2f}).")
                continue

            print(f" -> {symbol}: Planning buy limit order of {shares} shares at ${buy_price:.2f} (Current Price: ${current_price:.2f})")
            
            plan = TradePlan(
                ticker=symbol,
                bias=TradeBias.LONG, # Long maps to 'buy' side in the client
                entry_trigger=buy_price,
                stop_loss=0.0,
                target_1=0.0,
                target_2=None,
                shares=shares,
                max_dollar_risk=0.0,
                risk_per_share=0.0,
                reward_to_risk_target_1=0.0,
                setup_score=100.0,
                reason=f"Cash-Secured Put phase for {symbol} at {entry_discount_percent}% discount.",
                invalidation=""
            )
            
            try:
                exec_res = await gateway.place_equity_order(plan)
                if exec_res.get("status") == "success":
                    print(f"SUCCESS: Placed buy limit order for {shares} shares of {symbol} at ${buy_price:.2f}")
                    # Deduct from simulated buying power to avoid over-allocating on subsequent tickers in this loop
                    buying_power -= (shares * buy_price)
                elif exec_res.get("status") == "dry_run":
                    print(f"[DRY RUN] Would place buy limit order for {shares} shares of {symbol} at ${buy_price:.2f}")
                    buying_power -= (shares * buy_price)
                else:
                    print(f"FAILED to place buy order for {symbol}: {exec_res.get('error')}")
            except Exception as e:
                print(f"Exception during buy placement for {symbol}: {e}", file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(description="Synthetic Equity Wheel Strategy (The Wheelbarrow Method)")
    parser.add_argument(
        "--tickers",
        type=str,
        default="AAL,F,SOFI,CCL,T,VZ,PYPL,LYFT,RIVN,KGC,DKNG,SIRI,NIO",
        help="Comma-separated list of target tickers to cycle in the wheel"
    )
    parser.add_argument(
        "--profit-target",
        type=float,
        default=3.0,
        help="Target profit percentage for covered sell orders (default: 3.0%%)"
    )
    parser.add_argument(
        "--entry-discount",
        type=float,
        default=2.0,
        help="Discount percentage below current price to place buy limit orders (default: 2.0%%)"
    )
    parser.add_argument(
        "--stop-loss",
        type=float,
        default=5.0,
        help="Stop-loss percentage below average buy price (default: 5.0%%, pass 0 to disable)"
    )
    parser.add_argument(
        "--no-trend-filter",
        action="store_true",
        help="Disable technical trend filter safety gate (allows placing buy orders on downtrending assets)"
    )
    parser.add_argument(
        "--max-allocation",
        type=float,
        default=None,
        help=(
            "Maximum allocation in USD per ticker. If omitted (default), computed "
            "dynamically each run as account_config.max_position_percent (20%% by "
            "default) of live buying power — scales automatically as the account "
            "grows instead of needing a manually-tuned fixed dollar value."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run script in preview mode without executing trade orders"
    )

    args = parser.parse_args()
    ticker_list = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]
    stop_loss = args.stop_loss if args.stop_loss > 0 else None
    trend_filter = not args.no_trend_filter

    try:
        if get_account_mode() is AccountMode.PAPER:
            asyncio.run(run_wheel_strategy_paper(
                tickers=ticker_list,
                profit_target_percent=args.profit_target,
                entry_discount_percent=args.entry_discount,
                stop_loss_percent=stop_loss,
                trend_filter=trend_filter,
                max_allocation=args.max_allocation,
            ))
        else:
            asyncio.run(run_wheel_strategy(
                tickers=ticker_list,
                profit_target_percent=args.profit_target,
                entry_discount_percent=args.entry_discount,
                stop_loss_percent=stop_loss,
                trend_filter=trend_filter,
                max_allocation=args.max_allocation,
                dry_run=args.dry_run
            ))
    except KeyboardInterrupt:
        print("\nWheel engine execution interrupted by user.")
    except Exception as e:
        print(f"\nWheel engine execution failed: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
