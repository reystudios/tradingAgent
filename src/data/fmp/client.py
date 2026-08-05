import os
import time
import logging
import requests
import asyncio
from typing import Dict, Any, List, Optional
from data.fmp.cache import get_cache_key, get_cached_response, set_cached_response

logger = logging.getLogger("fmp.client")

# Define default TTLs for FMP endpoints (in seconds)
DEFAULT_TTLS = {
    "profile": 86400,          # 1 day
    "key-metrics-ttm": 86400,  # 1 day
    "financial-growth": 86400, # 1 day
    "stock/actives": 300,      # 5 minutes
    "stock/gainers": 300,      # 5 minutes
    "stock/losers": 300,       # 5 minutes
    "quote": 10,               # 10 seconds
    "stock_news": 600          # 10 minutes
}

class FMPClient:
    def __init__(self, api_key: Optional[str] = None, base_url: str = "https://financialmodelingprep.com/api/v3"):
        self.api_key = api_key or os.getenv("FMP_API_KEY")
        self.base_url = base_url
        self.rate_limit_delay = 0.1 # 10 requests per second rate limit
        self.last_request_time = 0.0

    async def init_session(self):
        pass

    async def close(self):
        pass

    def _mask_key(self, url: str) -> str:
        if not self.api_key:
            return url
        return url.replace(self.api_key, "FMP_API_KEY_MASKED")

    def _get_endpoint_ttl(self, endpoint: str) -> int:
        for prefix, ttl in DEFAULT_TTLS.items():
            if endpoint.startswith(prefix):
                return ttl
        return 0

    async def _request(self, endpoint: str, params: Optional[Dict[str, Any]] = None, version: str = "v3") -> Optional[Any]:
        # 1. Check Cache first
        ttl = self._get_endpoint_ttl(endpoint)
        cache_key = None
        if ttl > 0:
            cache_key = get_cache_key(endpoint, params)
            cached_data = get_cached_response(cache_key, ttl)
            if cached_data is not None:
                logger.debug(f"Cache hit for FMP endpoint: {endpoint}")
                return cached_data

        # 2. If Cache Miss, execute HTTP request using requests + executor
        # Enforce rate limit (10 req/sec)
        now = time.time()
        elapsed = now - self.last_request_time
        if elapsed < self.rate_limit_delay:
            await asyncio.sleep(self.rate_limit_delay - elapsed)
        
        url = f"https://financialmodelingprep.com/api/{version}/{endpoint}"
        
        req_params = params.copy() if params else {}
        if self.api_key:
            req_params["apikey"] = self.api_key
            
        # Retries with exponential backoff
        retries = 3
        backoff = 1.0
        for attempt in range(retries):
            try:
                self.last_request_time = time.time()
                loop = asyncio.get_event_loop()
                response = await loop.run_in_executor(
                    None, 
                    lambda: requests.get(url, params=req_params, timeout=10.0)
                )
                if response.status_code == 200:
                    res_json = response.json()
                    # Update Cache
                    if ttl > 0 and cache_key and res_json is not None:
                        set_cached_response(cache_key, res_json)
                    return res_json
                elif response.status_code == 429:
                    logger.warning(f"FMP rate limit hit on {endpoint}. Attempt {attempt+1}/{retries}. Sleeping...")
                    await asyncio.sleep(backoff)
                else:
                    logger.error(f"FMP request failed: HTTP {response.status_code} on {endpoint}")
                    return None
            except Exception as e:
                logger.error(f"FMP request exception on {endpoint}: {e}")
                if attempt == retries - 1:
                    return None
                await asyncio.sleep(backoff)
            backoff *= 2.0
            
        return None

    async def get_profile(self, symbol: str) -> Optional[List[Dict[str, Any]]]:
        return await self._request(f"profile/{symbol}")

    async def get_quote(self, symbol: str) -> Optional[List[Dict[str, Any]]]:
        return await self._request(f"quote/{symbol}")

    async def get_key_metrics(self, symbol: str) -> Optional[List[Dict[str, Any]]]:
        return await self._request(f"key-metrics-ttm/{symbol}")

    async def get_financial_growth(self, symbol: str) -> Optional[List[Dict[str, Any]]]:
        return await self._request(f"financial-growth/{symbol}")

    async def get_market_actives(self) -> Optional[List[Dict[str, Any]]]:
        return await self._request("stock/actives")

    async def get_market_gainers(self) -> Optional[List[Dict[str, Any]]]:
        return await self._request("stock/gainers")

    async def get_market_losers(self) -> Optional[List[Dict[str, Any]]]:
        return await self._request("stock/losers")

    async def get_stock_news(self, tickers: List[str], limit: int = 20) -> Optional[List[Dict[str, Any]]]:
        ticker_str = ",".join(tickers)
        return await self._request("stock_news", {"tickers": ticker_str, "limit": limit})
