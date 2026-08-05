import os
import json
import time
import hashlib
import logging
from typing import Any, Optional

logger = logging.getLogger("fmp.cache")

CACHE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), 
    "state", 
    "cache"
)

def get_cache_key(endpoint: str, params: Optional[dict] = None) -> str:
    key_str = f"{endpoint}:{json.dumps(params, sort_keys=True)}"
    return hashlib.md5(key_str.encode("utf-8")).hexdigest()

def get_cached_response(key: str, ttl_seconds: int) -> Optional[Any]:
    cache_path = os.path.join(CACHE_DIR, f"{key}.json")
    if not os.path.exists(cache_path):
        return None
        
    try:
        with open(cache_path, "r") as f:
            entry = json.load(f)
        cached_time = entry.get("timestamp", 0.0)
        if time.time() - cached_time < ttl_seconds:
            return entry.get("data")
    except Exception as e:
        logger.debug(f"Failed to read cache entry: {e}")
        
    return None

def set_cached_response(key: str, data: Any):
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache_path = os.path.join(CACHE_DIR, f"{key}.json")
    entry = {
        "timestamp": time.time(),
        "data": data
    }
    try:
        with open(cache_path, "w") as f:
            json.dump(entry, f)
    except Exception as e:
        logger.debug(f"Failed to write cache entry: {e}")
