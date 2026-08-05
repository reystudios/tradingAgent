import os
import json
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

logger = logging.getLogger("gate.pdt_tracker")

def get_rolling_day_trade_count() -> int:
    """
    Returns the number of day trades recorded in the rolling 5-day calendar window.

    Deduplicates bursts of same-symbol records within a 5-minute window before
    counting. A known bug (documented in trading-dashboard's deduplicateLedger())
    wrote multiple identical fills a few seconds apart for a single real round
    trip — e.g. 12 "NFLX" records logged within 3 minutes on 2026-07-21 from
    what was actually a handful of real closes. Counting each write as a
    separate day trade inflated this rolling count well past reality and
    blocked real trading under the PDT cap for unrelated reasons. Genuine
    repeat round trips on the same symbol later in the day (spaced by more
    than 5 minutes) still each count.
    """
    repo_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    pdt_path = os.path.join(repo_dir, "state", "day_trades.jsonl")
    if not os.path.exists(pdt_path):
        return 0

    ny_tz = ZoneInfo("America/New_York")
    now = datetime.now(ny_tz)
    cutoff = now - timedelta(days=5)
    burst_window = timedelta(minutes=5)

    records = []
    try:
        with open(pdt_path, "r") as f:
            for line in f:
                if not line.strip():
                    continue
                record = json.loads(line)
                record_ts = datetime.fromisoformat(record["ts"]).astimezone(ny_tz)
                if record_ts >= cutoff:
                    records.append((record_ts, record.get("symbol")))
    except Exception as e:
        logger.error(f"Failed to calculate rolling day trade count: {e}")
        return 0

    records.sort(key=lambda r: r[0])
    last_seen: dict = {}
    count = 0
    for ts, symbol in records:
        prev = last_seen.get(symbol)
        if prev is None or (ts - prev) > burst_window:
            count += 1
        last_seen[symbol] = ts

    return count

def record_day_trade(symbol: str):
    """
    Logs a day trade to state/day_trades.jsonl.
    """
    repo_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    pdt_path = os.path.join(repo_dir, "state", "day_trades.jsonl")
    
    ny_tz = ZoneInfo("America/New_York")
    now = datetime.now(ny_tz)
    
    record = {
        "ts": now.isoformat(),
        "symbol": symbol
    }
    
    try:
        with open(pdt_path, "a") as f:
            f.write(json.dumps(record) + "\n")
        logger.info(f"[PDT Tracker] Recorded day trade for {symbol}. Rolling count is now {get_rolling_day_trade_count()}.")
    except Exception as e:
        logger.error(f"Failed to write day trade record: {e}")
