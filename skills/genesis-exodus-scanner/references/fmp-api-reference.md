# Project Genesis + Exodus FMP API Reference

This document catalogs the Financial Modeling Prep (FMP) API endpoints utilized by the scanner and details the caching strategy for each.

## 1. Endpoints Catalog

### A. Market Regime & Quotes
- **Endpoint**: `/api/v3/quote/{symbol}`
- **Usage**: Fetch VIX (`^VIX` or `%5EVIX`) and daily price checkpoints for indices (SPY, QQQ, IWM).
- **Default Cache TTL**: 15 minutes (`900` seconds).

### B. Daily Price History
- **Endpoint**: `/api/v3/historical-price-full/{symbol}?timeseries={n}`
- **Usage**: Retrieve historical daily close, high, low, volume to calculate technical indicators (SMAs, ATR, 52-week High/Low, Relative Strength).
- **Default Cache TTL**: 4 hours (`14400` seconds) during market hours.

### C. Stock Screener
- **Endpoint**: `/api/v3/stock-screener`
- **Usage**: Filter high-volume stocks with market capitalization > $10B.
- **Default Cache TTL**: 1 hour (`3600` seconds).

### D. Sector Performance
- **Endpoint**: `/api/v3/sectors-performance`
- **Usage**: Obtain real-time changes in sector performance to score candidate strength.
- **Default Cache TTL**: 1 hour (`3600` seconds).

### E. Earnings Calendar
- **Endpoint**: `/api/v3/earning_calendar`
- **Usage**: Ensure no buys are executed on stocks with an upcoming earnings date within the next 7 calendar days.
- **Default Cache TTL**: 24 hours (`86400` seconds).

---

## 2. API Error Resilience & Fallback
If the FMP API fails or returns rate limits:
1. **Cache Fallback**: If a cached response exists for the requested endpoint, load the cached JSON regardless of how long ago it was cached (stale-while-revalidate).
2. **Deterministic Defaults**:
   - VIX defaults to `16.5`.
   - Index SMA positions default to `True` (above SMA).
   - Sector performance defaults to `0.0%`.
