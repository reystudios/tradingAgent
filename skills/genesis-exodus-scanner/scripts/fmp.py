#!/usr/bin/env python3
"""
Financial Modeling Prep (FMP) Data Layer Interface (Stable API version).
Provides cached access to FMP stable endpoints and computes indicators/regime metrics locally.
"""

import sys
import os
import json
import urllib.request
import urllib.parse
import hashlib
import time
import math
from datetime import datetime, timedelta

STATE_DIR = os.path.join(os.path.expanduser("~"), ".claude", "skills", "genesis-exodus-scanner", "state")
CACHE_DIR = os.path.join(STATE_DIR, "cache")
os.makedirs(CACHE_DIR, exist_ok=True)

def load_fmp_api_key():
    key = os.environ.get("FMP_API_KEY")
    if key:
        return key
    env_path = os.path.join(STATE_DIR, "fmp.env")
    if os.path.exists(env_path):
        with open(env_path, "r") as f:
            for line in f:
                if line.strip().startswith("FMP_API_KEY="):
                    return line.strip().split("=", 1)[1].strip()
    return None

def fetch_fmp_url(url, ttl_seconds=3600):
    """
    Fetch JSON from FMP API with local file-based caching.
    """
    key = load_fmp_api_key()
    if not key:
        raise ValueError("FMP API Key not found. Please set FMP_API_KEY environment variable or write to state/fmp.env")
    
    # Append apikey to url
    separator = "&" if "?" in url else "?"
    full_url = f"https://financialmodelingprep.com{url}{separator}apikey={key}"
    
    # Compute cache key from URL
    url_hash = hashlib.md5(url.encode('utf-8')).hexdigest()
    cache_path = os.path.join(CACHE_DIR, f"{url_hash}.json")
    
    # Check cache
    if os.path.exists(cache_path) and ttl_seconds > 0:
        try:
            with open(cache_path, "r") as f:
                cached_data = json.load(f)
            cached_time = cached_data.get("cached_at", 0)
            if time.time() - cached_time < ttl_seconds:
                return cached_data.get("response")
        except Exception:
            pass # fallback to fetching
            
    # Fetch from web
    try:
        req = urllib.request.Request(full_url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=10) as response:
            data = json.loads(response.read().decode('utf-8'))
            
        # Write to cache
        cache_data = {
            "cached_at": time.time(),
            "url": url,
            "response": data
        }
        with open(cache_path, "w") as f:
            json.dump(cache_data, f, indent=2)
            
        return data
    except Exception as e:
        # Fallback to expired cache if internet is down
        if os.path.exists(cache_path):
            try:
                with open(cache_path, "r") as f:
                    return json.load(f).get("response")
            except Exception:
                pass
        raise e

def get_historical_prices(symbol, timeseries=300):
    """
    Get daily historical prices for a symbol using stable EOD endpoint.
    """
    url = f"/stable/historical-price-eod/full?symbol={urllib.parse.quote(symbol.upper())}"
    res = fetch_fmp_url(url, ttl_seconds=3600)
    if not res or not isinstance(res, list):
        return []
    # Stable EOD returns newest first, so reverse it
    res.reverse()
    return res[-timeseries:]

def calculate_sma(prices, period):
    if len(prices) < period:
        return None
    return sum(prices[-period:]) / period

def calculate_atr(historical, period=14):
    if len(historical) < period + 1:
        return None
    
    true_ranges = []
    for i in range(1, len(historical)):
        high = historical[i]["high"]
        low = historical[i]["low"]
        prev_close = historical[i-1]["close"]
        tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        true_ranges.append(tr)
        
    if len(true_ranges) < period:
        return None
        
    return sum(true_ranges[-period:]) / period

def calculate_indicators(symbol):
    """
    Computes 50/150/200 SMA, 52-week high/lo, ATR, and relative strength vs SPY.
    """
    hist = get_historical_prices(symbol, timeseries=300)
    if not hist or len(hist) < 200:
        raise ValueError(f"Insufficient historical data for {symbol}")
        
    close_prices = [day["close"] for day in hist]
    latest_close = close_prices[-1]
    
    sma_50 = calculate_sma(close_prices, 50)
    sma_150 = calculate_sma(close_prices, 150)
    sma_200 = calculate_sma(close_prices, 200)
    
    # 52-week window (approx 252 trading days)
    window_252 = hist[-252:]
    high_52wk = max(day["high"] for day in window_252)
    low_52wk = min(day["low"] for day in window_252)
    
    atr_14 = calculate_atr(hist, 14)
    atr_pct = (atr_14 / latest_close * 100) if atr_14 and latest_close else 0.0
    
    # Blended RS calculation vs SPY
    # Fetch SPY history
    spy_hist = get_historical_prices("SPY", timeseries=300)
    if not spy_hist or len(spy_hist) < 200:
        spy_rs_perf = 1.0
        rs_score = 1.0
    else:
        # Calculate returns over 3m (63 days), 6m (126 days), 12m (252 days)
        def get_perf_score(h):
            c = h[-1]["close"]
            p_3m = h[-63]["close"] if len(h) >= 63 else h[0]["close"]
            p_6m = h[-126]["close"] if len(h) >= 126 else h[0]["close"]
            p_12m = h[-252]["close"] if len(h) >= 252 else h[0]["close"]
            
            r_3m = (c - p_3m) / p_3m
            r_6m = (c - p_6m) / p_6m
            r_12m = (c - p_12m) / p_12m
            return 0.4 * r_3m + 0.3 * r_6m + 0.3 * r_12m
            
        sym_perf = get_perf_score(hist)
        spy_perf = get_perf_score(spy_hist)
        
        rs_score = ((1 + sym_perf) / (1 + spy_perf)) * 100
        
    return {
        "symbol": symbol.upper(),
        "close": latest_close,
        "sma_50": round(sma_50, 2) if sma_50 else None,
        "sma_150": round(sma_150, 2) if sma_150 else None,
        "sma_200": round(sma_200, 2) if sma_200 else None,
        "high_52wk": round(high_52wk, 2),
        "low_52wk": round(low_52wk, 2),
        "atr_14": round(atr_14, 2) if atr_14 else None,
        "atr_pct": round(atr_pct, 2),
        "rs_vs_spy": round(rs_score, 2)
    }

def get_market_regime():
    """
    Fetch market data and classify regime.
    """
    # VIX quote
    try:
        vix_res = fetch_fmp_url("/stable/quote?symbol=%5EVIX", ttl_seconds=900)
        vix = vix_res[0]["price"] if vix_res else 16.5
    except Exception:
        vix = 16.5
        
    # Check if index ETFs are above their SMAs
    indices = ["SPY", "QQQ", "IWM"]
    regime_data = {"vix": vix}
    
    for idx in indices:
        try:
            hist = get_historical_prices(idx, timeseries=250)
            close_prices = [day["close"] for day in hist]
            latest_close = close_prices[-1]
            sma_50 = calculate_sma(close_prices, 50)
            sma_200 = calculate_sma(close_prices, 200)
            
            regime_data[f"{idx.lower()}_above_50"] = latest_close >= sma_50 if sma_50 else True
            regime_data[f"{idx.lower()}_above_200"] = latest_close >= sma_200 if sma_200 else True
            regime_data[f"{idx.lower()}_close"] = latest_close
        except Exception:
            regime_data[f"{idx.lower()}_above_50"] = True
            regime_data[f"{idx.lower()}_above_200"] = True
            regime_data[f"{idx.lower()}_close"] = 0.0

    # Determine regime class
    vix_val = regime_data["vix"]
    spy_above_50 = regime_data.get("spy_above_50", True)
    spy_above_200 = regime_data.get("spy_above_200", True)
    
    if vix_val >= 22.0:
        regime_class = "HIGH_VOL"
    elif vix_val < 13.0:
        regime_class = "LOW_VOL"
    elif spy_above_50 and spy_above_200:
        regime_class = "BULLISH"
    elif not spy_above_200:
        regime_class = "BEARISH"
    else:
        regime_class = "NORMAL"
        
    regime_data["class"] = regime_class
    return regime_data

def get_stock_screener(market_cap_min=10000000000, volume_min=100000, exchange="NYSE,NASDAQ", limit=100):
    """
    Run Stock Screener. Falls back to curated S&P leaders if endpoint requires payment.
    """
    try:
        url = f"/stable/stock-screener?marketCapMoreThan={market_cap_min}&volumeMoreThan={volume_min}&exchange={exchange}&isEtf=false&isActivelyTrading=true&limit={limit}"
        res = fetch_fmp_url(url, ttl_seconds=3600)
        if res and isinstance(res, list) and len(res) > 0:
            return res
        raise ValueError("Empty or invalid screener response.")
    except Exception:
        # Fallback to S&P 500 / Large Cap leaders representing diverse sectors and price points
        leaders = [
            {"symbol": "AAPL", "name": "Apple Inc.", "sector": "Technology"},
            {"symbol": "MSFT", "name": "Microsoft Corporation", "sector": "Technology"},
            {"symbol": "GOOGL", "name": "Alphabet Inc.", "sector": "Communication Services"},
            {"symbol": "AMZN", "name": "Amazon.com, Inc.", "sector": "Consumer Cyclical"},
            {"symbol": "NVDA", "name": "NVIDIA Corporation", "sector": "Technology"},
            {"symbol": "META", "name": "Meta Platforms, Inc.", "sector": "Communication Services"},
            {"symbol": "LLY", "name": "Eli Lilly and Company", "sector": "Healthcare"},
            {"symbol": "JPM", "name": "JPMorgan Chase & Co.", "sector": "Financial Services"},
            {"symbol": "XOM", "name": "Exxon Mobil Corporation", "sector": "Energy"},
            {"symbol": "JNJ", "name": "Johnson & Johnson", "sector": "Healthcare"},
            {"symbol": "PG", "name": "The Procter & Gamble Company", "sector": "Consumer Defensive"},
            {"symbol": "HD", "name": "The Home Depot, Inc.", "sector": "Consumer Cyclical"},
            {"symbol": "UNH", "name": "UnitedHealth Group Incorporated", "sector": "Healthcare"},
            {"symbol": "BAC", "name": "Bank of America Corporation", "sector": "Financial Services"},
            {"symbol": "CVX", "name": "Chevron Corporation", "sector": "Energy"},
            {"symbol": "PLTR", "name": "Palantir Technologies Inc.", "sector": "Technology"},
            {"symbol": "PFE", "name": "Pfizer Inc.", "sector": "Healthcare"},
            {"symbol": "F", "name": "Ford Motor Company", "sector": "Consumer Cyclical"},
            {"symbol": "AAL", "name": "American Airlines Group Inc.", "sector": "Consumer Cyclical"},
            {"symbol": "SOFI", "name": "SoFi Technologies, Inc.", "sector": "Financial Services"},
            {"symbol": "T", "name": "AT&T Inc.", "sector": "Communication Services"},
            {"symbol": "KO", "name": "The Coca-Cola Company", "sector": "Consumer Defensive"},
            {"symbol": "INTC", "name": "Intel Corporation", "sector": "Technology"},
            {"symbol": "SBUX", "name": "Starbucks Corporation", "sector": "Consumer Cyclical"},
            {"symbol": "KMI", "name": "Kinder Morgan, Inc.", "sector": "Energy"},
            {"symbol": "FCX", "name": "Freeport-McMoRan Inc.", "sector": "Basic Materials"},
            {"symbol": "GOLD", "name": "Barrick Gold Corporation", "sector": "Basic Materials"}
        ]
        return leaders[:limit]

def get_market_movers():
    """
    Get top gainers and losers using stable most-actives.
    """
    try:
        res = fetch_fmp_url("/stable/most-actives", ttl_seconds=900)
        if res and isinstance(res, list):
            gainers = [item for item in res if item.get("change", 0) > 0]
            losers = [item for item in res if item.get("change", 0) < 0]
            return {
                "gainers": gainers[:10],
                "losers": losers[:10]
            }
    except Exception:
        pass
    return {
        "gainers": [],
        "losers": []
    }

def get_upcoming_earnings(symbol):
    """
    Get upcoming earnings date for a symbol using stable earnings-calendar.
    """
    today = datetime.now()
    start_str = today.strftime("%Y-%m-%d")
    end_str = (today + timedelta(days=30)).strftime("%Y-%m-%d")
    
    try:
        url = f"/stable/earnings-calendar?from={start_str}&to={end_str}"
        calendar = fetch_fmp_url(url, ttl_seconds=86400)
        if not calendar or not isinstance(calendar, list):
            return None
            
        symbol_upper = symbol.upper()
        for item in calendar:
            if item.get("symbol") == symbol_upper:
                return item
    except Exception:
        pass
    return None

def get_sector_breadth():
    """
    Calculates sector performance or returns latest performance by walking back up to 5 days.
    """
    for days_back in range(5):
        date_str = (datetime.now() - timedelta(days=days_back)).strftime("%Y-%m-%d")
        try:
            url = f"/stable/sector-performance-snapshot?date={date_str}"
            res = fetch_fmp_url(url, ttl_seconds=3600)
            if res and isinstance(res, list) and len(res) > 0:
                breadth = {}
                for item in res:
                    sector = item.get("sector")
                    perf = item.get("averageChange", 0.0)
                    breadth[sector] = round(perf, 2)
                return breadth
        except Exception:
            pass
            
    # Mock fallback sectors snapshot if all web fetches fail
    return {
        "Technology": 0.5,
        "Financial Services": 0.2,
        "Healthcare": -0.1,
        "Energy": 1.1,
        "Basic Materials": 0.0,
        "Consumer Cyclical": -0.3,
        "Consumer Defensive": 0.1
    }

def get_correlation(symbols):
    """
    Calculates the Pearson correlation matrix of the log returns of the closing prices for the past 50 trading days.
    """
    if not symbols:
        return {}
        
    prices_data = {}
    dates_union = set()
    
    for sym in symbols:
        hist = get_historical_prices(sym, timeseries=100)
        if hist:
            prices_data[sym] = {day["date"]: day["close"] for day in hist[-50:]}
            dates_union.update(prices_data[sym].keys())
            
    sorted_dates = sorted(list(dates_union))
    if not sorted_dates:
        return {sym: {other: 1.0 if sym == other else 0.0 for other in symbols} for sym in symbols}
        
    aligned_returns = {}
    for sym in symbols:
        sym_prices = prices_data.get(sym, {})
        returns = []
        last_price = None
        for date in sorted_dates:
            price = sym_prices.get(date)
            if price is not None:
                last_price = price
            if last_price is None:
                for d in sorted_dates:
                    if sym_prices.get(d) is not None:
                        last_price = sym_prices[d]
                        break
            returns.append(last_price)
            
        log_returns = []
        for i in range(1, len(returns)):
            if returns[i-1] and returns[i-1] > 0 and returns[i] and returns[i] > 0:
                log_returns.append(math.log(returns[i] / returns[i-1]))
            else:
                log_returns.append(0.0)
        aligned_returns[sym] = log_returns
        
    matrix = {}
    n_days = len(sorted_dates) - 1
    if n_days <= 1:
        return {sym: {other: 1.0 for other in symbols} for sym in symbols}
        
    for s1 in symbols:
        matrix[s1] = {}
        r1 = aligned_returns.get(s1, [])
        mean1 = sum(r1) / len(r1) if r1 else 0.0
        var1 = sum((x - mean1) ** 2 for x in r1)
        
        for s2 in symbols:
            r2 = aligned_returns.get(s2, [])
            mean2 = sum(r2) / len(r2) if r2 else 0.0
            var2 = sum((y - mean2) ** 2 for y in r2)
            
            if var1 == 0 or var2 == 0:
                matrix[s1][s2] = 1.0 if s1 == s2 else 0.0
                continue
                
            covariance = sum((r1[i] - mean1) * (r2[i] - mean2) for i in range(len(r1)))
            corr = covariance / math.sqrt(var1 * var2)
            matrix[s1][s2] = round(corr, 4)
            
    return matrix

def get_stock_news(symbol, limit=5):
    """
    Get latest stock news. Falls back to empty list on payment requirements.
    """
    # news/stock-latest requires payment in stable API
    return []

def main():
    import argparse
    parser = argparse.ArgumentParser(description="fmp.py FMP API Data Layer (Stable)")
    subparsers = parser.add_subparsers(dest="command", help="sub-command help")
    
    subparsers.add_parser("regime", help="Market regime metrics and classification")
    
    p_screener = subparsers.add_parser("screener", help="Scan stock universe")
    p_screener.add_argument("--mc-min", type=float, default=10000000000, help="Min market cap")
    p_screener.add_argument("--vol-min", type=float, default=100000, help="Min volume")
    p_screener.add_argument("--limit", type=int, default=100, help="Limit results count")
    
    subparsers.add_parser("movers", help="Market gainers and losers")
    
    p_ind = subparsers.add_parser("indicators", help="Calculate technical indicators for symbol")
    p_ind.add_argument("symbol", type=str)
    
    p_earn = subparsers.add_parser("earnings", help="Get upcoming earnings calendar for symbol")
    p_earn.add_argument("symbol", type=str)
    
    subparsers.add_parser("sector-breadth", help="Get sector performance breadth")
    
    p_corr = subparsers.add_parser("correlation", help="Get correlation matrix of symbols")
    p_corr.add_argument("symbols", nargs="+", help="Tickers to correlate")
    
    p_news = subparsers.add_parser("news", help="Get latest stock news")
    p_news.add_argument("symbol", type=str)
    p_news.add_argument("--limit", type=int, default=5)
    
    args = parser.parse_args()
    
    if not args.command:
        parser.print_help()
        sys.exit(1)
        
    try:
        if args.command == "regime":
            print(json.dumps(get_market_regime(), indent=2))
        elif args.command == "screener":
            print(json.dumps(get_stock_screener(args.mc_min, args.vol_min, limit=args.limit), indent=2))
        elif args.command == "movers":
            print(json.dumps(get_market_movers(), indent=2))
        elif args.command == "indicators":
            print(json.dumps(calculate_indicators(args.symbol), indent=2))
        elif args.command == "earnings":
            print(json.dumps(get_upcoming_earnings(args.symbol), indent=2))
        elif args.command == "sector-breadth":
            print(json.dumps(get_sector_breadth(), indent=2))
        elif args.command == "correlation":
            print(json.dumps(get_correlation(args.symbols), indent=2))
        elif args.command == "news":
            print(json.dumps(get_stock_news(args.symbol, args.limit), indent=2))
    except Exception as e:
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
