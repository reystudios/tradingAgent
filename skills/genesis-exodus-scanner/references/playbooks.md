# Project Genesis + Exodus Playbooks

This document defines the entry playbooks, trend template guidelines, and scoring criteria for the automated scanner.

## 1. The Trend Template (Min Requirements)
For any stock to be considered for buy scan entry, it must satisfy the following conditions:
1. **Price Position**: The current stock price must be above its 50-day, 150-day, and 200-day Simple Moving Averages (SMAs).
2. **SMA Alignment**: The 50-day SMA must be greater than the 150-day SMA, which must be greater than the 200-day SMA (50 SMA > 150 SMA > 200 SMA).
3. **SMA Slope**: The 200-day SMA must be trending upwards (the 200-SMA today must be higher than it was 20 trading days ago).
4. **52-Week Ranges**:
   - The current price must be within 15% of its 52-week high.
   - The current price must be at least 30% above its 52-week low.
5. **Volatility Guard**: The 14-day Average True Range percentage (ATR%) must be between 1.5% and 5.0%. Avoid stocks with < 1.5% (no range) or > 5.0% (dangerously volatile).

---

## 2. Selection Heuristics & Scoring (0-10 Index)
When multiple tickers pass the Trend Template, score them from 0 to 10 to find the single best candidate.

| Points | Criterion | Description |
| :---: | :--- | :--- |
| **+3** | **RS Rating > 90** | Symbol shows superior relative strength vs SPY (blended RS > 110). |
| **+2** | **Sector Alignment** | The symbol belongs to a sector showing strong performance (>1.5% in sector performance). |
| **+2** | **Tight Consolidation** | Price has consolidated tightly within a 5% band for the last 5-10 days (low ATR compression). |
| **+2** | **Volume Dry-up / Expansion** | Volume is drying up on pullbacks, but expands (relative to 20-day SMA volume) on breakout attempts. |
| **+1** | **VIX Normal/Low** | Market regime is BULLISH or NORMAL (VIX < 18). |

### Score Thresholds
- **Score >= 8**: Strong Buy candidate.
- **Score 5 to 7**: Watchlist / Hold.
- **Score < 5**: Reject / Do not trade.

---

## 3. Regime Specific Rules
- **BULLISH / NORMAL**: Allow momentum breakouts. Max allocation of 100% of allowed trade size ($100).
- **LOW_VOL_CHOP**: Prefer pullbacks near the 50-day SMA rather than breakouts.
- **HIGH_VOL / BEARISH**: No new buys allowed. Cash preservation is priority. Focus purely on existing position stops.
