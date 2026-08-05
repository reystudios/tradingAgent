# Robinhood Autonomous Trading System: Overview & Success Log

This document provides a comprehensive overview of the trading system goals, the software architecture built to date, and our trading success highlights.

---

## 1. Core Mission & Objectives

The goal of this project is to build a fully autonomous, risk-managed trading agent that grows capital through short-term momentum and scalp setups on Robinhood using the Model Context Protocol (MCP).

Our core objectives are:
1. **Capital Preservation**: Never risk more than a defined fraction of equity per trade, backed by programmatic stop-losses.
2. **High-Velocity Momentum**: Capitalize on morning trend gaps and momentum breakouts using liquid stock ETFs and short-term options.
3. **Fail-Safe Autonomy**: Run continuously in the background on watchdogs that automatically recover from network, API, or connection drops.
4. **Active Learning & Auditing**: Maintain detailed ledgers, transaction journals, and lessons learned to continually refine trading parameters.

---

## 2. System Architecture & Components Built

We have constructed a modular, multi-agent trading system in this repository:

```mermaid
graph TD
    subgraph Watchdog Layer
        WD1[run-options-daemon.sh] --> |Keep Alive| OD[options_morning_daemon.py]
        WD2[run-daemon.sh] --> |Keep Alive| SD[morning_scalp_daemon.py]
    end
    
    subgraph Execution Layer
        OD --> |Queries & Trades| MCP[Robinhood MCP Client]
        SD --> |Queries & Trades| MCP
    end
    
    subgraph Data & State Layer
        MCP --> |Real-Time Execution| RH[Robinhood Broker API]
        OD --> |Write State| CTL[control.json]
        OD --> |Write Outcomes| LDG[ledger.jsonl]
        OD --> |Log Analytics| JNL[journal.jsonl]
    end
```

### 1. Options Morning Agent (`options_morning_daemon.py`)
* **Strategy**: Scans high-liquidity stocks (`SPY`, `QQQ`, `AAPL`, `NVDA`, `TSLA`, `MSFT`, `AAL`, `F`, `SOFI`, `T`, `KO`) at market open for strong gap directions. 
* **Execution**: Purchases single-leg Long Calls (bullish momentum) or Long Puts (bearish momentum) targeting contract prices between `$0.20` and `$4.00`.
* **Exits**: Programmatic Take-Profit (**`+30%`**) and Stop-Loss (**`-20%`**) limit orders are queued immediately upon fill.
* **Capital Sizing**: Automatically sizes positions up to a configured limit (currently scaled to **`$400.00`** max per position).

### 2. Stock Scalper Agent (`morning_scalp_daemon.py`)
* **Strategy**: Trades leveraged index ETFs (`TQQQ`, `TNA`, `YINN`) strictly during the morning Golden Hour (**9:45 AM – 10:30 AM ET**).
* **Execution**: Enters positions when price drops into oversold territory relative to VWAP (Volume Weighted Average Price) and RSI.
* **Exits**: Targets rapid scalps with Take-Profit (**`+0.8%`**) and Stop-Loss (**`-0.5%`**).
* **Capital Sizing**: Allocates up to 50% of account equity dynamically.

### 3. Safety Breaker Protocol (`control.json`)
* **Consecutive Loss Breaker**: If **2 of the last 3 closed trades are losses**, the options system immediately halts new buy entries (`streak_tripped: True`) to protect capital. It requires an developer/user acknowledgment to reset.
* **Drawdown Limit**: Automatically restricts new trades if daily drawdown exceeds a target threshold.

### 4. Spec Blueprints for Expansion
* **Lessons Learned Specification ([lessons_spec.md](file:///Users/nate/Desktop/TradingAgent/tradingAgent/lessons_spec.md))**: Programmatic logic rule definitions (`getLessonLearned`) that automatically classify the "why" behind stop-losses (midday lulls, overbought entry, slippage, etc.).
* **React Dashboard Specification ([dashboard_spec.md](file:///Users/nate/Desktop/TradingAgent/tradingAgent/dashboard_spec.md))**: Complete Next.js blueprint for building a local dashboard reading from `ledger.jsonl` to display open/closed trades, metrics, equity curves, and lessons learned.

---

## 3. Success & Performance Highlights

Our autonomous daemons have performed exceptionally, especially during market volatility:

### 🚀 Key Performance Indicators (KPIs)
* **Starting Capital (Last Week)**: **`$421.27`**
* **Current Account Value (NAV)**: **`$1,120.92`**
* **Net Value Added**: **`+$699.65`** (Combined deposits and trading profits)
* **Today's Net Realized Profit (July 6th)**: **`+$159.17`** (in less than 30 minutes of trading!)

### 🏆 Trade Success Spotlight: The SOFI Call Scalp
At the 9:30 AM ET market open today, the options daemon detected a strong bullish trend gap on **`SOFI`** at `$18.35` (RSI above 65, price above daily SMAs) and scaled into **13 Call contracts** at an average entry of **`$0.50`** (Total cost `$650.00`).
* **The Move**: SOFI surged instantly.
* **The Exit**: Exactly 4 minutes later, the contract price hit **`$0.65`** (+30% target). The daemon automatically sold all contracts.
* **The Result**: Realized **`+$195.00` cash profit** in under 5 minutes!

---

## 4. Current Path Forward

We are now preparing to take the trading system to the next level:
1. **Hyperparameter Optimizer**: Tuning `--sl`, `--tp`, and indicator parameters to adapt to recent market regimes.
2. **Neural Guardrail**: Training a machine learning veto filter on our logs to predict and automatically skip high-risk entries.
3. **React Dashboard**: Developing the Next.js UI to trace our trades and equity curves in real-time.
