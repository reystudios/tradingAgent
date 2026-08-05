import yfinance as yf
import pandas as pd
import datetime

def main():
    tickers = ["SPY", "QQQ", "^VIX", "AAPL", "NVDA", "TSLA", "MSFT", "SOFI", "AAL"]
    print("Fetching live market data...")
    print("-" * 50)
    for t in tickers:
        try:
            stock = yf.Ticker(t)
            # Fetch today's data
            df = stock.history(period="1d", interval="1m")
            if df.empty:
                # Fallback to 5d
                df = stock.history(period="5d", interval="5m")
            
            if not df.empty:
                current_price = df["Close"].iloc[-1]
                prev_close = stock.info.get("previousClose")
                if not prev_close:
                    # fallback from df
                    df_daily = stock.history(period="5d", interval="1d")
                    if len(df_daily) >= 2:
                        prev_close = df_daily["Close"].iloc[-2]
                
                if prev_close:
                    pct_change = ((current_price - prev_close) / prev_close) * 100
                    change_str = f"{pct_change:+.2f}%"
                else:
                    change_str = "N/A"
                print(f"{t.ljust(6)}: Price = ${current_price:,.2f} | Daily Change = {change_str}")
            else:
                print(f"{t.ljust(6)}: No intraday data returned.")
        except Exception as e:
            print(f"{t.ljust(6)}: Error: {e}")

if __name__ == "__main__":
    main()
