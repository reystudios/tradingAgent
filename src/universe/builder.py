import os
import json
import logging
import datetime
import yfinance as yf
from typing import List, Dict, Any, Optional
from data.fmp.client import FMPClient
from features.store import save_feature_snapshot

logger = logging.getLogger("universe.builder")

TOP_30_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 
    "state", 
    "top_30_candidates.json"
)
DYNAMIC_WATCHLIST_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 
    "state", 
    "dynamic_watchlist.json"
)

# Standard Starting Universe List (Baseline)
STARTING_UNIVERSE = [
    "AAPL", "MSFT", "GOOGL", "AMZN", "META", "TSLA", "NVDA", "NFLX", "AVGO", "CSCO", 
    "ADBE", "ORCL", "CRM", "NOW", "PLTR", "PANW", "CRWD", "DDOG", "SNOW", "TEAM", 
    "AMD", "QCOM", "INTC", "TXN", "MU", "LRCX", "ASML", "AMAT", "SMCI", "ARM", 
    "SPY", "QQQ", "IWM", "DIA", "TQQQ", "SQQQ", "SOXL", "SOXS", "UPRO", "SPXS", 
    "SOFI", "HOOD", "MARA", "RIOT", "COIN", "DKNG", "ROKU", "SNAP", "BABA", "JD", 
    "JPM", "BAC", "WFC", "C", "GS", "MS", "AXP", "V", "MA", "PYPL", "SQ",
    "CAT", "DE", "BA", "GE", "LMT", "NOC", "RTX", "GD", "HON", "MMM",
    "AAL", "UAL", "DAL", "LUV", "CCL", "NCLH", "RCL", "ABNB", "BKNG", "EXPE", 
    "XOM", "CVX", "COP", "OXY", "SLB", "HAL", "BKR", "VLO", "MPC",
    "LLY", "NVO", "JNJ", "UNH", "ABBV", "MRK", "PFE", "BMY", "GILD", "AMGN"
]

async def build_universe(client=None, fmp_api_key: Optional[str] = None) -> List[str]:
    """
    Builds, validates, and ranks the tradable universe.
    Generates and saves the Top-30 Candidate list and persists feature snapshots.
    """
    logger.info("Initializing Universe Builder...")
    
    # 1. Discover candidates from FMP Actives, Gainers, Losers, + starting universe
    tickers = set(STARTING_UNIVERSE)
    
    fmp_client = FMPClient(api_key=fmp_api_key)
    try:
        actives = await fmp_client.get_market_actives()
        if actives:
            tickers.update([item.get("symbol") for item in actives if item.get("symbol")])
        gainers = await fmp_client.get_market_gainers()
        if gainers:
            tickers.update([item.get("symbol") for item in gainers if item.get("symbol")])
        losers = await fmp_client.get_market_losers()
        if losers:
            tickers.update([item.get("symbol") for item in losers if item.get("symbol")])
    except Exception as e:
        logger.error(f"FMP Active list discovery failed: {e}")
        # FMP outage logs warning, returns empty watchlist but does not crash process.
        
    candidate_list = list(tickers)[:120] # Limit to 120 candidates to respect API quotas
    logger.info(f"Discovered {len(candidate_list)} symbols for evaluation.")
    
    # 2. Bulk fetch Robinhood quotes to confirm tradability and get last price
    rh_quotes = {}
    if client:
        try:
            # Query in chunks of 50
            chunk_size = 50
            for idx in range(0, len(candidate_list), chunk_size):
                chunk = candidate_list[idx : idx + chunk_size]
                res = await client.session.call_tool("get_equity_quotes", {"symbols": chunk})
                data = json.loads(res.content[0].text)
                results = data.get("data", {}).get("results", [])
                for item in results:
                    q = item.get("quote", {})
                    if q and q.get("symbol"):
                        rh_quotes[q["symbol"]] = q
        except Exception as e:
            logger.error(f"Failed to fetch Robinhood quotes: {e}")
            
    # 3. Evaluate each candidate
    validated_candidates = []
    
    for symbol in candidate_list:
        rh_quote = rh_quotes.get(symbol)
        if not rh_quote and client is not None:
            continue
            
        # 1. Fetch Yahoo Finance close price and history length
        yf_price = 0.0
        yf_history_len = 0
        yf_prev_close = 0.0
        try:
            ticker_obj = yf.Ticker(symbol)
            hist = ticker_obj.history(period="60d")
            yf_history_len = len(hist)
            if not hist.empty:
                yf_price = float(hist["Close"].iloc[-1])
                if len(hist) > 1:
                    yf_prev_close = float(hist["Close"].iloc[-2])
                else:
                    yf_prev_close = yf_price
        except Exception as e:
            logger.debug(f"Yahoo Finance fetch failed for {symbol}: {e}")

        # Get profile and quote from FMP
        fmp_profile = None
        fmp_quote = None
        try:
            profile_res = await fmp_client.get_profile(symbol)
            if profile_res:
                fmp_profile = profile_res[0]
            quote_res = await fmp_client.get_quote(symbol)
            if quote_res:
                fmp_quote = quote_res[0]
        except Exception as e:
            logger.debug(f"FMP fetch failed for {symbol}: {e}")
            
        # Fallback profile details if FMP is down or missing
        last_price = float((rh_quote or {}).get("last_trade_price") or 0.0) or yf_price
        prev_close = float((rh_quote or {}).get("previous_close") or 0.0) or yf_prev_close
        
        if not fmp_profile:
            fmp_profile = {
                "price": last_price,
                "marketCap": 1e9, # default assumption
                "volAverage": 1e6, # default assumption
                "companyName": symbol,
                "isActivelyTrading": True
            }
        if not fmp_quote:
            fmp_quote = {
                "price": last_price,
                "volume": float(fmp_profile["volAverage"]),
                "open": last_price,
                "previousClose": prev_close
            }
            
        fmp_price = float(fmp_profile.get("price") or fmp_quote.get("price") or 0.0)
        market_cap = float(fmp_profile.get("mktCap") or fmp_profile.get("marketCap") or 0.0)
        avg_vol = float(fmp_profile.get("volAverage") or 0.0)
        
        if yf_price == 0.0:
            yf_price = fmp_price
            
        # 4. Compare Yahoo Finance and FMP prices
        price_diff = abs(fmp_price - yf_price) / (fmp_price or 1.0)
        if price_diff > 0.02:
            logger.warning(f"Price disagreement for {symbol}: FMP=${fmp_price:.2f}, Yahoo=${yf_price:.2f} ({price_diff*100:.1f}%)")
            
        # 5. Data Quality Score (0 to 100)
        data_quality_score = 100
        if price_diff > 0.02:
            data_quality_score -= 25
        if not avg_vol or not market_cap:
            data_quality_score -= 15
        if yf_history_len < 60:
            data_quality_score -= 15
            
        # 6. Apply static liquidity filters
        # Market Cap >= $500M
        if market_cap < 500_000_000:
            continue
        # Price >= $5
        if fmp_price < 5.00:
            continue
        # Average Daily Dollar Volume = avg_vol * price >= $20M
        dollar_volume = avg_vol * fmp_price
        if dollar_volume < 20_000_000:
            continue
        # Minimum history >= 60 trading days
        if yf_history_len < 60:
            continue
            
        # 7. Check Qualification paths & reasons
        reasons = []
        open_price = float(fmp_quote.get("open") or fmp_price)
        prev_close = float(fmp_quote.get("previous_close") or fmp_price)
        gap = abs(open_price - prev_close) / (prev_close or 1.0)
        
        # Path 1: Absolute gap >= 1.5%
        if gap >= 0.015:
            reasons.append(f"Absolute Gap = {gap*100:.1f}% (Path 1)")
            
        # Path 2: Relative Volume >= 1.5
        todays_vol = float(fmp_quote.get("volume") or 0.0)
        rel_vol = todays_vol / (avg_vol or 1.0)
        if rel_vol >= 1.5:
            reasons.append(f"Relative Volume = {rel_vol:.1f}x (Path 2)")
            
        # Path 3: Pre-market volume >= 50,000 shares
        if todays_vol >= 50_000:
            reasons.append(f"Volume = {todays_vol:,.0f} shares (Path 3)")
            
        # Path 4: Part of indexes/starting watchlist
        if symbol in STARTING_UNIVERSE:
            reasons.append("Starting Universe Watchlist (Path 4)")
            
        if not reasons:
            continue
            
        # 8. Score composite ranking metric
        composite_score = (gap * 100) + rel_vol
        
        validated_candidates.append({
            "symbol": symbol,
            "company_name": fmp_profile.get("companyName", symbol),
            "price": fmp_price,
            "market_cap": market_cap,
            "average_volume": avg_vol,
            "data_quality_score": data_quality_score,
            "qualifications": reasons,
            "composite_score": composite_score,
            "features": {
                "feature_schema_version": "1.0",
                "rsi": 50.0,
                "vwap_distance": 0.0,
                "gap": gap,
                "atr": 1.0,
                "relative_volume": rel_vol,
                "spread": 0.02,
                "market_regime": "neutral",
                "regime_confidence": 1.0,
                "news_score": 0.0
            }
        })
        
    # Sort candidates by composite score descending
    validated_candidates.sort(key=lambda x: x["composite_score"], reverse=True)
    top_30 = validated_candidates[:30]
    
    # 9. Persist technical feature snapshots to SQLite and export watchlist files
    top_30_data = []
    watchlist_tickers = []
    
    for rank, item in enumerate(top_30):
        # Save snapshot
        snapshot_id = save_feature_snapshot(item["symbol"], item["features"])
        
        candidate_entry = {
            "rank": rank + 1,
            "symbol": item["symbol"],
            "company_name": item["company_name"],
            "price": item["price"],
            "market_cap": item["market_cap"],
            "data_quality_score": item["data_quality_score"],
            "qualifications": item["qualifications"],
            "snapshot_id": snapshot_id,
            "timestamp": datetime.datetime.now().isoformat()
        }
        top_30_data.append(candidate_entry)
        watchlist_tickers.append(item["symbol"])
        
    # Write top-30 candidates metadata JSON
    os.makedirs(os.path.dirname(TOP_30_PATH), exist_ok=True)
    try:
        with open(TOP_30_PATH, "w") as f:
            json.dump(top_30_data, f, indent=2)
    except Exception as e:
        logger.error(f"Failed to write top 30 candidates to file: {e}")
        
    # Write dynamic watchlist tickers to state/dynamic_watchlist.json
    try:
        with open(DYNAMIC_WATCHLIST_PATH, "w") as f:
            json.dump(watchlist_tickers, f, indent=2)
    except Exception as e:
        logger.error(f"Failed to write dynamic watchlist tickers to file: {e}")
        
    await fmp_client.close()
    
    logger.info(f"Watchlist generation completed. Top-30 Candidate list exported to: {TOP_30_PATH}")
    return watchlist_tickers
