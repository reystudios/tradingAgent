# Specification: Real-Time Trading Agent Dashboard (React)

This document provides a complete specification for building a local dashboard UI to track the trades, performance, and decision logs of our automated Stock Scalp and Options daemons. 

Provide this file to your UI Developer Agent.

---

## 1. Project Architecture & Setup

Because the data is stored in local filesystem log files (`.jsonl` files), a standard client-only React app cannot access them directly due to browser security restrictions. 

### **Recommended Tech Stack:**
* **Framework**: **Next.js (App Router)** with TypeScript.
  * *Why*: Next.js allows writing simple API routes (Node.js backend) to read local files directly from the computer's hard drive and serve them to a beautiful React frontend.
* **Styling**: **Tailwind CSS** (curated sleek dark mode, glassmorphism, and smooth animations).
* **Charts**: **Recharts** (to plot the account balance curve).
* **Icons**: **Lucide React**.

---

## 2. Local Data Sources (Crucial File Paths)

The developer agent must implement local Node.js filesystem (`fs`) readers to parse the following files. Since they are `.jsonl` (JSON Lines) files, read them line-by-line and parse each line as JSON.

### **Data Source A: Options Trading Agent**
* **State Directory**: `/Users/nate/.claude/skills/options-morning-agent/state`
* **Journal Logs File**: `journal.jsonl` (contains entry reasons and exit trigger details)
  * *Example Entry (Buy)*: 
    `{"action": "options_buy", "symbol": "AAPL", "option_id": "9e48fb57...", "qty": 1, "price": 1.95, "dte": 4, "type": "call", "strike": 300.0, "reason": "Bullish: Price $298.21 is above daily SMA-20/50 and RSI_5m=76.3 >= 45.", "timestamp": "2026-07-02T09:35:12"}`
  * *Example Exit*: 
    `{"action": "options_exit", "symbol": "AAPL", "option_id": "9e48fb57...", "qty": 1, "entry": 1.95, "exit": 2.59, "pnl_usd": 64.0, "pnl_pct": 32.82, "reason": "Take-Profit limit hit (+32.8% >= +30.0%)", "timestamp": "2026-07-02T09:39:38"}`
* **Ledger File**: `ledger.jsonl` (summarizes closed trades)
  * *Example Line*: 
    `{"symbol": "AAPL", "realized_pl": 64.0, "realized_pct": 32.82, "entry_price": 1.95, "exit_price": 2.59, "contracts": 1, "setup": "Take-Profit limit hit", "timestamp": "2026-07-02T09:39:38"}`

### **Data Source B: Stock Scalping Agent**
* **State Directory**: `/Users/nate/.claude/skills/genesis-exodus-scanner/state`
* **Ledger File**: `ledger.jsonl` (contains closed stock scalp trades)
  * *Example Line*:
    `{"symbol": "TQQQ", "outcome": "stop", "realized_pl": -0.47, "realized_pct": -0.63, "timestamp": "2026-06-29T10:17:06"}`

### **Data Source C: Baseline NAV / Balance History**
* **Options Baseline**: `/Users/nate/.claude/skills/options-morning-agent/state/nav_baseline.json`
* **Stock Scalper Baseline**: `/Users/nate/.claude/skills/genesis-exodus-scanner/state/nav_baseline.json`
  * *Note*: Calculate the historical balance trajectory by taking the initial starting capital ($250.00) and adding/subtracting cumulative `realized_pl` sequentially from the chronological transaction records.

---

## 3. Core UI Dashboard Features

### **A. Main KPI Dashboard Panel**
* **Total Account Value (NAV)**: Current cash balance + active positions value.
* **Total Net Profit ($ / %)**: Cumulative realized gains/losses across all assets.
* **Win Rate (%)**: Total number of winning trades / total trades.
* **Trade Breakdown Stats**: Total Option Trades vs. Total Stock Scalps.

### **B. Chronological Performance Chart**
* Use **Recharts** to draw a beautiful area/line chart representing the account balance growth over time.
* Key milestones to plot on the chart:
  * Start: $250.00 (June 19th)
  * Dip: $239.00 (Drawdowns)
  * Option Surge: $315.28 (July 1st/2nd)
  * Current: $421.27 (New capital injection + realized profit)

### **C. Completed Trades View (Wins vs. Losses)**
For every closed position, the UI should group the `options_buy` and `options_exit` records matching them by **`option_id`**.
For each trade, display:
1. **Trade Summary**: Symbol, Option Type (Call/Put), Strike, Quantity, Duration (Hold Time).
2. **Realized Outcome**: P&L ($) and P&L (%) in green (wins) or red (losses).
3. **The "Why it worked" / "Why it failed" Analysis**:
   * **Entry Decision Context**: Display the exact string in `reason` from the buy journal (e.g., *RSI, price vs. SMA-20/50*).
   * **Exit Event Details**: Display the exact string in `reason` from the exit journal (e.g., *Take-Profit limit hit* or *Stop-Loss limit hit*).
   * **Learnings Tooltip/Badge**: Auto-categorize stop-losses as "Lessons" and take-profits as "Wins" to emphasize strategic review.

### **D. Active Watchdog Status Bar**
* Check `/Users/nate/.claude/skills/options-morning-agent/state/control.json` and `/Users/nate/.claude/skills/genesis-exodus-scanner/state/control.json` to show if either daemon is currently `"halted": true` (Kill Switch active) or active.

---

## 4. UI/UX Design Directives

Make the interface look premium, modern, and high-tech:
* **Color Palette**: Sleek dark mode (Slate background `#0f172a`, border accents `#1e293b`), emerald green for profit trends, crimson red for stop-loss hits, and bright indigo/blue for execution timestamps.
* **Glassmorphism**: Use subtle backdrop blurs (`backdrop-blur-md bg-opacity-70`) on panels to create depth.
* **Interactivity**: 
  * Hover effects on trade rows that highlight entry/exit price spreads.
  * Toggle button to switch between "Only Options", "Only Stock Scalps", and "Combined Portfolio".
