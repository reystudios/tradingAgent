import yfinance as yf
import pandas as pd
import datetime
from zoneinfo import ZoneInfo
import sys

def calculate_rsi(prices: pd.Series, period: int = 14) -> float:
    if len(prices) < period + 1:
        return 50.0
    delta = prices.diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
    rs = gain / (loss + 1e-9)
    rsi = 100 - (100 / (1 + rs))
    return float(rsi.iloc[-1])

def analyze_premarket(ticker: str) -> dict:
    try:
        stock = yf.Ticker(ticker)
        # Fetch 6 months of daily data
        df_daily = stock.history(period="6mo", actions=False)
        if len(df_daily) < 50:
            return {"symbol": ticker, "status": "error", "error": "Insufficient history"}
            
        prev_close = df_daily["Close"].iloc[-1]
        sma_20 = df_daily["Close"].rolling(window=20).mean().iloc[-1]
        sma_50 = df_daily["Close"].rolling(window=50).mean().iloc[-1]
        
        # Fetch pre-market data (today)
        # prepost=True returns extended hours
        df_today = stock.history(period="1d", interval="1m", prepost=True)
        if df_today.empty:
            df_today = stock.history(period="5d", interval="5m", prepost=True)
            
        premarket_price = prev_close
        if not df_today.empty:
            # Filter for premarket (before 9:30 AM ET)
            df_pre = df_today[df_today.index.time < datetime.time(9, 30)]
            if not df_pre.empty:
                premarket_price = df_pre["Close"].iloc[-1]
            else:
                premarket_price = df_today["Close"].iloc[-1]
                
        gap_pct = ((premarket_price - prev_close) / prev_close) * 100.0
        
        is_above_sma20 = premarket_price > sma_20
        is_above_sma50 = premarket_price > sma_50
        
        bias = "NEUTRAL"
        if is_above_sma20 and is_above_sma50:
            bias = "BULLISH"
        elif not is_above_sma20 and not is_above_sma50:
            bias = "BEARISH"
            
        return {
            "symbol": ticker,
            "status": "success",
            "prev_close": prev_close,
            "premarket_price": premarket_price,
            "gap_pct": gap_pct,
            "sma_20": sma_20,
            "sma_50": sma_50,
            "bias": bias
        }
    except Exception as e:
        return {"symbol": ticker, "status": "error", "error": str(e)}

def main():
    watchlist = ["SPY", "QQQ", "AAPL", "NVDA", "TSLA", "MSFT", "AAL", "F", "SOFI", "T", "KO", "XOM", "OXY", "USO"]
    print("=" * 70)
    print("PRE-MARKET STOCK REGIME & TREND ANALYZER")
    print(f"Timestamp: {datetime.datetime.now(ZoneInfo('America/New_York')).strftime('%Y-%m-%d %H:%M:%S')} ET")
    print("=" * 70)
    
    results = []
    for ticker in watchlist:
        res = analyze_premarket(ticker)
        if res["status"] == "success":
            results.append(res)
        else:
            print(f"- {ticker}: Error - {res.get('error')}")
            
    print(f"\n{'Ticker'.ljust(8)}{'Close'.rjust(10)}{'Premarket'.rjust(12)}{'Gap %'.rjust(10)}{'SMA20'.rjust(10)}{'SMA50'.rjust(10)}{'Bias'.rjust(10)}")
    print("-" * 75)
    for r in sorted(results, key=lambda x: x["gap_pct"]):
        color_bias = r["bias"]
        print(f"{r['symbol'].ljust(8)}"
              f"${r['prev_close']:8.2f} "
              f"${r['premarket_price']:10.2f} "
              f"{r['gap_pct']:+8.2f}% "
              f"${r['sma_20']:9.2f} "
              f"${r['sma_50']:9.2f} "
              f"{color_bias.rjust(10)}")
              
    print("\nOPPORTUNITIES DETECTED:")
    print("-" * 75)
    # Highlight large gaps
    bearish_gaps = [r for r in results if r["gap_pct"] <= -1.0]
    bullish_gaps = [r for r in results if r["gap_pct"] >= 1.0]
    
    if bearish_gaps:
        print("\n[Risk-Off / Short Opportunities (Puts)]")
        for bg in bearish_gaps:
            print(f"- {bg['symbol']} gapping down {bg['gap_pct']:.2f}% to ${bg['premarket_price']:.2f} (Below SMA20/50: {bg['bias'] == 'BEARISH'})")
    if bullish_gaps:
        print("\n[Hedging / Long Opportunities (Calls)]")
        for bg in bullish_gaps:
            print(f"- {bg['symbol']} gapping up {bg['gap_pct']:.2f}% to ${bg['premarket_price']:.2f} (Above SMA20/50: {bg['bias'] == 'BULLISH'})")

if __name__ == "__main__":
    main()
