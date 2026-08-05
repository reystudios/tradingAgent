# Specification: Automated "Lessons Learned" Engine (React)

This guide specifies how the UI Developer Agent should implement the **"Lessons Learned"** feature for closed stop-loss trades on the dashboard.

Feed this file to the UI Developer Agent.

---

## 1. Goal
When a trade hits its stop-loss, we want the dashboard to analyze the entry parameters (recorded in `journal.jsonl`'s `"reason"` string and timestamp) and print a specific, actionable trading lesson so we can avoid repeating the same mistake.

---

## 2. Implement the Analysis Function in React / Next.js

The agent should implement a helper function (e.g., `getLessonLearned(trade)`) to dynamically inspect the fields of a failed trade.

### **Rule A: Overbought/Oversold RSI Trap**
* **Trigger condition**: Option Type = `call` AND Entry `RSI_5m >= 70` (extracted from the reason string).
* **Generated Lesson**: 
  > **"RSI Overbought Entry"**: Entered a long Call when the 5-minute RSI was overbought (`RSI >= 70`). The price immediately mean-reverted, triggering a tight stop-loss. 
  > * **Recommendation**: Cap maximum entry RSI to `65` for calls, or wait for a pullback.
* **Trigger condition**: Option Type = `put` AND Entry `RSI_5m <= 35` (extracted from the reason string).
* **Generated Lesson**: 
  > **"RSI Oversold Entry"**: Entered a Put option at the bottom of a fast drop (`RSI <= 35`). The stock bounced shortly after, hitting the stop-loss. 
  > * **Recommendation**: Avoid buying Puts at extreme oversold lows; wait for a dead-cat bounce to reject resistance.

### **Rule B: Midday Volume Lull Trap**
* **Trigger condition**: Trade entry timestamp is between **11:30 AM and 2:00 PM ET**.
* **Generated Lesson**: 
  > **"Midday Lull Chop"**: Position opened during the low-volume midday block. Choppy, directionless stock behavior easily triggers tight option stops.
  > * **Recommendation**: Restrict new entries to the high-momentum **Morning Golden Hour (9:35 AM – 10:30 AM ET)**.

### **Rule C: Spread Friction & Low Liquidity**
* **Trigger condition**: Bid-Ask spread at entry was **>= 8.0%** (can parse from options quotes or note from wide-spread warnings).
* **Generated Lesson**: 
  > **"Spread Slippage Friction"**: Entered a contract with a wide bid-ask spread. Starting in a 5% to 10% hole makes hitting a 20% stop-loss highly likely on minor price fluctuations.
  > * **Recommendation**: Only trade highly liquid contracts with tight bid-ask spreads (<5%).

### **Rule D: Low-Beta Defensive Asset Trap**
* **Trigger condition**: Ticker is a slow-moving utility/consumer staple stock (e.g., `KO`, `PG`).
* **Generated Lesson**: 
  > **"Low Volatility Staple"**: Low-beta defensive stocks do not move fast enough to generate rapid option premium gains, making them vulnerable to time decay (theta) and spread friction.
  > * **Recommendation**: Focus options daemons on high-beta, high-momentum index ETFs (SPY, QQQ) or growth leaders (AAPL, TSLA).

---

## 3. UI Component Design

In the React completed trades list, when rendering a trade card or row:
1. **If Outcome is "Win" / "Take-Profit"**:
   * Show a green badge: `🏆 Win (TP Hit)`
   * Display a short summary of what worked (e.g., *"Successfully rode momentum above SMA daily line with optimal entry RSI"*).
2. **If Outcome is "Loss" / "Stop-Loss"**:
   * Show a yellow/orange badge: `💡 Lesson Learned`
   * Display a collapsible container showing the exact **Generated Lesson** and the **Actionable Recommendation** based on the rules above.
