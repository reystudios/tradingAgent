# Project Genesis + Exodus Execution Guide

This document outlines the rules for executing buy/sell orders, setting stops, and profit targets.

## 1. Buy Order Execution
- **Order Type**: Always use **Limit Orders**. Do not use market orders to buy, to protect against bid-ask spreads and sudden slippage.
- **Limit Price**: Set the limit price at the current Ask price or within 0.05% of the latest Close price.
- **Timing**: New buys are only permitted between **9:45 AM and 3:30 PM ET**. Do not enter trades in the first 15 minutes or last 30 minutes of standard hours due to high volatility.
- **Position Tracking**: Immediately log all successfully filled buy orders by running:
  ```bash
  python3 ~/.claude/skills/genesis-exodus-scanner/scripts/ops.py buy-record '{"symbol": "<TICKER>", "qty": <QTY>, "price": <PRICE>}'
  ```

---

## 2. Protective Stops & Targets
Immediately upon fill of any position, you must establish the exit orders.

### A. Stop-Loss Placement
- **Standard Stop**: 3% below your entry execution price.
- **ATR Stop (Alternative)**: 1.5 * ATR (14-day) below the entry price if the stock has high volatility.
- **Execution**: If the stock is held in **whole shares**, place a Good-Til-Cancelled (GTC) Stop-Loss order in Robinhood immediately.
- **Fractional Shares**: Since Robinhood does not support GTC stops on fractional shares, the watcher task (`genesis-quick-check`) must monitor fractional positions intraday and trigger a market sell if the stop price is crossed.

### B. Profit-Taking Limit Orders
- **Standard Profit Target**: 6% above entry price (maintaining a 2:1 Reward-to-Risk ratio).
- **Placement**: Place a GTC Limit Sell order immediately upon fill at your target price.

---

## 3. Position Maintenance & Trailing
- **Breakeven Trailing**: If a position advances +3% from the entry price, adjust the stop-loss to the entry cost basis (breakeven) to eliminate downside risk.
- **Position Tracking Ledger**: When a position is closed, you must record the trade to the ledger:
  ```bash
  python3 ~/.claude/skills/genesis-exodus-scanner/scripts/ops.py ledger-add '{"symbol": "<TICKER>", "outcome": "<win|loss|stop>", "realized_pl": <PNL_CASH>, "realized_pct": <PNL_PCT>}'
  ```
- **Halt Trigger**: If the ledger records a consecutive loss streak (2 losses out of the last 3 closed trades), `ops.py` will trip the breaker. You must wait for manual reset via `ops.py ack-losses "<reason>"` before any new buys are allowed.
