import asyncio
import datetime
import json
import os
import sys
from typing import Any, Dict, List, Optional
import pandas as pd
import yfinance as yf

# Add path so imports work relative to src
from indicators.calculations import calculate_indicators, calculate_relative_strength

def calculate_rsi(prices: pd.Series, period: int = 14) -> Optional[float]:
    if len(prices) < period + 1:
        return None
    delta = prices.diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
    rs = gain / (loss + 1e-9)
    rsi = 100 - (100 / (1 + rs))
    return float(rsi.iloc[-1])


# File paths
STATE_DIR = "/Users/nate/Desktop/TradingAgent/tradingAgent/state"
DYNAMIC_WATCHLIST_PATH = os.path.join(STATE_DIR, "dynamic_watchlist.json")
DYNAMIC_SCORES_PATH = os.path.join(STATE_DIR, "dynamic_universe_scores.json")

# Pre-compiled high-liquidity stock & ETF universe
STARTING_UNIVERSE = [
    # --- Mega Caps & Big Tech ---
    "AAPL", "MSFT", "GOOGL", "AMZN", "META", "TSLA", "NVDA", "NFLX", "AVGO", "CSCO", 
    "ADBE", "ORCL", "CRM", "NOW", "PLTR", "PANW", "CRWD", "DDOG", "SNOW", "TEAM", 
    "WDAY", "ZS", "OKTA", "NET", "PATH", "U", "AI",

    # --- Semiconductors & Hardware ---
    "AMD", "QCOM", "INTC", "TXN", "MU", "LRCX", "ASML", "AMAT", "SMCI", "ARM", 
    "MSTR", "TSM", "MRVL", "KLAC", "ON", "NXPI", "MCHP", "ADI", "DELL", "HPQ", 
    "HPE", "WDC", "STX",

    # --- Leveraged, Index & Commodity ETFs ---
    "SPY", "QQQ", "IWM", "DIA", "TQQQ", "SQQQ", "SOXL", "SOXS", "UPRO", "SPXS", 
    "TNA", "LABU", "LABD", "FAS", "FAZ", "YINN", "YANG", "UVXY", "SVXY", "XLE", 
    "XLF", "XLK", "XLV", "XLY", "XLI", "GDX", "GDXJ", "GLD", "SLV", "USO", "UNG",

    # --- High-Beta, Growth & Momentum Equities ---
    "SOFI", "HOOD", "MARA", "RIOT", "COIN", "DKNG", "ROKU", "SNAP", "BABA", "JD", 
    "PDD", "NIO", "LCID", "RIVN", "UPST", "AFRM", "CVNA", "BYND", "PTON", "OPEN", 
    "PLUG", "FCEL", "SPCE", "QS", "NKLA", "GME", "AMC",

    # --- Financials & Fintech ---
    "JPM", "BAC", "WFC", "C", "GS", "MS", "AXP", "V", "MA", "PYPL", "SQ", "COF", 
    "DFS", "SCHW", "IBKR", "KRE", "USB", "PNC",

    # --- Industrials, Aerospace & Defense ---
    "CAT", "DE", "BA", "GE", "LMT", "NOC", "RTX", "GD", "HON", "MMM", "FDX", "UPS", 
    "WM", "RSG", "EMR", "ETN", "PH", "ITW", "UNP", "CSX",

    # --- Travel, Leisure & Retail ---
    "AAL", "UAL", "DAL", "LUV", "CCL", "NCLH", "RCL", "ABNB", "BKNG", "EXPE", "NKE", 
    "DIS", "SBUX", "F", "GM", "WMT", "TGT", "COST", "HD", "LOW", "MCD", "CMG", 
    "YUM", "TJX", "ROST", "EL", "CL", "PG", "KO", "PEP",

    # --- Energy, Commodities & Basic Materials ---
    "XOM", "CVX", "COP", "OXY", "SLB", "HAL", "BKR", "VLO", "MPC", "PSX", "HES", 
    "APA", "DVN", "MRO", "EOG", "FCX", "VALE", "X", "NUE", "AA", "CLF", "MOS",

    # --- Healthcare, Biotech & Pharma ---
    "LLY", "NVO", "JNJ", "UNH", "ABBV", "MRK", "PFE", "BMY", "GILD", "AMGN", "VRTX", 
    "REGN", "ISRG", "MDT", "SYK", "BSX", "ZTS", "HUM", "CVS", "CI"
]


def fetch_bulk_history(tickers: List[str], period: str, interval: str = "1d") -> Dict[str, pd.DataFrame]:
    """
    Downloads historical bars in bulk for a list of tickers.
    Returns a dictionary mapping ticker -> DataFrame.
    """
    if not tickers:
        return {}
    
    clean_tickers = [t.upper() for t in tickers]
    results = {}
    
    try:
        if len(clean_tickers) == 1:
            ticker = clean_tickers[0]
            df = yf.download(ticker, period=period, interval=interval, progress=False)
            if not df.empty:
                if isinstance(df.columns, pd.MultiIndex):
                    df.columns = df.columns.get_level_values(0)
                results[ticker] = df
        else:
            df_all = yf.download(
                clean_tickers,
                period=period,
                interval=interval,
                group_by="ticker",
                progress=False,
                threads=True
            )
            for ticker in clean_tickers:
                if len(clean_tickers) > 1:
                    # In yfinance bulk download with multiple tickers, columns are MultiIndex: (Ticker, Metric)
                    if ticker in df_all.columns.levels[0]:
                        ticker_df = df_all[ticker].dropna(how="all")
                        if not ticker_df.empty:
                            results[ticker] = ticker_df
                else:
                    # Fallback for single item inside multi-download index
                    results[ticker] = df_all
    except Exception as e:
        print(f"[Universe Scanner] Error in bulk download: {e}", file=sys.stderr)
        
    # Fallback to sequential for any tickers that failed or are missing
    for ticker in clean_tickers:
        if ticker not in results:
            try:
                stock = yf.Ticker(ticker)
                df = stock.history(period=period, interval=interval, actions=False)
                if not df.empty:
                    results[ticker] = df
            except Exception:
                pass
                
    return results


async def generate_dynamic_watchlist(client: Any) -> List[str]:
    """
    Scans the starting universe, scores each ticker based on composite logic,
    and returns the top 10 tickers. Writes results to state files.
    """
    print("=" * 80)
    print("STARTING DYNAMIC UNIVERSE PRE-MARKET SCAN (TradingAgent v2)")
    print(f"Starting Universe Size: {len(STARTING_UNIVERSE)} stocks")
    
    # 1. Fetch real-time quotes in bulk using the Robinhood MCP client
    # Fetch in chunks of 50 to prevent size limits
    chunk_size = 50
    quotes_by_symbol = {}
    
    print(f"Fetching real-time quotes in chunks of {chunk_size}...")
    for i in range(0, len(STARTING_UNIVERSE), chunk_size):
        chunk = STARTING_UNIVERSE[i:i+chunk_size]
        try:
            res = await client.session.call_tool("get_equity_quotes", {"symbols": chunk})
            data = json.loads(res.content[0].text)
            results = data.get("data", {}).get("results", [])
            for r in results:
                quote = r.get("quote", {})
                if quote and "symbol" in quote:
                    quotes_by_symbol[quote["symbol"].upper()] = quote
        except Exception as e:
            print(f"Error fetching quote chunk: {e}", file=sys.stderr)
            
    print(f"Retrieved quotes for {len(quotes_by_symbol)} symbols.")
    
    # 2. Filter Universe for Price, Bid-Ask Spread, and Premarket Gap
    hotlist_candidates = []
    
    for symbol, q in quotes_by_symbol.items():
        try:
            last_price_str = q.get("last_trade_price") or q.get("last_extended_hours_trade_price")
            prev_close_str = q.get("adjusted_previous_close") or q.get("previous_close")
            bid_str = q.get("bid_price")
            ask_str = q.get("ask_price")
            
            if not last_price_str or not prev_close_str:
                continue
                
            price = float(last_price_str)
            prev_close = float(prev_close_str)
            bid = float(bid_str) if bid_str else price
            ask = float(ask_str) if ask_str else price
            
            # Filter 1: Price >= $5
            if price < 5.0:
                continue
                
            # Filter 2: Real-time spread <= 1.5%
            spread_pct = (ask - bid) / ask if ask > 0 else 0.0
            if spread_pct > 0.015:
                continue
                
            # Calculate gap percentage
            gap_pct = ((price - prev_close) / prev_close) * 100.0
            
            # Store base data
            hotlist_candidates.append({
                "symbol": symbol,
                "price": price,
                "prev_close": prev_close,
                "spread_pct": spread_pct,
                "gap_pct": gap_pct
            })
        except Exception as e:
            print(f"Error filtering candidate {symbol}: {e}", file=sys.stderr)
            
    print(f"Filtered down to {len(hotlist_candidates)} hotlist candidates with price >= $5 and tight spreads.")
    
    # If hotlist is empty or small, loosen the gap criteria
    # Keep only candidates with absolute gap >= 1.0% (bullish or bearish gaps)
    active_candidates = [c for c in hotlist_candidates if abs(c["gap_pct"]) >= 0.8]
    
    # Fallback if too few active candidates: sort by absolute gap and take top 25
    if len(active_candidates) < 15:
        sorted_by_gap = sorted(hotlist_candidates, key=lambda x: abs(x["gap_pct"]), reverse=True)
        active_candidates = sorted_by_gap[:25]
        
    print(f"Scanning technical indicators for {len(active_candidates)} active candidates...")
    active_tickers = [c["symbol"] for c in active_candidates]
    
    # 3. Parallel Bulk yfinance Download
    # Fetch 5-minute data (3 days) and daily data (6 months) in parallel
    print("Launching parallel bulk yfinance download...")
    hist_5m_dict = fetch_bulk_history(active_tickers, period="3d", interval="5m")
    hist_daily_dict = fetch_bulk_history(active_tickers, period="6mo", interval="1d")
    
    # Fetch SPY daily once to calculate Relative Strength vs SPY
    spy_daily = yf.Ticker("SPY").history(period="6mo", interval="1d")
    
    scored_candidates = []
    
    # 4. Composite Scoring Engine
    for c in active_candidates:
        symbol = c["symbol"]
        df_5m = hist_5m_dict.get(symbol)
        df_daily = hist_daily_dict.get(symbol)
        
        if df_5m is None or df_daily is None or df_5m.empty or df_daily.empty:
            continue
            
        try:
            # Calculate technical parameters
            rsi_5m = calculate_rsi(df_5m["Close"])
            
            # Daily trends
            sma_20 = df_daily["Close"].rolling(window=20).mean().iloc[-1]
            sma_50 = df_daily["Close"].rolling(window=50).mean().iloc[-1]
            current_close = df_daily["Close"].iloc[-1]
            
            # Relative strength vs SPY over 20 days
            rel_strength = calculate_relative_strength(df_daily, spy_daily)
            
            # Relative volume: today's last-bar volume vs 20-bar average volume
            avg_volume_5m = df_5m["Volume"].rolling(window=20).mean().iloc[-1]
            last_volume_5m = df_5m["Volume"].iloc[-1]
            rel_volume = last_volume_5m / avg_volume_5m if avg_volume_5m > 0 else 1.0
            
            # --- COMPOSITE SCORING (100 PTS MAX) ---
            
            # A. Momentum Score (Max 20 pts)
            # Ideal range for momentum entries is RSI inside [45, 65] for calls, [35, 55] for puts
            mom_score = 5
            if rsi_5m is not None:
                if (45.0 <= rsi_5m <= 65.0) or (35.0 <= rsi_5m <= 55.0):
                    mom_score = 20
                elif (40.0 <= rsi_5m <= 70.0) or (30.0 <= rsi_5m <= 60.0):
                    mom_score = 12
            
            # B. Gap Score (Max 20 pts)
            gap_abs = abs(c["gap_pct"])
            if gap_abs >= 3.0:
                gap_score = 20
            elif gap_abs >= 2.0:
                gap_score = 15
            elif gap_abs >= 1.0:
                gap_score = 10
            else:
                gap_score = 5
                
            # C. Relative Volume Score (Max 20 pts)
            if rel_volume >= 2.0:
                vol_score = 20
            elif rel_volume >= 1.5:
                vol_score = 15
            elif rel_volume >= 1.0:
                vol_score = 10
            else:
                vol_score = 5
                
            # D. News & Institutional Sentiment Proxy (Max 15 pts)
            # Outperforming SPY by relative strength over daily candles
            if rel_strength is not None:
                if rel_strength >= 1.5:
                    sent_score = 15
                elif rel_strength >= 0.0:
                    sent_score = 10
                else:
                    sent_score = 5
            else:
                sent_score = 10
                
            # E. Daily Trend Alignment (Max 15 pts)
            # Alignment above major SMA boundaries
            trend_score = 5
            if current_close > sma_20 and current_close > sma_50:
                trend_score = 15
            elif current_close > sma_20 or current_close > sma_50:
                trend_score = 10
                
            # F. Options Liquidity (Max 10 pts)
            # Tighter spread = more liquid option chain
            spread_pct = c["spread_pct"]
            if spread_pct <= 0.002:
                liq_score = 10
            elif spread_pct <= 0.005:
                liq_score = 8
            elif spread_pct <= 0.010:
                liq_score = 5
            else:
                liq_score = 2
                
            # Calculate final composite score
            final_score = int(mom_score + gap_score + vol_score + sent_score + trend_score + liq_score)
            
            scored_candidates.append({
                "symbol": symbol,
                "score": final_score,
                "momentum": int(mom_score),
                "gap": int(gap_score),
                "volume": int(vol_score),
                "news": int(sent_score),
                "trend": int(trend_score),
                "liquidity": int(liq_score),
                "price": c["price"],
                "spread": c["spread_pct"],
                "gap_pct": c["gap_pct"]
            })
        except Exception as e:
            print(f"Error scoring ticker {symbol}: {e}", file=sys.stderr)
            
    # Sort candidates by final score descending
    scored_candidates = sorted(scored_candidates, key=lambda x: x["score"], reverse=True)
    
    # Select the Top 10 dynamic candidates
    top_10 = scored_candidates[:10]
    top_10_tickers = [x["symbol"] for x in top_10]
    
    print("\n" + "=" * 50)
    print("DYNAMIC UNIVERSE PRE-MARKET SCANS (TOP CANDIDATES):")
    print(f"{'Ticker'.ljust(8)}{'Score'.rjust(8)}{'Price'.rjust(10)}{'Gap %'.rjust(10)}{'Spread %'.rjust(10)}")
    print("-" * 50)
    for c in scored_candidates[:15]:
        print(f"{c['symbol'].ljust(8)}{str(c['score']).rjust(8)}${c['price']:9.2f}{c['gap_pct']:+9.2f}%{(c['spread']*100):9.2f}%")
    print("=" * 50 + "\n")
    
    # Ensure state directory exists
    os.makedirs(STATE_DIR, exist_ok=True)
    
    # Save the active watchlist (array of strings) for the daemons to consume
    try:
        with open(DYNAMIC_WATCHLIST_PATH, "w") as f:
            json.dump(top_10_tickers, f, indent=2)
        print(f"Successfully saved dynamic watchlist to {DYNAMIC_WATCHLIST_PATH}")
    except Exception as e:
        print(f"Error saving dynamic watchlist JSON: {e}", file=sys.stderr)
        
    # Save the detailed scores for the Next.js UI dashboard
    try:
        ui_payload = {
            "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "scores": scored_candidates
        }
        with open(DYNAMIC_SCORES_PATH, "w") as f:
            json.dump(ui_payload, f, indent=2)
        print(f"Successfully saved dynamic scores data to {DYNAMIC_SCORES_PATH}")
    except Exception as e:
        print(f"Error saving dynamic scores JSON: {e}", file=sys.stderr)
        
    return top_10_tickers


if __name__ == "__main__":
    # Test script standalone
    from data.robinhood_mcp_client import RobinhoodMCPClient
    
    async def test():
        async with RobinhoodMCPClient() as client:
            await generate_dynamic_watchlist(client)
            
    asyncio.run(test())
