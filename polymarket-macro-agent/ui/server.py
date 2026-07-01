"""
Operator UI backend — FastAPI read layer over the SAME SQLite tables the daemons write.

No separate data pipeline: every endpoint just reads logger's tables. Chosen over
Streamlit because the daemon-health strip and the live combination feed need to refresh
independently without a full top-to-bottom rerun, and read-only endpoints over the WAL
DB (which five processes are concurrently writing) compose cleanly with a polling SPA.

Launched via `cli.py ui`.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import config
import logger
from shared import signal_bus
from shared.models import Signal

app = FastAPI(title="Polymarket Macro Edge Agent")
STATIC_DIR = Path(__file__).parent / "static"


@app.get("/api/health")
def api_health():
    now = datetime.now(timezone.utc)
    rows = logger.get_health()
    out = []
    for r in rows:
        last_beat = r.get("last_beat")
        stale = True
        if last_beat:
            try:
                age = (now - datetime.fromisoformat(last_beat)).total_seconds()
                stale = age > 3 * config.SIGNAL_TTL_SECONDS.get(r["agent"], 900)
            except (ValueError, TypeError):
                pass
        out.append({**r, "stale": stale})
    return out


@app.get("/api/items")
def api_items():
    """Latest reading from each sub-agent per tracked item, with a fresh flag so it's
    visually obvious which items have enough live signals to be edge-eligible."""
    now = datetime.now(timezone.utc)
    items = []
    for item in config.WATCHLIST:
        latest = logger.latest_signals_for_item(item.key)
        readings = {}
        for stype in ("quant", "sentiment", "buzz", "calendar"):
            row = latest.get(stype)
            if not row:
                readings[stype] = None
                continue
            sig = Signal(row["tracked_item"], row["signal_type"], row["direction"],
                         row["confidence"], row.get("detail", "") or "", row["published_at"])
            readings[stype] = {
                "direction": sig.direction,
                "confidence": round(sig.confidence, 3),
                "detail": (sig.detail or "")[:160],
                "published_at": sig.published_at,
                "fresh": signal_bus.is_fresh(sig, now),
                "age_sec": int(sig.age_seconds(now)),
            }
        q = readings.get("quant")
        eligible = bool(q and q["fresh"] and q["direction"] != "neutral")
        items.append({"key": item.key, "name": item.name,
                      "asset_class": item.asset_class,
                      "eligible": eligible, "readings": readings})
    return items


@app.get("/api/combinations")
def api_combinations(limit: int = 60):
    return logger.get_recent_combinations(limit=limit)


@app.get("/api/trades")
def api_trades(limit: int = 40):
    return logger.get_recent_trades(limit=limit)


@app.get("/api/calibration")
def api_calibration():
    return logger.get_calibration_by_combination()


@app.get("/api/config")
def api_config():
    return {"dry_run": config.DRY_RUN, "max_bet_usd": config.MAX_BET_USD,
            "daily_loss_limit_usd": config.DAILY_LOSS_LIMIT_USD,
            "edge_threshold": config.EDGE_THRESHOLD,
            "confidence_floor": config.COMBINATION_CONFIDENCE_FLOOR,
            "ttl": config.SIGNAL_TTL_SECONDS}


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def run_server(host: str = "127.0.0.1", port: int = 8787):
    import uvicorn
    uvicorn.run(app, host=host, port=port, log_level="warning")
