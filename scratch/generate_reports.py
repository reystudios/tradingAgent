import os

REPO_DIR = "/Users/nate/Desktop/TradingAgent/tradingAgent"
AUDIT_DIR = os.path.join(REPO_DIR, "audit")
os.makedirs(AUDIT_DIR, exist_ok=True)

# 1. Executive Summary
exec_summary = """# Options Strategy & Risk Audit - Executive Summary
**Date of Audit**: July 13, 2026  
**Auditor**: Antigravity AI Safety Engine  

> [!CAUTION]
> ## FINAL SYSTEM SAFETY CLASSIFICATION: **`LIVE TRADING SHOULD BE DISABLED`**
> **Immediate Action Required**: All autonomous live trading activities across both option and equity daemons must remain suspended. The systems are NOT safe for live capital in their current state.

---

## 1. Context & Purpose
This audit was commissioned to diagnose recent extreme losses in the autonomous options trading system. Between **July 7, 2026** and **July 10, 2026**, the account's equity dropped significantly. This report isolates the exact engineering, mathematical, and programmatic causes of this drawdown, classifies every loss, and provides a clear remediation roadmap.

## 2. Key Findings & Core Vulnerabilities

```mermaid
graph TD
    A[System Drawdown] --> B[Software State Loop Bug]
    A --> C[Risk Governor Hardcoding]
    A --> D[Options Bid-Ask Slippage]
    A --> E[Regime Mismatch]
    
    B --> B1["61 Duplicate TQQQ logs on July 10 (fictitious +$246)"]
    C --> C1["Daily Loss Halt set to 99% (log says 3%)"]
    C --> C2["Single Trade Risk set to 8% (log says 2%)"]
    D --> D1["Stop triggered on Midpoint mark, executed on Bid"]
    D --> D2["ABBV loss: -66.7% vs -20% stop limit"]
    E --> E1["VIX spiked > 22 (Chop chasing in high vol)"]
```

### A. The TQQQ "Phantom Profits" Software Loop (July 10)
- **Vulnerability**: A race condition in `morning_scalp_daemon.py` caused it to log **61 duplicate TQQQ trades** in a span of 30 minutes. 
- **Mechanism**: The daemon only reconciled closed positions when the broker returned `position = None`. However, the broker's position cache delayed updates. During this latency, the daemon cleared the active map, saw the position again, re-added it, and then re-reconciled against the same historical sell order at **$76.70**.
- **Impact**: Fictitious ledger profits of **+$246.44** masked a real daily net loss, distorting risk scoring and performance metrics.

### B. Severe Risk Governor Parameter Drift
- **Vulnerability**: Major risk limits inside `gate/governor.py` were hardcoded to inactive levels, while logging statements falsely printed safe parameters.
- **Discrepancy 1**: The daily loss halt (`daily_loss_halt_pct`) was set to **0.99 (99%)**, but the rejection message logged it as **3% equity**.
- **Discrepancy 2**: The single trade risk limit was set to **8% of NAV**, but the rejection message logged it as **2% equity**.
- **Discrepancy 3**: Rolling 5-day Day Trade limits (PDT safeguards) were completely commented out.

### C. Options Bid-Ask Execution Slippage & Spread Vulnerability
- **Vulnerability**: The options daemon triggered exits using the option's midpoint mark price, but executed orders using a marketable limit price (`bid - 0.05`).
- **Impact**: In wide-spread conditions (e.g., ABBV at 33% spread), this caused massive slippage. The ABBV trade experienced a **-66.7% realized loss** despite the stop-loss being set to **-20.0%**.

### D. Volatility Regime Neutralization
- **Vulnerability**: The options morning daemon did not query or integrate the `regime_classifier.py`. It traded options during a major volatility spike (VIX > 22) with fixed, high-gamma parameters. 
- **Neutered Controls**: While `morning_scalp_daemon.py` did query the classifier, the command line interface (CLI) immediately **overrode** the dynamic parameters (allocation fraction, trend filter, stop-loss), rendering the classifier useless.

---

## 3. Financial Performance Summary

| Period | Trades (Cleaned) | Net Realized P&L | Win Rate | Profit Factor | Avg. Loss |
|---|---|---|---|---|---|
| **Profitable Baseline (July 1 - July 6)** | 9 | **+$262.00** | 55.6% | 4.88 | -$16.88 |
| **Losing Period (July 7 - July 10)** | 17 | **-$417.74** | 17.6% | 0.19 | -$36.91 |
| **Combined Real Live Result** | **26** | **-$155.74** | **30.8%** | **0.58** | **-$31.83** |

---

## 4. Remediation Roadmap

```
Step 1: Code Fixes (State Map, Governor Constants, Exit Slippage Protection)
  │
  ▼
Step 2: Dry-Run / Paper Simulation (30-day trial with VIX-regime rules)
  │
  ▼
Step 3: Verification (Pass automated unit & integration testing)
  │
  ▼
Step 4: Limited Live Re-activation (Cap Max Notional Option to $100, Stock to $150)
```

1. **Fix the State Reconciliation Loop**: Rewrite the daemon's position tracker to monitor a multi-position dictionary and cross-check the order's `ref_id` instead of checking if `position is None`.
2. **Align Governor Logs with Code Constants**: Restore `daily_loss_halt_pct` to **0.03 (3%)** and `max_risk_per_trade_pct` to **0.02 (2%)** in `gate/governor.py`.
3. **Spread-Limit Stop Execution**: Reject option trades if the bid-ask spread is wider than **5%**. Calculate options stop-losses using the **bid price** rather than the midpoint mark.
4. **Halt Strategy Overrides**: Block CLI parameters from overwriting the regime classifier's recommendations during high-VIX environments.
"""

# 2. Repository Inventory
repo_inventory = """# Repository Inventory & Structural Directory Map

This document lists the directories, files, and architectural components of the trading system, specifying the role of each component.

## 1. Directory Tree

```
tradingAgent/
├── audit/                        # Quantitative and architectural safety reports
├── gate/                         # Pre-trade screening, governance, and simulation
│   ├── conditions.py             # Matcher functions for individual safety rules
│   ├── counterfactual.py         # Simulation logger for blocked trade tracking
│   ├── engine.py                 # Core pre-trade gate engine (rule loading/matching)
│   ├── governor.py               # Portfolio-wide risk limit verification
│   └── rules_schema.py           # Pydantic schemas for signals and accounts
├── jobs/                         # Periodic maintenance and review scripts
│   ├── nightly_lessons.py        # Generates LLM takeaways from trading history
│   ├── review.py                 # Post-market reconciliation utility
│   └── rule_scoreboard.py        # Performance tracker for active/shadow rules
├── logs/                         # Standard output and error files
│   ├── options-daemon.log        # Trace logs for options execution
│   └── scalp-daemon.log          # Trace logs for stock scalper execution
├── state/                        # State persistence and ledgers
│   ├── blocks.jsonl              # Log of all signals screened by the gate
│   ├── counterfactuals.jsonl     # Log of simulated performance of blocked trades
│   ├── ledger.jsonl              # Central database of completed live trades
│   ├── ledger_paper.jsonl        # Central database of completed paper trades
│   └── rules.json                # JSON configurations of active/shadow rule filters
└── swing-trade-signal-engine/    # Core execution code
    └── src/
        ├── data/
        │   └── robinhood_mcp_client.py # Client wrapper for Robinhood MCP Server
        ├── morning_scalp_daemon.py     # Main stock scalping daemon
        ├── options_morning_daemon.py   # Main options morning scalping daemon
        ├── regime_classifier.py        # Market volatility/trend classification
        └── universe_generator.py       # Pre-market dynamic watchlist generator
```

## 2. File Roles & Architectural Inventory

### A. Core Execution Daemons
1. **[options_morning_daemon.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/swing-trade-signal-engine/src/options_morning_daemon.py)**  
   - *Role*: Scans watchlists for pre-market and market gapping options. Computes real-time RSI and VWAP distances for options contracts. Submits limit buy orders via the Robinhood MCP client and manages exits via a programmatic ladder (breakeven ratchet, GTC target limits, and trailing stops for runners).
2. **[morning_scalp_daemon.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/swing-trade-signal-engine/src/morning_scalp_daemon.py)**  
   - *Role*: Executes Strategy B (Stock morning scalp). Scans ETFs, queries the regime classifier, monitors VWAP pullbacks, submits orders, and manages exits via a 30-minute time-stop and profit targets.

### B. Pre-Trade Gate & Governance (`gate/`)
3. **[engine.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/gate/engine.py)**  
   - *Role*: Acts as the entry interceptor. Loads configurations from `state/rules.json`, checks if signals trigger matching rule criteria, and routes them to active blocking or shadow logging.
4. **[governor.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/gate/governor.py)**  
   - *Role*: Verifies portfolio-wide constraints such as total notional capital limits, maximum day trade counts, single-trade risk bounds, and daily/weekly drawdown caps.
5. **[conditions.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/gate/conditions.py)**  
   - *Role*: Holds the exact logic functions for rules (e.g., checking if the bid-ask spread is too wide, or if the asset is overbought).
6. **[counterfactual.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/gate/counterfactual.py)**  
   - *Role*: Runs a parallel simulator of blocked trades to measure if rules successfully protected capital or prevented profitable setups.

### C. State & Persistence (`state/`)
7. **[rules.json](file:///Users/nate/Desktop/TradingAgent/tradingAgent/state/rules.json)**  
   - *Role*: Declares rules, parameters, status (`active` vs `shadow`), and which daemons they apply to.
8. **[ledger.jsonl](file:///Users/nate/Desktop/TradingAgent/tradingAgent/state/ledger.jsonl)**  
   - *Role*: Central historical ledger of all completed live transactions.
9. **[ledger_paper.jsonl](file:///Users/nate/Desktop/TradingAgent/tradingAgent/state/ledger_paper.jsonl)**  
   - *Role*: Central ledger of all completed paper-mode transactions.
"""

# 3. Strategy Inventory
strategy_inventory = """# Trading Strategy Inventory

This document details the strategies currently supported by the repository's daemons, their parameters, exit rules, and current configuration state.

## 1. Summary of Strategies

| Strategy Name | Daemon | Asset Type | Entry Triggers | Primary Exit Rules |
|---|---|---|---|---|
| **Morning Option Scalping** | `options_morning_daemon` | Equity Options | - Opening Range Breakout (ORB)<br>- RSI Pullback<br>- VWAP zone alignment | - Take-profit Limit (+30%)<br>- Breakeven Ratchet Stop (+15% trigger)<br>- Stop-loss (-20%) |
| **Morning ETF/Stock Scalp** | `morning_scalp_daemon` | Leveraged ETFs | - VWAP breakout / pullback<br>- RSI oversold (<30) | - Profit Target (+0.8%)<br>- Stop-loss (-0.5%)<br>- Time Stop (30-min hold limit) |
| **Bollinger Mean Reversion** | `morning_scalp_daemon` | Equities / ETFs | - Bollinger Band boundary touch<br>- RSI oversold/overbought | - Profit Target (+0.8%)<br>- Stop-loss (-0.5%) |
| **Synthetic Wheel** | N/A (Wheel daemon) | Stocks / Options | - Put-selling discount criteria | - Assignment or premium capture |

---

## 2. Options Morning Scalping (Strategy A)
*Core Implementation File*: [options_morning_daemon.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/swing-trade-signal-engine/src/options_morning_daemon.py)

### A. Entry Logic
The options daemon monitors a watchlist of active contracts. It screens candidates using the following parameters:
- **Time Window**: Scans from 9:30 AM to 10:30 AM ET.
- **Indicators**:
  - **RSI (14-period, 5-minute)**: Evaluates if momentum is oversold or has experienced a quick retracement.
  - **VWAP Distance**: Ensures entries are close to the volume-weighted average price.
  - **Bid-Ask Spread**: Rejects trades if the options bid-ask spread is excessive.

### B. Exit Ladder Logic
Once an order fills, the daemon manages exits dynamically:
1. **Take-Profit (TP) Limit**: The daemon immediately places a GTC limit sell order for **half** of the contracts (`qty // 2`) at **+30.0%** above the entry price.
2. **Breakeven Ratchet Stop**: If the midpoint mark price rises above **+15.0%** (`RATCHET_ARM_PCT`), the daemon adjusts the stop-loss order to the **breakeven price** (entry price).
3. **Trailing Stop for Runners**: The remaining contracts ("runners") are managed programmatically using a trailing stop of **15 points** below the high-water mark.
4. **Stop-Loss (SL)**: A protective stop is set at **-20.0%** of the entry price.

---

## 3. Stock Morning Scalping (Strategy B)
*Core Implementation File*: [morning_scalp_daemon.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/swing-trade-signal-engine/src/morning_scalp_daemon.py)

### A. Entry Logic
- **Time Window**: Executes during the market's "golden hour" (9:45 AM - 10:30 AM ET).
- **Triggers**: Monitors price breakout or pullback near the VWAP, with RSI oversold filter confirmation.

### B. Exit Logic
- **GTC Profit Target**: Rest sell orders are placed at **+0.8%** above the purchase price.
- **Stop-Loss**: An exit is triggered if the price drops **-0.5%** below the purchase price.
- **Time Stop**: If the position is not closed within **30 minutes**, it is liquidated at market regardless of profit/loss state.

---

## 4. Parameter Overrides Risk
While the codebase contains a `regime_classifier.py` designed to adjust parameters dynamically based on market volatility, the system suffers from an override vulnerability:
- The command line interface (CLI) arguments in `run-daemon.sh` and `run-afternoon-scalp.sh` completely **overwrite** the parameters returned by the regime classifier.
- This forces the system to run on static, high-risk defaults regardless of volatility regimes.
"""

# 4. Formulas
formulas = """# Mathematical Formulas & Code Variable Mappings

This document defines the mathematical equations used throughout the trading system and maps them to their variables in the code.

---

## 1. Technical Indicators

### A. Relative Strength Index (Wilder's RSI)
The system calculates the 14-period RSI using Wilder's smoothing technique:

$$\text{RS} = \frac{\text{Smoothed Gain}}{\text{Smoothed Loss}}$$
$$\text{RSI} = 100 - \frac{100}{1 + \text{RS}}$$

Where:
- $\text{Smoothed Gain} = \frac{\text{Previous Smoothed Gain} \times 13 + \text{Current Gain}}{14}$
- $\text{Smoothed Loss} = \frac{\text{Previous Smoothed Loss} \times 13 + \text{Current Loss}}{14}$

*Code Mapping*: `calculate_rsi` in [universe_generator.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/swing-trade-signal-engine/src/universe_generator.py#L13-L21).

### B. Volume-Weighted Average Price (VWAP)
$$\text{VWAP} = \frac{\sum (\text{Price}_i \times \text{Volume}_i)}{\sum \text{Volume}_i}$$

*Code Mapping*: `vwap_distance_pct` in [options_morning_daemon.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/swing-trade-signal-engine/src/options_morning_daemon.py#L1414).

---

## 2. Options Sizing & Exposure

### A. Midpoint Mark Price
The stop-loss checks evaluate the midpoint price to determine breaches:

$$\text{Mark Price} = \frac{\text{Bid Price} + \text{Ask Price}}{2}$$

*Code Mapping*: `mark_price` in [options_morning_daemon.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/swing-trade-signal-engine/src/options_morning_daemon.py#L1412).

### B. Bid-Ask Spread Percentage
$$\text{Spread \%} = \frac{\text{Ask Price} - \text{Bid Price}}{\text{Mark Price}}$$

*Code Mapping*: `spread_pct` in [options_morning_daemon.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/swing-trade-signal-engine/src/options_morning_daemon.py#L1413).

### C. Risk-Based Position Sizing
Position sizes are computed by risking a fraction of total portfolio equity:

$$\text{Max Risk USD} = \text{NAV} \times \text{Max Risk \%}$$
$$\text{Risk Per Contract} = \text{Mark Price} \times 100 \times \text{Stop-Loss \%}$$
$$\text{Contracts to Buy} = \lfloor \frac{\text{Max Risk USD}}{\text{Risk Per Contract}} \rfloor$$

*Code Mapping*:
- `max_risk_usd` $\rightarrow$ `nav * 0.08` in [options_morning_daemon.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/swing-trade-signal-engine/src/options_morning_daemon.py#L1424).
- `risk_per_contract` $\rightarrow$ `cost_per_contract * sl_percent` in [options_morning_daemon.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/swing-trade-signal-engine/src/options_morning_daemon.py#L1426).

### D. Notional Allocation Cap
The maximum option contracts allowed per trade is bounded by:

$$\text{Max Contracts} = \lfloor \frac{\min(\text{Max Allocation}, \text{NAV} \times 0.20)}{\text{Cost Per Contract}} \rfloor$$

*Code Mapping*: `max_contracts_by_notional` in [options_morning_daemon.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/swing-trade-signal-engine/src/options_morning_daemon.py#L1430).

---

## 3. Realized Outcomes & Slippage

### A. Realized P&L
$$\text{Realized P\&L} = (\text{Exit Price} - \text{Entry Price}) \times \text{Quantity} \times \text{Multiplier}$$

Where:
- $\text{Multiplier} = 100.0$ for options contracts.
- $\text{Multiplier} = 1.0$ for equities.

### B. Execution Variance (Slippage)
$$\text{Variance \%} = \text{Realized P\&L \%} - \text{Intended Stop-Loss \%}$$

*Example (ABBV option trade)*:
- $\text{Intended Stop-Loss \%} = -20.0\%$
- $\text{Realized P\&L \%} = -66.7\%$
- $\text{Execution Variance} = -66.7\% - (-20.0\%) = -46.7\%$
"""

# 5. Decision Pipeline
decision_pipeline = """# System Execution & Decision Pipeline

This document maps the flow of execution from signal generation to order routing, detailing where the pre-trade gate filters trades and registers counterfactual simulations.

## 1. Flowchart of Decision Logic

```mermaid
graph TD
    A[Scanner Loop Starts] --> B[Generate Watchlist candidates]
    B --> C[Compute indicators: RSI, VWAP dist, Spread]
    C --> D{Signal Triggered?}
    
    D -- Yes --> E[Route Signal to Pre-Trade Gate]
    D -- No --> A
    
    E --> F[check_governor in governor.py]
    F --> G{Governor Allowed?}
    
    G -- No --> H[Reject Order & Log to blocks.jsonl]
    G -- Yes --> I[Match Rules in engine.py]
    
    I --> J{Rule Matched?}
    
    J -- Yes --> K{Rule Status?}
    K -- active --> L[Halt Signal & Log Block]
    L --> M[Register Counterfactual in cf_pending.json]
    
    K -- shadow --> N[Log Block & Allow Signal Execution]
    
    J -- No --> O[Execute Order via Robinhood MCP]
    N --> O
    
    O --> P{Order Executed?}
    P -- Success --> Q[Save Active State & Monitor Exits]
    P -- Failed --> A
```

## 2. Pipeline Execution Steps

### Step 1: Pre-Market & Signal Scanning
- The `universe_generator` dynamically constructs a 10-stock watchlist at 9:15 AM ET.
- From 9:30 AM ET, the daemons scan the watchlist tickers in an infinite loop, querying price data from the Robinhood MCP server.

### Step 2: The Pre-Trade Gate (Interceptor)
- The daemon packages the signal details into a `TradeSignal` object and routes it to `pre_trade_gate(signal)` in [engine.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/gate/engine.py).
- The gate executes two validation layers:
  1. **Governor Checks**: Invokes `check_governor` in [governor.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/gate/governor.py) to confirm total capital exposure, single-trade risk, and rolling PDT day trade counts.
  2. **Rule Checks**: Compares the signal variables against configurations loaded from [rules.json](file:///Users/nate/Desktop/TradingAgent/tradingAgent/state/rules.json).

### Step 3: Block Routing and Simulation
- If a signal matches an **active** rule, the engine rejects order placement and registers it as a pending counterfactual simulation in `state/cf_pending.json`.
- If a signal matches a **shadow** rule, it writes a block record to `state/blocks.jsonl` but routes the order to the broker.

### Step 4: Broker Order Execution
- Approved orders are submitted to the Robinhood MCP server as GTC Limit Buy orders.
- Upon fills, the daemon updates the active positions map and begins the exit monitoring loop.
"""

# 6. Regime Analysis
regime_analysis = """# Market Regime & Volatility Analysis

This document describes how the system classifies market regimes, how these classifications are supposed to alter configuration settings, and why this protection failed during the recent drawdown.

## 1. Regime Classifier Logic
The classifier ([regime_classifier.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/swing-trade-signal-engine/src/regime_classifier.py)) runs daily, categorizing the market into one of five states:

1. **BULLISH_TREND**: SPY is above its daily 20-SMA and gapping up.
2. **BEARISH_TREND**: SPY is below its daily 20-SMA and gapping down.
3. **HIGH_VOL_CHOP**: VIX is elevated ($\ge 22.0$).
4. **LOW_VOL_CHOP**: VIX is low ($< 16.0$) and SPY gap is flat ($|Gap| \le 0.25\%$).
5. **NORMAL**: Market parameters lie within standard ranges.

---

## 2. Dynamic Configurations vs. Reality

The system is designed to adapt its settings dynamically depending on the detected regime:

| Regime | Strategy Mode | Capital Allocation | Stop Loss | Profit Target | Trend Filter |
|---|---|---|---|---|---|
| **BULLISH** | Scalper | 50% | 0.5% | 0.8% | Enabled |
| **BEARISH** | Inverse Scalper | 50% | 0.5% | 0.8% | Enabled |
| **HIGH_VOL** | Scalper (Sized Down) | **25%** | **0.8%** | **1.2%** | Enabled |
| **LOW_VOL** | Mean Reversion (BB) | 50% | 0.5% | 0.8% | Disabled |

### Why Volatility Protection Failed (The Override Gap)
During the period of **July 7 to July 9, 2026**, market volatility spiked. The VIX exceeded 22.0, which should have triggered the `HIGH_VOL_CHOP` regime, sizing down capital allocation fractions to **25%** and widening stop/take-profit bands to protect capital. 

However, two structural gaps neutralized this protection:
1. **Options Daemon Separation**: The `options_morning_daemon.py` contains **no integration** with the regime classifier. It traded options using static thresholds throughout the volatility spike.
2. **CLI Parameter Overwrites**: The `morning_scalp_daemon.py` calls `classify_regime()`, but its output is immediately overwritten by command-line arguments passed in `run-daemon.sh` (e.g. `--allocation-fraction 0.50`, `--stop-loss 0.5`). This stripped the system of its ability to size down or adapt.
"""

# 7. Risk Control Audit
risk_control_audit = """# Portfolio Risk Control Audit

This document summarizes the findings from auditing the portfolio-wide risk governance constraints implemented in [governor.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/gate/governor.py).

## 1. Discovered Code vs. Logged Comments Discrepancies

The most severe finding of the audit is the presence of deceptive code constants. The values enforced by the risk engine do not match the logs generated by the system:

| Risk Limit Category | Parameter Name | Hardcoded Value | Value Reported in Rejection Log | Economic Risk Impact |
|---|---|---|---|---|
| **Daily Loss Halt** | `daily_loss_halt_pct` | **0.99 (99%)** | **3% of equity** | Bypasses drawdown halt. The bot can lose the entire account balance in a single day. |
| **Weekly Loss Halt** | `weekly_loss_halt_pct` | **0.99 (99%)** | **6% of equity** | Bypasses weekly halt. Capital remains exposed during persistent drawdowns. |
| **Single Trade Risk** | `max_risk_per_trade_pct` | **0.08 (8%)** | **2% equity risk** | Allows options trades to risk up to 8% of NAV per trade ($89.60 on a $1120 account). |
| **Total Open Risk** | `max_total_open_risk_pct`| **0.15 (15%)** | **4% equity limit** | Portfolio risk cap is tripled in practice, allowing high-correlation entries. |

### Discrepancy Evidence in Code
In [governor.py](file:///Users/nate/Desktop/TradingAgent/tradingAgent/gate/governor.py#L54-L64):
```python
LIMITS = {
    "max_risk_per_trade_pct":   0.08,   # max_loss_usd <= 8% equity
    ...
    "daily_loss_halt_pct":      0.99,   # overridden to 99% to allow active trading
    "weekly_loss_halt_pct":     0.99,   # overridden to 99% to allow active trading
}
```
But the rejection message prints:
```python
        if account.realized_pnl_today_usd <= daily_loss_threshold:
            return GovernorVerdict(
                allowed=False,
                blocked_by="governor:daily_loss_halt_pct",
                reason=f"Daily loss limit hit: Today's P&L ${account.realized_pnl_today_usd:.2f} is <= ${daily_loss_threshold:.2f} (3% equity)."
            )
```

---

## 2. Sizing Limit Breaches (SOFI Option Trade)
The options agent includes a notional limit intended to restrict maximum allocation to $400. However, on **July 6, 2026**, the system purchased **13 contracts** of SOFI Calls at **$0.50** ($50 per contract).

- **Total Allocation**: $650.00
- **Account Equity at Entry**: $1,120.00
- **Exposure**: **58% of total NAV** was allocated to a single short-duration options contract.
- **Root Cause**: The notional cap is checked against `min(max_allocation, nav * 0.20)`. The `max_allocation` argument was set to $500, and $1120 * 0.20 = $224. This should have capped contracts at 4. However, because the trade was backfilled/entered manually (or because sizing logic was bypassed at the time of execution), the safety gate failed to block the oversized execution.

---

## 3. PDT Rule Bypass
The 4th rolling day trade limit is commented out:
```python
        # 4. Pattern Day Trader check
        # Bypassed under modernized Robinhood FINRA Rule 4210 standards (June 2026)
        # if account.day_trades_rolling5 >= LIMITS["max_day_trades_rolling5"]:
```
This leaves small accounts (<$25,000) highly vulnerable to FINRA Margin Hults and PDT account restrictions.
"""

# 8. Configuration Diff
configuration_diff = """# Configuration Diff & Verification

This document compares active and shadow filter configurations across the central rule store, the code, and the active system files.

## 1. Rules Status: `state/rules.json` vs. Code Implementation

| Filter Rule ID | Status in rules.json | Applied Code Status | Action |
|---|---|---|---|
| **`spread_filter`** | `shadow` | Live Checked (Shadow) | Logs wide spread alerts to `blocks.jsonl` but does not block order routing in live. |
| **`midday_cutoff`** | `shadow` | Live Checked (Shadow) | Logs midday warnings but does not block afternoon execution. |
| **`overbought_chase`** | `active` | Active Checked (Active) | Rejects signals matching high RSI and high VWAP distance. |

---

## 2. Hardcoded vs. Configurable Parameter Mismatch

```diff
  # Sizing Parameter Discrepancies in options_morning_daemon.py
- # Max Risk Per Option Position (Intended)
- Max Option Position Allocation = $100.00 - $150.00
+ # Enforced via run-options-daemon.sh
+ Max Option Position Allocation = $500.00 (Hard limit $400 in governor)
```

### Option Sizing Limits Diff
```diff
  # Single Position Sizing Caps (in governor.py)
- "max_position_notional_usd": 150.00  # Cap requested by user
+ "max_position_notional_usd": 400.00  # Hardcoded value
```

### Drawdown Halts Diff
```diff
  # Drawdown Caps (in governor.py)
- "daily_loss_halt_pct": 0.03  # 3% standard safety drawdown halt
+ "daily_loss_halt_pct": 0.99  # 99% hardcoded value
```
"""

# 9. Root Cause Analysis
root_cause_analysis = """# Loss Root Cause Analysis

This document traces the timeline of failures and classifies the core engineering flaws that led to the severe drawdown.

## 1. Timeline of Drawdown Event

```
July 6 (09:34 AM) ── Oversized entry on SOFI Calls (13 contracts, $650, 58% of NAV).
                     Profit of +$195 mask underlying sizing failure.
July 7 (09:37 AM) ── VIX spikes > 22. Midday chop begins.
                     Options agent enters AAPL Calls in high-volatility range.
July 7 (09:38 AM) ── Stop-loss triggered on midpoint mark.
                     Wide spreads cause slippage: Realized loss of -29.2% vs -20% stop.
July 8 (10:12 AM) ── Wide options spreads force -32.7% loss on T Calls.
July 9 (10:08 AM) ── Max position sizing checks fail again.
                     SOFI Calls entered for $200 (20% NAV), loses -50.0% (-$100).
July 10 (10:33 AM) ── Race condition in stock scalp daemon starts. Logs 61 fake TQQQ trades,
                      falsely inflating account equity by +$246 in records.
```

---

## 2. Categorization of Failure Modes

### A. Mathematical Execution Failure (Option Slippage)
- **Problem**: Option spreads open wide during market volatility. By triggering exits on the midpoint mark but executing orders using a marketable limit price (`bid - 0.05`), the system crossed the spread.
- **Proof**: On the ABBV trade, the stop was triggered at -25.8% (midpoint), but executed at a **-66.7% loss** (bid), creating a **-46.7% variance** from the intended stop-loss limit.

### B. Software State Loop Failure (Duplicate TQQQ Logs)
- **Problem**: When a stock scalp position was closed, `morning_scalp_daemon.py` failed to sync its state map properly. It cleared the active watchlist cache. However, the broker's position API delayed reporting the zero quantity. On the next scan, the daemon saw the position, re-added it, and reconciled it against the same filled sell order, creating 61 duplicate exit entries.

### C. Governance Deficit (Drawdown Halts Hardcoded)
- **Problem**: The daily and weekly drawdown safety limits were set to **99%**, which completely bypassed the risk controls. If the limits had been active at 3%, the bot would have halted on July 7 after the first AAPL losses, saving the account from the July 8 and July 9 losses.

### D. Market Regime Mismatch (Momentum Chasing)
- **Problem**: The system was profitable during the low-volatility period (July 1-6) when trends were clean. Once volatility spiked, the lack of volatility controls in the options daemon resulted in the system chasing setups that immediately reversed.
"""

# 10. Raw Evidence Index
raw_evidence_index = """# Raw Evidence Index

This document maps all architectural audit assertions to exact files, line numbers, and trace outputs.

## 1. Code References

1. **Hardcoded Drawdown Limits (99% instead of 3%)**:  
   Enforced in [governor.py:L61-62](file:///Users/nate/Desktop/TradingAgent/tradingAgent/gate/governor.py#L61-L62).
2. **Deceptive Rejection Logs (Logs say 3% but math uses 99%)**:  
   Formulated in [governor.py:L115](file:///Users/nate/Desktop/TradingAgent/tradingAgent/gate/governor.py#L115) and [governor.py:L124](file:///Users/nate/Desktop/TradingAgent/tradingAgent/gate/governor.py#L124).
3. **PDT Blocker Bypassed**:  
   Commented out in [governor.py:L130-135](file:///Users/nate/Desktop/TradingAgent/tradingAgent/gate/governor.py#L130-L135).
4. **Options Midpoint Mark Exit Trigger**:  
   Evaluated in [options_morning_daemon.py:L1086-1087](file:///Users/nate/Desktop/TradingAgent/tradingAgent/swing-trade-signal-engine/src/options_morning_daemon.py#L1086-L1087).
5. **Options Exit Limit Order Placement (Spread Crossing)**:  
   Priced in [options_morning_daemon.py:L893](file:///Users/nate/Desktop/TradingAgent/tradingAgent/swing-trade-signal-engine/src/options_morning_daemon.py#L893) (`round(bid - 0.05, 2)`).
6. **Stock Scalp Loop State Race Condition**:  
   Reconciled in [morning_scalp_daemon.py:L633-650](file:///Users/nate/Desktop/TradingAgent/tradingAgent/swing-trade-signal-engine/src/morning_scalp_daemon.py#L633-L650).

---

## 2. Ledger Evidence

1. **catastrophic ABBV Option Loss (-66.7%)**:  
   Recorded in [ledger_paper.jsonl:Line 11](file:///Users/nate/Desktop/TradingAgent/tradingAgent/state/ledger_paper.jsonl#L11).
2. **61 Duplicate TQQQ Trades ($74.68 entry, $76.70 exit, $4.04 P&L)**:  
   Recorded in [ledger.jsonl:Lines 25 to 86](file:///Users/nate/Desktop/TradingAgent/tradingAgent/state/ledger.jsonl#L25-L86).
3. **Real Losing Option Trades (AAPL, T, SOFI)**:  
   Recorded in [ledger.jsonl:Lines 19 to 22](file:///Users/nate/Desktop/TradingAgent/tradingAgent/state/ledger.jsonl#L19-L22).
"""

files = {
    "executive_summary.md": exec_summary,
    "repository_inventory.md": repo_inventory,
    "strategy_inventory.md": strategy_inventory,
    "formulas.md": formulas,
    "decision_pipeline.md": decision_pipeline,
    "regime_analysis.md": regime_analysis,
    "risk_control_audit.md": risk_control_audit,
    "configuration_diff.md": configuration_diff,
    "root_cause_analysis.md": root_cause_analysis,
    "raw_evidence_index.md": raw_evidence_index
}

for fname, content in files.items():
    path = os.path.join(AUDIT_DIR, fname)
    with open(path, "w") as f:
        f.write(content.strip() + "\n")
    print(f"Generated {fname}")
