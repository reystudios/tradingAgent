"""
Strategy B: Leveraged ETF Scalper (TQQQ / SOXL)

This script implements an automated intraday scalping strategy:
1. Target: TQQQ and SOXL.
2. Calculations: VWAP and RSI on 5-minute bars.
3. Entry (PUT phase): Limit buy order near VWAP support if RSI is oversold (35-45) and SPY is constructive.
4. Exit (CALL phase): GTC limit sell order at 1.5% profit target; active programmatic stop-loss at 1.0%.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import os
import sys
import uuid
from typing import Dict, List, Optional, Tuple
import numpy as np
import pandas as pd
import pytz
import yfinance as yf

# Add path so imports work relative to src
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from agents.head_agent import TradePlan, TradeBias
from data.robinhood_mcp_client import RobinhoodMCPClient


def calculate_rsi(df: pd.DataFrame, period: int = 14) -> Optional[float]:
    """Calculate Wilder's smoothed 14-period RSI."""
    if len(df) < period + 1:
        return None
        
    delta = df["Close"].diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    
    avg_gain = gain.rolling(window=period, min_periods=period).mean()
    avg_loss = loss.rolling(window=period, min_periods=period).mean()
    
    avg_gain_values = avg_gain.values.copy()
    avg_loss_values = avg_loss.values.copy()
    gain_values = gain.values
    loss_values = loss.values
    
    for i in range(period, len(df)):
        if not np.isnan(avg_gain_values[i - 1]):
            avg_gain_values[i] = (avg_gain_values[i - 1] * (period - 1) + gain_values[i]) / period
            avg_loss_values[i] = (avg_loss_values[i - 1] * (period - 1) + loss_values[i]) / period
            
    rs = np.where(avg_loss_values > 0, avg_gain_values / avg_loss_values, np.nan)
    rsi_series = 100 - (100 / (1 + rs))
    
    val = rsi_series[-1]
    return float(val) if not np.isnan(val) else None


def calculate_daily_vwap(df: pd.DataFrame) -> Optional[float]:
    """Calculate daily VWAP for the current day's 5-minute bars."""
    # Convert index to US/Eastern timezone to isolate today's sessions accurately
    est = pytz.timezone("US/Eastern")
    df_est = df.copy()
    df_est.index = df_est.index.tz_convert(est)
    
    today_date = pd.Timestamp.now(tz=est).date()
    today_df = df_est[df_est.index.date == today_date]
    
    if len(today_df) == 0:
        # Fallback to last N rows if today's bars haven't started yet (e.g. pre-market)
        today_df = df_est.tail(20)
        
    tp = (today_df["High"] + today_df["Low"] + today_df["Close"]) / 3
    vwap_series = (tp * today_df["Volume"]).cumsum() / today_df["Volume"].cumsum()
    
    val = vwap_series.iloc[-1]
    return float(val) if not np.isnan(val) else None


def calculate_bollinger_bands(
    df: pd.DataFrame, period: int = 20, num_std_dev: float = 2.0
) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """
    Calculate Bollinger Bands on the close price.
    Returns (upper_band, middle_band, lower_band).
    """
    if len(df) < period:
        return None, None, None
        
    close_series = df["Close"]
    middle_band = close_series.rolling(window=period).mean()
    std_dev = close_series.rolling(window=period).std()
    
    upper_band = middle_band + num_std_dev * std_dev
    lower_band = middle_band - num_std_dev * std_dev
    
    m_val = middle_band.iloc[-1]
    u_val = upper_band.iloc[-1]
    l_val = lower_band.iloc[-1]
    
    if np.isnan(m_val) or np.isnan(u_val) or np.isnan(l_val):
        return None, None, None
        
    return float(u_val), float(m_val), float(l_val)


async def run_scalper(
    tickers: List[str],
    risk_amount: float,
    profit_target_percent: float,
    stop_loss_percent: float,
    dry_run: bool,
) -> None:
    print("=" * 80)
    print("STARTING STRATEGY B: LEVERAGED ETF SCALPER")
    print(f"Target Tickers: {tickers}")
    print(f"Risk Amount Per Trade: ${risk_amount:.2f}")
    print(f"Profit Target: {profit_target_percent}%")
    print(f"Stop Loss: {stop_loss_percent}%")
    print(f"Mode: {'DRY RUN (No execution)' if dry_run else 'LIVE EXECUTION'}")
    print("=" * 80)

    # 1. Fetch market indicators for broader index filter (SPY)
    print("\nFetching SPY broader market trend filter...")
    try:
        spy_df = yf.Ticker("SPY").history(interval="5m", period="5d")
        if len(spy_df) >= 20:
            spy_sma_20 = spy_df["Close"].rolling(window=20).mean().iloc[-1]
            spy_current = spy_df["Close"].iloc[-1]
            spy_passed = spy_current >= spy_sma_20
            print(f"SPY Status: Current = ${spy_current:.2f} | 20-period SMA = ${spy_sma_20:.2f} | Filter: {'PASSED' if spy_passed else 'FAILED (Market is weak)'}")
        else:
            spy_passed = True
            print("SPY Status: Insufficient data for SMA filter. Defaulting to PASSED.")
    except Exception as e:
        spy_passed = True
        print(f"Error fetching SPY market filter: {e}. Defaulting to PASSED.")

    async with RobinhoodMCPClient() as client:
        if not client.account_number:
            print("CRITICAL ERROR: No active agentic account found.")
            return

        # 2. Fetch current positions
        print("\n[Step 1] Fetching active positions...")
        try:
            positions_res = await client.session.call_tool(
                "get_equity_positions", {"account_number": client.account_number}
            )
            positions_data = json.loads(positions_res.content[0].text)
            positions_list = positions_data.get("data", {}).get("positions", [])
        except Exception as e:
            print(f"Error fetching positions: {e}", file=sys.stderr)
            return

        active_positions = {}
        for pos in positions_list:
            symbol = pos.get("symbol")
            total_qty = float(pos.get("quantity") or 0.0)
            available_qty = float(pos.get("shares_available_for_sells") or 0.0)
            avg_price = float(pos.get("average_buy_price") or 0.0)
            if total_qty > 0 and symbol in tickers:
                active_positions[symbol] = {
                    "total_shares": total_qty,
                    "available_shares": available_qty,
                    "avg_price": avg_price,
                }

        print(f"Active Scalp Positions: {list(active_positions.keys())}")
        for sym, data in active_positions.items():
            print(f" - {sym}: {data['total_shares']} shares total ({data['available_shares']} available) @ ${data['avg_price']:.2f}")

        # 3. Fetch active orders
        print("\n[Step 2] Fetching active orders...")
        try:
            orders_res = await client.session.call_tool(
                "get_equity_orders", {"account_number": client.account_number}
            )
            orders_data = json.loads(orders_res.content[0].text)
            orders_list = orders_data.get("data", {}).get("orders", [])
        except Exception as e:
            print(f"Error fetching orders: {e}", file=sys.stderr)
            return

        active_orders = []
        for order in orders_list:
            state = order.get("state")
            if state not in ["filled", "cancelled", "rejected", "failed", "partially_filled_cancelled"]:
                active_orders.append(order)

        buys_by_symbol = {}
        sells_by_symbol = {}
        for order in active_orders:
            symbol = order.get("symbol")
            side = order.get("side")
            qty = float(order.get("quantity") or 0.0)
            price = float(order.get("price") or 0.0)
            order_id = order.get("id")
            
            if not symbol or symbol not in tickers:
                continue

            order_info = {"id": order_id, "quantity": qty, "price": price}
            if side == "buy":
                buys_by_symbol[symbol] = order_info
            elif side == "sell":
                sells_by_symbol[symbol] = order_info

        print(f"Active Scalp Buy Orders: {list(buys_by_symbol.keys())}")
        print(f"Active Scalp Sell Orders: {list(sells_by_symbol.keys())}")

        # 4. Get Portfolio & Buying Power
        buying_power = await client.get_buying_power()
        print(f"\nAvailable Buying Power: ${buying_power:.2f}")

        # 5. Active Stop-Loss Check & Call Phase
        print("\n[Step 3] Processing CALL Phase (Exit Checks)...")
        # Fetch current quotes of owned tickers
        if active_positions:
            print(f"Fetching live quotes for active positions: {list(active_positions.keys())}...")
            snapshots = await client.get_snapshots(active_positions.keys())
            current_prices = {snap.ticker: snap.current_price for snap in snapshots}
            
            for symbol, pos_data in list(active_positions.items()):
                total_shares = int(pos_data["total_shares"])
                available_shares = int(pos_data["available_shares"])
                avg_price = pos_data["avg_price"]
                current_price = current_prices.get(symbol, avg_price)
                
                # Check Stop-Loss
                stop_price = round(avg_price * (1 - stop_loss_percent / 100), 2)
                pnl = ((current_price - avg_price) / avg_price) * 100
                print(f" -> {symbol}: Price = ${current_price:.2f} | Average Buy = ${avg_price:.2f} | PnL = {pnl:+.2f}% | Stop Price = ${stop_price:.2f}")
                
                if current_price <= stop_price:
                    print(f"!!! STOP-LOSS BREACHED for {symbol} (Price: ${current_price:.2f} <= Stop: ${stop_price:.2f}) !!!")
                    if dry_run:
                        print(f"  [DRY RUN] Would cancel take-profit limit sell order and place marketable sell order for {total_shares} shares of {symbol}.")
                        active_positions.pop(symbol, None)
                        continue
                        
                    # Cancel limit sell order if it exists
                    if symbol in sells_by_symbol:
                        order_id = sells_by_symbol[symbol]["id"]
                        print(f"  -> Cancelling open target sell order {order_id}...")
                        try:
                            await client.session.call_tool("cancel_equity_order", {
                                "account_number": client.account_number,
                                "order_id": order_id
                            })
                            sells_by_symbol.pop(symbol, None)
                            await asyncio.sleep(2)
                        except Exception as e:
                            print(f"  -> Error cancelling order: {e}", file=sys.stderr)
                            
                    # Marketable exit
                    exit_price = round(current_price * 0.95, 2)
                    plan = TradePlan(
                        ticker=symbol,
                        bias=TradeBias.SHORT,
                        entry_trigger=exit_price,
                        stop_loss=0.0,
                        target_1=0.0,
                        target_2=None,
                        shares=total_shares,
                        max_dollar_risk=0.0,
                        risk_per_share=0.0,
                        reward_to_risk_target_1=0.0,
                        setup_score=100.0,
                        reason=f"ETF Scalper Stop Loss for {symbol}.",
                        invalidation=""
                    )
                    try:
                        res = await client.execute_trade(plan)
                        if res.get("status") == "success":
                            print(f"SUCCESS: Stop-loss executed. Placed marketable limit sell order for {total_shares} shares of {symbol} at ${exit_price:.2f}")
                            active_positions.pop(symbol, None)
                        else:
                            print(f"FAILED to place exit order for {symbol}: {res.get('error')}")
                    except Exception as e:
                        print(f"Exception during exit placement for {symbol}: {e}", file=sys.stderr)
                    continue

                # Take-Profit Sell Order Placement/Check
                target_price = round(avg_price * (1 + profit_target_percent / 100), 2)
                if symbol in sells_by_symbol:
                    sell_info = sells_by_symbol[symbol]
                    sell_qty = int(float(sell_info["quantity"]))
                    if sell_qty == total_shares:
                        print(f" -> {symbol}: Active take-profit sell limit order exists for {sell_qty} shares at ${sell_info['price']:.2f}")
                        continue
                    else:
                        print(f" -> {symbol}: Sell order quantity mismatch ({sell_qty} vs owned {total_shares}). Replacing...")
                        if dry_run:
                            print("  [DRY RUN] Would cancel and replace mismatch order.")
                            continue
                        try:
                            await client.session.call_tool("cancel_equity_order", {
                                "account_number": client.account_number,
                                "order_id": sell_info["id"]
                            })
                            sells_by_symbol.pop(symbol, None)
                            available_shares = total_shares
                            await asyncio.sleep(2)
                        except Exception as e:
                            print(f"  -> Error cancelling order: {e}", file=sys.stderr)

                if available_shares > 0:
                    print(f" -> {symbol}: Placing take-profit limit sell order for {available_shares} shares at target price ${target_price:.2f}...")
                    if dry_run:
                        print("  [DRY RUN] Would submit limit sell order.")
                        continue
                    plan = TradePlan(
                        ticker=symbol,
                        bias=TradeBias.SHORT,
                        entry_trigger=target_price,
                        stop_loss=0.0,
                        target_1=0.0,
                        target_2=None,
                        shares=available_shares,
                        max_dollar_risk=0.0,
                        risk_per_share=0.0,
                        reward_to_risk_target_1=0.0,
                        setup_score=100.0,
                        reason=f"ETF Scalper Take Profit for {symbol}.",
                        invalidation=""
                    )
                    try:
                        res = await client.execute_trade(plan)
                        if res.get("status") == "success":
                            print(f"SUCCESS: Placed take-profit sell limit order for {available_shares} shares of {symbol} at ${target_price:.2f}")
                        else:
                            print(f"FAILED to place sell order: {res.get('error')}")
                    except Exception as e:
                        print(f"Exception during sell placement: {e}", file=sys.stderr)

        # 6. Put Phase (Discount entry near VWAP support)
        print("\n[Step 4] Processing PUT Phase (Entry Checks)...")
        eligible_buy_tickers = []
        for t in tickers:
            if t in active_positions:
                print(f" -> {t}: Position exists. Skipping entry check.")
            elif t in buys_by_symbol:
                print(f" -> {t}: Buy order exists. Skipping entry check.")
            else:
                eligible_buy_tickers.append(t)

        if not eligible_buy_tickers:
            print("No tickers eligible for buy entry.")
            return

        for symbol in eligible_buy_tickers:
            print(f"\nEvaluating entry setup for {symbol}...")
            try:
                # Fetch 5-minute bars for the last 5 days
                df = yf.Ticker(symbol).history(interval="5m", period="5d")
                if len(df) < 20:
                    print(f" -> {symbol}: Insufficient historical data for indicators.")
                    continue
                    
                vwap = calculate_daily_vwap(df)
                rsi = calculate_rsi(df)
                current_price = float(df["Close"].iloc[-1])
                
                if vwap is None or rsi is None:
                    print(f" -> {symbol}: Error calculating VWAP or RSI.")
                    continue

                # Compute distance to VWAP
                distance_to_vwap = ((current_price - vwap) / vwap) * 100
                print(f" -> Current Price: ${current_price:.2f} | Daily VWAP: ${vwap:.2f} (Distance: {distance_to_vwap:+.2f}%) | 5-min RSI: {rsi:.1f}")
                
                # Check Entry Triggers
                in_vwap_zone = -0.35 <= distance_to_vwap <= 0.35 # Retesting VWAP support within 0.35%
                rsi_oversold = 35.0 <= rsi <= 45.0 # Constructive pullback range
                
                print(f" -> Triggers: VWAP Zone={in_vwap_zone} (needs -0.35% to +0.35%) | RSI Range={rsi_oversold} (needs 35 to 45) | SPY Filter={spy_passed}")

                if in_vwap_zone and rsi_oversold and spy_passed:
                    buy_price = round(current_price, 2)
                    allocation = min(buying_power, risk_amount)
                    shares = int(allocation // buy_price)
                    
                    if shares <= 0:
                        print(f" -> [SKIP] Allocation limit (${allocation:.2f}) is too small to buy 1 share of {symbol} at ${buy_price:.2f}")
                        continue
                        
                    print(f" -> [BUY TRIGGER PASSED] Placing buy limit order for {shares} shares of {symbol} at ${buy_price:.2f}...")
                    if dry_run:
                        print("  [DRY RUN] Would submit buy limit order.")
                        continue
                        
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
                        reason=f"Leveraged ETF Scalp buy entry near VWAP for {symbol}.",
                        invalidation=""
                    )
                    try:
                        res = await client.execute_trade(plan)
                        if res.get("status") == "success":
                            print(f"SUCCESS: Placed buy limit order for {shares} shares of {symbol} at ${buy_price:.2f}")
                            buying_power -= (shares * buy_price)
                        else:
                            print(f"FAILED to place buy order: {res.get('error')}")
                    except Exception as e:
                        print(f"Exception during buy placement: {e}", file=sys.stderr)
                else:
                    print(f" -> [NO ENTRY] Triggers not met for {symbol}.")
            except Exception as e:
                print(f" -> Error analyzing {symbol}: {e}", file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(description="Strategy B: Leveraged ETF Scalper")
    parser.add_argument(
        "--tickers",
        type=str,
        default="TQQQ,SOXL",
        help="Comma-separated list of target ETFs to scalp"
    )
    parser.add_argument(
        "--risk-amount",
        type=float,
        default=75.0,
        help="Maximum capital allocation in USD per trade (default: $75.00)"
    )
    parser.add_argument(
        "--profit-target",
        type=float,
        default=1.5,
        help="Target profit percentage for limit sell orders (default: 1.5%%)"
    )
    parser.add_argument(
        "--stop-loss",
        type=float,
        default=1.0,
        help="Stop-loss percentage to exit programmatically (default: 1.0%%)"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run script in preview mode without executing trade orders"
    )

    args = parser.parse_args()
    ticker_list = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]

    try:
        asyncio.run(run_scalper(
            tickers=ticker_list,
            risk_amount=args.risk_amount,
            profit_target_percent=args.profit_target,
            stop_loss_percent=args.stop_loss,
            dry_run=args.dry_run
        ))
    except KeyboardInterrupt:
        print("\nScalper execution interrupted by user.")
    except Exception as e:
        print(f"\nScalper execution failed: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
