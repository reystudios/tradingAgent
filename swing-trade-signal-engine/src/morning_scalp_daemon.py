"""
Strategy B: Automated Morning Scalp Daemon (TQQQ / SOXL)

This script runs continuously:
1. Low-power mode outside trading hours (9:45 AM - 10:30 AM ET).
2. T+1 Settlement Guard: Automatically restricts daily risk to 50% of total equity.
3. Evaluates 5-minute VWAP support and RSI oversold conditions.
4. Activates high-frequency polling (every 5 seconds) to track fills and exits.
5. Exit logic: 0.8% Take Profit, 0.5% Stop Loss.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import os
import sys
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import pandas as pd
import pytz
import yfinance as yf

# Add path so imports work relative to src
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from agents.head_agent import TradePlan, TradeBias
from config import ROBINHOOD_MCP_URL
from data.robinhood_mcp_client import RobinhoodMCPClient
from etf_scalper import calculate_rsi, calculate_daily_vwap
from execution.order_gateway import OrderGateway, TradingMode


def get_market_time() -> Tuple[datetime.datetime, bool, bool]:
    """
    Get current Eastern time and verify if market is open and in the golden hour.
    Returns:
        (current_time_est, is_weekday, in_golden_hour)
    """
    est = pytz.timezone("US/Eastern")
    now_est = datetime.datetime.now(est)
    is_weekday = now_est.weekday() < 5
    
    # Golden Hour: 9:45 AM to 10:30 AM ET
    start_time = now_est.replace(hour=9, minute=45, second=0, microsecond=0)
    end_time = now_est.replace(hour=10, minute=30, second=0, microsecond=0)
    in_golden_hour = start_time <= now_est <= end_time
    
    return now_est, is_weekday, in_golden_hour


async def get_active_scalp_position(client: RobinhoodMCPClient, tickers: List[str]) -> Optional[Dict[str, Any]]:
    """Fetch position if we currently own any of the target tickers."""
    try:
        positions_res = await client.call_tool(
            "get_equity_positions", {"account_number": client.account_number}
        )
        positions_data = json.loads(positions_res.content[0].text)
        positions_list = positions_data.get("data", {}).get("positions", [])
        
        for pos in positions_list:
            symbol = pos.get("symbol")
            total_qty = float(pos.get("quantity") or 0.0)
            available_qty = float(pos.get("shares_available_for_sells") or 0.0)
            avg_price = float(pos.get("average_buy_price") or 0.0)
            if total_qty > 0 and symbol in tickers:
                return {
                    "symbol": symbol,
                    "total_shares": total_qty,
                    "available_shares": available_qty,
                    "avg_price": avg_price,
                }
    except Exception as e:
        print(f"[Daemon Error] Error fetching positions: {e}", file=sys.stderr)
    return None


async def get_active_orders(client: RobinhoodMCPClient, tickers: List[str]) -> Tuple[Dict[str, dict], Dict[str, dict]]:
    """Fetch active buy and sell orders for the target tickers."""
    buys = {}
    sells = {}
    try:
        orders_res = await client.call_tool(
            "get_equity_orders", {"account_number": client.account_number}
        )
        orders_data = json.loads(orders_res.content[0].text)
        orders_list = orders_data.get("data", {}).get("orders", [])
        
        for order in orders_list:
            state = order.get("state")
            if state in ["filled", "cancelled", "rejected", "failed", "partially_filled_cancelled"]:
                continue
                
            symbol = order.get("symbol")
            side = order.get("side")
            qty = float(order.get("quantity") or 0.0)
            price = float(order.get("price") or 0.0)
            order_id = order.get("id")
            
            if symbol in tickers:
                order_info = {"id": order_id, "quantity": qty, "price": price}
                if side == "buy":
                    buys[symbol] = order_info
                elif side == "sell":
                    sells[symbol] = order_info
    except Exception as e:
        print(f"[Daemon Error] Error fetching orders: {e}", file=sys.stderr)
    return buys, sells


async def execute_stop_loss(client: RobinhoodMCPClient, gateway: OrderGateway, symbol: str, shares: int, current_price: float, sells_by_symbol: dict) -> bool:
    """Execute programmatic stop loss by cancelling the target sell order and selling at market."""
    print(f"!!! STOP-LOSS BREACHED for {symbol} at ${current_price:.2f} !!!")
    
    # 1. Cancel open limit sell order
    if symbol in sells_by_symbol:
        order_id = sells_by_symbol[symbol]["id"]
        print(f"  -> Cancelling target sell order {order_id}...")
        try:
            await client.call_tool("cancel_equity_order", {
                "account_number": client.account_number,
                "order_id": order_id
            })
            await asyncio.sleep(2) # propagation buffer
        except Exception as e:
            print(f"  -> Error cancelling: {e}", file=sys.stderr)
            
    # 2. Place marketable exit
    exit_price = round(current_price * 0.95, 2)
    plan = TradePlan(
        ticker=symbol,
        bias=TradeBias.SHORT,
        entry_trigger=exit_price,
        stop_loss=0.0,
        target_1=0.0,
        target_2=None,
        shares=shares,
        max_dollar_risk=0.0,
        risk_per_share=0.0,
        reward_to_risk_target_1=0.0,
        setup_score=100.0,
        reason=f"Morning Scalper Stop-Loss Exit at ${current_price:.2f}",
        invalidation=""
    )
    try:
        res = await gateway.place_equity_order(plan)
        if res.get("status") == "success":
            print(f"SUCCESS: Stop-loss executed. Sold {shares} shares of {symbol} at ${exit_price:.2f}")
            return True
        else:
            print(f"FAILED to place exit order: {res.get('error')}")
    except Exception as e:
        print(f"Exception placing stop-loss exit: {e}", file=sys.stderr)
    return False


async def execute_take_profit(gateway: OrderGateway, symbol: str, shares: int, target_price: float) -> bool:
    """Place the GTC take-profit limit sell order."""
    print(f" -> {symbol}: No active sell order. Placing take-profit limit sell at ${target_price:.2f}...")
    plan = TradePlan(
        ticker=symbol,
        bias=TradeBias.SHORT,
        entry_trigger=target_price,
        stop_loss=0.0,
        target_1=0.0,
        target_2=None,
        shares=shares,
        max_dollar_risk=0.0,
        risk_per_share=0.0,
        reward_to_risk_target_1=0.0,
        setup_score=100.0,
        reason=f"Morning Scalper Take-Profit target.",
        invalidation=""
    )
    try:
        res = await gateway.place_equity_order(plan)
        if res.get("status") == "success":
            print(f"SUCCESS: Placed target sell limit order for {shares} shares of {symbol} at ${target_price:.2f}")
            return True
        else:
            print(f"FAILED to place sell order: {res.get('error')}")
    except Exception as e:
        print(f"Exception placing target sell order: {e}", file=sys.stderr)
    return False


async def run_daemon(
    tickers: List[str],
    profit_target_percent: float,
    stop_loss_percent: float,
    max_trades_per_day: int,
    dry_run: bool,
) -> None:
    print("=" * 80)
    print("STARTING AUTOMATED MORNING SCALP DAEMON")
    print(f"Tickers: {tickers}")
    print(f"Profit Target: {profit_target_percent}%")
    print(f"Stop Loss: {stop_loss_percent}%")
    print(f"Max Trades Per Day: {max_trades_per_day}")
    print("=" * 80)

    # CLI-flag/env-derived intent, immutable for the life of the daemon. `dry_run`
    # below is reassigned every loop iteration from the resolved gateway mode for
    # that iteration's logic branches only — it must never feed back into the next
    # OrderGateway construction, or a single DRY_RUN resolution (e.g. the default
    # TRADING_MODE=dry_run env var) permanently ratchets the daemon out of live mode.
    cli_dry_run = dry_run
    mode_announced = False

    # State tracking: prevents overtrading
    current_trade_date = None
    trades_completed_today = 0
    had_active_position = False

    # Dry-run mock tracking to simulate fills/exits
    simulated_exited_positions = set()

    while True:
        try:
            # Get current time and market sessions status
            now, is_weekday, is_golden_hour = get_market_time()
            current_date_str = now.strftime("%Y-%m-%d")

            # Reset daily trade count at start of day
            if current_date_str != current_trade_date:
                current_trade_date = current_date_str
                trades_completed_today = 0
                simulated_exited_positions.clear()

            async with RobinhoodMCPClient(server_url=ROBINHOOD_MCP_URL) as client:
                if not client.account_number:
                    print("[Daemon Error] No client session established. Retrying in 10s...")
                    await asyncio.sleep(10)
                    continue

                gateway = OrderGateway(client, mode=TradingMode.DRY_RUN if cli_dry_run else None)
                dry_run = gateway.mode is TradingMode.DRY_RUN  # this iteration's effective mode only
                if not mode_announced:
                    print(f"Mode: {'DRY RUN (Simulated)' if dry_run else 'LIVE AUTOMATION'}")
                    mode_announced = True

                # 1. Fetch active positions and active orders
                position = await get_active_scalp_position(client, tickers)
                
                # Dry-run override: if we simulated exiting this position today, mock it as None
                if position and dry_run and position["symbol"] in simulated_exited_positions:
                    position = None
                    
                buys, sells = await get_active_orders(client, tickers)

                # Track position transition (resolved/closed trade)
                if position:
                    had_active_position = True
                elif had_active_position:
                    trades_completed_today += 1
                    print(f"[{now.strftime('%H:%M:%S')}] Trade resolved/closed. Completed trades today: {trades_completed_today}/{max_trades_per_day}")
                    had_active_position = False

                # 2. Check if we currently hold a scalp position
                if position:
                    symbol = position["symbol"]
                    total_shares = int(position["total_shares"])
                    available_shares = int(position["available_shares"])
                    avg_price = position["avg_price"]

                    # Fetch current price
                    quotes = await client.get_snapshots([symbol])
                    current_price = quotes[0].current_price if quotes else avg_price

                    stop_price = round(avg_price * (1 - stop_loss_percent / 100), 2)
                    target_price = round(avg_price * (1 + profit_target_percent / 100), 2)
                    pnl = ((current_price - avg_price) / avg_price) * 100

                    print(f"[{now.strftime('%H:%M:%S')}] MONITORING {symbol}: Price=${current_price:.2f} | Cost=${avg_price:.2f} | PnL={pnl:+.2f}% | Stop=${stop_price:.2f} | Target=${target_price:.2f}")

                    # A. Evaluate Stop Loss
                    if current_price <= stop_price:
                        if dry_run:
                            print(f"[DRY RUN] Would execute stop-loss exit for {total_shares} shares of {symbol}.")
                            simulated_exited_positions.add(symbol)
                            trades_completed_today += 1
                            print(f"[{now.strftime('%H:%M:%S')}] Simulated stop-loss trade closed. Completed trades today: {trades_completed_today}/{max_trades_per_day}")
                            had_active_position = False
                        else:
                            await execute_stop_loss(client, gateway, symbol, total_shares, current_price, sells)

                    # B. Check/Place Take Profit
                    elif available_shares > 0:
                        if dry_run:
                            print(f"[DRY RUN] Would place GTC take-profit limit sell order for {available_shares} shares at ${target_price:.2f}.")
                        else:
                            await execute_take_profit(gateway, symbol, available_shares, target_price)

                    # While in a position, poll rapidly (every 5 seconds)
                    await asyncio.sleep(5)
                    continue

                # 3. Check if we have an active buy order pending fill
                if buys:
                    print(f"[{now.strftime('%H:%M:%S')}] Active buy order is pending fill for: {list(buys.keys())}. Polling in 5s...")
                    await asyncio.sleep(5)
                    continue

                # 4. Outside Golden Hour: Idle checks
                if not is_golden_hour or not is_weekday:
                    print(f"[{now.strftime('%H:%M:%S')}] Idle. Waiting for market session / golden hour (9:45 AM - 10:30 AM ET Mon-Fri)...")
                    await asyncio.sleep(60)
                    continue

                # 5. Golden Hour: Entry Scanning (Only run if we haven't reached daily trade limit)
                if trades_completed_today >= max_trades_per_day:
                    print(f"[{now.strftime('%H:%M:%S')}] Already completed {trades_completed_today} trade(s) today. Standing down until tomorrow.")
                    await asyncio.sleep(60)
                    continue

                print(f"[{now.strftime('%H:%M:%S')}] Scanning for entry setups during golden hour (Trades completed today: {trades_completed_today}/{max_trades_per_day})...")
                
                # Fetch broader SPY market trend filter
                try:
                    spy_df = yf.Ticker("SPY").history(interval="5m", period="5d")
                    spy_sma_20 = spy_df["Close"].rolling(window=20).mean().iloc[-1]
                    spy_current = spy_df["Close"].iloc[-1]
                    spy_passed = spy_current >= spy_sma_20
                except Exception as e:
                    spy_passed = True
                    spy_current = None
                    spy_sma_20 = None
                    print(f" -> SPY filter error: {e}. Defaulting to True.")

                if not spy_passed:
                    print(f" -> SPY market filter is weak (${spy_current:.2f} < SMA ${spy_sma_20:.2f}). Skipping entries.")
                    await asyncio.sleep(10)
                    continue

                # Query available portfolio buying power
                total_equity = await client.get_buying_power() # Default fallback, let's use get_portfolio
                try:
                    port_res = await client.call_tool("get_portfolio", {"account_number": client.account_number})
                    port_data = json.loads(port_res.content[0].text)
                    total_equity = float(port_data.get("data", {}).get("equity", total_equity))
                except Exception:
                    pass
                
                # 50% split for T+1 cash settlement compliance
                daily_risk_limit = total_equity * 0.5
                buying_power = await client.get_buying_power()
                allocation = min(buying_power, daily_risk_limit)

                print(f" -> Account Equity: ${total_equity:.2f} | 50% Daily Limit: ${daily_risk_limit:.2f} | Buying Power: ${buying_power:.2f} | Scalp Allocation: ${allocation:.2f}")

                for symbol in tickers:
                    try:
                        df = yf.Ticker(symbol).history(interval="5m", period="5d")
                        if len(df) < 20:
                            continue
                            
                        vwap = calculate_daily_vwap(df)
                        rsi = calculate_rsi(df)
                        current_price = float(df["Close"].iloc[-1])
                        
                        if vwap is None or rsi is None:
                            continue

                        distance_to_vwap = ((current_price - vwap) / vwap) * 100
                        print(f"  - {symbol}: Price=${current_price:.2f} | VWAP=${vwap:.2f} (Dist={distance_to_vwap:+.2f}%) | RSI={rsi:.1f}")

                        in_vwap_zone = -0.3 <= distance_to_vwap <= 0.3
                        rsi_oversold = 35.0 <= rsi <= 45.0

                        if in_vwap_zone and rsi_oversold:
                            buy_price = round(current_price, 2)
                            shares = int(allocation // buy_price)
                            
                            if shares <= 0:
                                print(f"    [SKIP] Allocation of ${allocation:.2f} insufficient to buy 1 share of {symbol}.")
                                continue

                            print(f"  *** BUY SIGNAL PASSED for {symbol} ***")
                            if dry_run:
                                print(f"  [DRY RUN] Would buy {shares} shares of {symbol} at ${buy_price:.2f}")
                                simulated_exited_positions.add(symbol)
                                trades_completed_today += 1
                                print(f"[{now.strftime('%H:%M:%S')}] Simulated buy trade completed. Trades completed today: {trades_completed_today}/{max_trades_per_day}")
                                break
                            
                            plan = TradePlan(
                                ticker=symbol,
                                bias=TradeBias.LONG,
                                entry_trigger=buy_price,
                                stop_loss=0.0,
                                target_1=0.0,
                                target_2=None,
                                shares=shares,
                                max_dollar_risk=0.0,
                                risk_per_share=0.0,
                                reward_to_risk_target_1=0.0,
                                setup_score=100.0,
                                reason=f"Morning Scalp buy entry near VWAP for {symbol}.",
                                invalidation=""
                            )
                            res = await gateway.place_equity_order(plan)
                            if res.get("status") == "success":
                                print(f"SUCCESS: Placed scalp buy order for {shares} shares of {symbol} at ${buy_price:.2f}")
                                break
                    except Exception as e:
                        print(f" -> Error checking {symbol}: {e}", file=sys.stderr)

                # Scanning interval (10 seconds)
                await asyncio.sleep(10)

        except Exception as e:
            print(f"[Daemon Critical Error] Loop crashed: {e}. Restarting loop in 10s...", file=sys.stderr)
            await asyncio.sleep(10)


def main() -> None:
    parser = argparse.ArgumentParser(description="Strategy B: Automated Morning Scalp Daemon")
    parser.add_argument(
        "--tickers",
        type=str,
        default="TQQQ,SOXL",
        help="Comma-separated list of target ETFs to trade"
    )
    parser.add_argument(
        "--profit-target",
        type=float,
        default=0.8,
        help="Target profit percentage for GTC limit sell orders (default: 0.8%%)"
    )
    parser.add_argument(
        "--stop-loss",
        type=float,
        default=0.5,
        help="Stop-loss percentage to exit programmatically (default: 0.5%%)"
    )
    parser.add_argument(
        "--max-trades",
        type=int,
        default=1,
        help="Maximum trades allowed per day (default: 1)"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate execution without placing active orders"
    )

    args = parser.parse_args()
    ticker_list = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]

    try:
        asyncio.run(run_daemon(
            tickers=ticker_list,
            profit_target_percent=args.profit_target,
            stop_loss_percent=args.stop_loss,
            max_trades_per_day=args.max_trades,
            dry_run=args.dry_run
        ))
    except KeyboardInterrupt:
        print("\nDaemon execution stopped by user.")
    except Exception as e:
        print(f"\nDaemon failed: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
