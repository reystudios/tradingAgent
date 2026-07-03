"""
Operator UI backend — FastAPI read layer over the SAME SQLite tables the daemons write.

No separate data pipeline: every endpoint just reads logger's tables. Chosen over
Streamlit because the daemon-health strip and the live combination feed need to refresh
independently without a full top-to-bottom rerun, and read-only endpoints over the WAL
DB (which five processes are concurrently writing) compose cleanly with a polling SPA.

Launched via `cli.py ui`.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import config
import logger
from shared import fees, lifecycle, signal_bus
from shared.models import Signal

app = FastAPI(title="Kalshi Macro Edge Agent")
STATIC_DIR = Path(__file__).parent / "static"
# Built React app (ui/frontend/dist) when present; otherwise the legacy single-file static UI.
DIST_DIR = Path(__file__).parent / "frontend" / "dist"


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
        for stype in ("quant", "sentiment", "buzz", "calendar", "history"):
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
        # Underlying spot price, parsed from the quant reading's "last <price>" tail.
        price = None
        if q:
            pm = re.search(r"last\s+([0-9][0-9,]*\.?[0-9]*)", q.get("detail", ""))
            if pm:
                try:
                    price = float(pm.group(1).replace(",", ""))
                except ValueError:
                    price = None
        items.append({"key": item.key, "name": item.name,
                      "asset_class": item.asset_class, "price": price,
                      "eligible": eligible, "readings": readings})
    return items


@app.get("/api/combinations")
def api_combinations(limit: int = 60, fired: int | None = None,
                     offset: int = 0, sort: str = "recent"):
    return logger.get_recent_combinations(limit=limit, fired=fired, offset=offset, sort=sort)


_TICKER_STRIKE_RE = re.compile(r"-[A-Z]+([0-9]+(?:\.[0-9]+)?)$")   # …-T4397.99 / …-B66750
_QUESTION_STRIKE_RE = re.compile(r"(?:above|below|>=|<=|reach|hit)\D{0,6}\$?([0-9][0-9,]*(?:\.[0-9]+)?)", re.I)


def _bet_target(question: str, side: str, market_id: str) -> str | None:
    """Plain-English of what we're betting on, e.g. YES on 'close above 4397.99' -> '≥ $4,397.99'.
    The strike comes from the Kalshi ticker (reliable) and falls back to the question, so we
    never mistake a date for the price."""
    mt = _TICKER_STRIKE_RE.search(market_id or "")
    strike = mt.group(1) if mt else None
    if strike is None:
        mq = _QUESTION_STRIKE_RE.search(question or "")
        strike = mq.group(1) if mq else None
    if strike is None:
        return None
    val = f"${strike}"
    ql = (question or "").lower()
    if "above" in ql or "or higher" in ql or "greater" in ql or ">=" in ql:
        return (f"≥ {val}" if side == "YES" else f"< {val}")
    if "below" in ql or "or lower" in ql or "less" in ql or "<=" in ql:
        return (f"≤ {val}" if side == "YES" else f"> {val}")
    return (f"~ {val}" if side == "YES" else f"not ~ {val}")   # range / "at" markets


@app.get("/api/trades")
def api_trades(limit: int = 40):
    """Recent trades enriched for the UI: per-trade P/L (realized on resolution, else marked to
    the current YES price), the price we're betting on (target), entry vs current mark, fee, and
    shares — everything the click-to-expand detail needs."""
    trades = logger.get_recent_trades(limit=limit)
    outcomes = logger.get_outcomes_map()
    prices = logger.get_market_prices_map()
    open_statuses = ("dry_run", "filled", "executed")
    for t in trades:
        amount = t.get("amount_usd") or 0.0
        side = t.get("side", "YES")
        entry = t.get("entry_price")
        if entry is None:
            mp = t.get("market_price") or 0.5
            entry = mp if side == "YES" else round(1 - mp, 4)
        shares = round(amount / entry, 2) if entry and entry > 0 else 0.0
        fee = fees.entry_fee(entry, amount)

        cur_yes = prices.get(t.get("market_id"))
        cur_side = (cur_yes if side == "YES" else max(0.0, round(1 - cur_yes, 4))) if cur_yes is not None else None

        pnl, resolved, outcome = 0.0, False, None
        oc = outcomes.get(t.get("id"))
        if oc:
            pnl, resolved, outcome = (oc["pnl"] or 0.0), True, oc["result"]
        elif t.get("status") in open_statuses and cur_side is not None and entry > 0:
            pnl = round(shares * cur_side - amount - fee, 2)

        t["pnl"] = round(pnl, 2)
        t["pnl_pct"] = round(pnl / amount * 100, 1) if amount else 0.0
        t["resolved"] = resolved
        t["outcome"] = outcome
        t["entry_side_price"] = round(entry, 4)
        t["current_side_price"] = round(cur_side, 4) if cur_side is not None else None
        t["shares"] = shares
        t["fee"] = fee
        t["target"] = _bet_target(t.get("market_question", ""), side, t.get("market_id", ""))
    return trades


@app.get("/api/calibration")
def api_calibration():
    return logger.get_calibration_by_combination()


@app.get("/api/performance")
def api_performance():
    """Where the agent actually makes money: trades / resolved / wins / realized PnL / open
    exposure grouped by tracked item, by market horizon (daily/weekly/monthly), and both —
    plus the (item, horizon) calibration buckets that veto/boost edge evaluation."""
    out = logger.get_performance_breakdown()
    out["buckets"] = logger.get_calibration_by_bucket()
    out["bucket_min_samples"] = config.HORIZON_MIN_SAMPLES
    out["bucket_accuracy_floor"] = config.HORIZON_ACCURACY_FLOOR
    return out


@app.get("/api/risk")
def api_risk():
    """Capital state: bankroll, deployed exposure, headroom, and per-item / per-group breakdown
    with the correlation cap — so it's visible the agent isn't over-committing."""
    bankroll = config.BANKROLL_USD
    equity = bankroll + logger.get_realized_pnl()   # capital base compounds with realized P/L
    open_exp = logger.get_open_exposure()
    exp_by_item = logger.get_exposure_by_item()
    per_item = []
    by_group: dict[str, float] = {}
    for it in config.WATCHLIST:
        e = round(exp_by_item.get(it.key, 0.0), 2)
        per_item.append({"item": it.key, "asset_class": it.asset_class, "exposure": e,
                         "open": logger.count_open_positions(it.key)})
        by_group[it.asset_class] = round(by_group.get(it.asset_class, 0.0) + e, 2)
    return {
        "bankroll": round(equity, 2),
        "open_exposure": round(open_exp, 2),
        "available": round(equity - open_exp, 2),
        "max_exposure": round(equity * config.MAX_OPEN_EXPOSURE_FRACTION, 2),
        "max_group_exposure": round(equity * config.MAX_GROUP_EXPOSURE_FRACTION, 2),
        "max_bet": round(min(bankroll * config.MAX_TRADE_FRACTION, config.MAX_BET_USD), 2),
        "per_item": sorted(per_item, key=lambda r: r["exposure"], reverse=True),
        "by_group": by_group,
    }


# Real bankroll — what sizing/exposure are fractions of (config.BANKROLL_USD).
def _bankroll() -> float:
    return config.BANKROLL_USD


def _norm_ts(t: str) -> str:
    """Normalize DB timestamps ('YYYY-MM-DD HH:MM:SS' or ISO) to a comparable/sortable
    'YYYY-MM-DD HH:MM:SS' string."""
    return (t or "")[:19].replace("T", " ")


_WINDOWS = {"1D": timedelta(days=1), "1W": timedelta(weeks=1), "1M": timedelta(days=30)}


@app.get("/api/portfolio")
def api_portfolio():
    """Headline money numbers for the portfolio panel. Realized PnL is 0 until markets
    resolve in calibration; open_exposure is live committed capital (dry-run counts)."""
    bankroll = _bankroll()
    realized = logger.get_realized_pnl()
    open_exposure = logger.get_open_exposure()
    committed_today = abs(logger.get_daily_pnl())
    equity = bankroll + realized
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    realized_today = sum(p["pnl"] for p in logger.get_realized_pnl_points()
                         if _norm_ts(p["t"]).startswith(today))

    # Max drawdown on the realized equity curve (peak-to-trough), and total fees paid.
    eq = peak = bankroll
    max_dd = 0.0
    for p in logger.get_realized_pnl_points():
        eq += p["pnl"]
        peak = max(peak, eq)
        max_dd = max(max_dd, peak - eq)
    fees_total = 0.0
    for t in logger.get_recent_trades(limit=5000):
        e = t.get("entry_price")
        if e is None:
            mp = t.get("market_price") or 0.5
            e = mp if t.get("side") == "YES" else round(1 - mp, 4)
        fees_total += fees.entry_fee(e, t.get("amount_usd") or 0.0)

    return {
        "bankroll": round(bankroll, 2),
        "equity": round(equity, 2),
        "realized_pnl": round(realized, 2),
        "realized_pnl_pct": round(realized / bankroll * 100, 2) if bankroll else 0.0,
        "realized_today": round(realized_today, 2),
        "open_exposure": round(open_exposure, 2),
        "available": round(bankroll + realized - open_exposure, 2),
        "committed_today": round(committed_today, 2),
        "fees_total": round(fees_total, 2),
        "max_drawdown": round(max_dd, 2),
        "trades": logger.get_trade_stats(),
    }


@app.get("/api/series")
def api_series(window: str = "ALL"):
    """Time-series for the charts, filtered to a window (1D|1W|1M|ALL):
      - equity:    cumulative bankroll + running realized PnL (a flat line at bankroll
                   until outcomes resolve — honest, not faked)
      - committed: cumulative capital committed to trades over time
      - activity:  hourly {t, fired, evaluated} for the liveness sparkline
    """
    cutoff = None
    if window in _WINDOWS:
        cutoff = (datetime.now(timezone.utc) - _WINDOWS[window]).strftime("%Y-%m-%d %H:%M:%S")

    def _in_window(t: str) -> bool:
        return cutoff is None or _norm_ts(t) >= cutoff

    # Equity curve: baseline carries pre-window realized PnL so the window starts correctly.
    bankroll = _bankroll()
    equity, running = [], 0.0
    baseline = bankroll
    for p in logger.get_realized_pnl_points():
        running += p["pnl"]
        if _in_window(p["t"]):
            equity.append({"t": _norm_ts(p["t"]), "v": round(bankroll + running, 2)})
        else:
            baseline = bankroll + running
    now_ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    start_ts = cutoff or (equity[0]["t"] if equity else now_ts)
    equity = ([{"t": start_ts, "v": round(baseline, 2)}] + equity
              + [{"t": now_ts, "v": round(bankroll + running, 2)}])

    committed, ctot = [], 0.0
    for p in logger.get_trade_points():
        ctot += p["amount_usd"] or 0
        if _in_window(p["t"]):
            committed.append({"t": _norm_ts(p["t"]), "v": round(ctot, 2)})

    activity = [{"t": p["t"], "fired": p["fired"], "evaluated": p["evaluated"]}
                for p in logger.get_activity_points() if _in_window(p["t"] + ":00")]

    return {"window": window, "equity": equity,
            "committed": committed, "activity": activity}


@app.get("/api/config")
def api_config():
    return {"dry_run": config.DRY_RUN,
            "bankroll_usd": config.BANKROLL_USD,
            "max_bet_usd": round(min(config.BANKROLL_USD * config.MAX_TRADE_FRACTION, config.MAX_BET_USD), 2),
            "daily_loss_limit_usd": config.DAILY_LOSS_LIMIT_USD,
            "edge_threshold": config.EDGE_THRESHOLD,
            "confidence_floor": config.COMBINATION_CONFIDENCE_FLOOR,
            "ttl": config.SIGNAL_TTL_SECONDS,
            "llm_provider": logger.get_setting("llm_provider", config.LLM_PROVIDER),
            "has_claude_key": bool(config.ANTHROPIC_API_KEY),
            "has_gemini_key": bool(config.GEMINI_API_KEY)}


@app.post("/api/config/llm_provider")
def api_set_llm_provider(data: dict):
    provider = data.get("provider", "claude")
    if provider not in ("claude", "gemini"):
        return {"success": False, "error": "Invalid provider"}
    logger.set_setting("llm_provider", provider)
    return {"success": True, "provider": provider}


@app.get("/api/run_state")
def api_run_state():
    """running | paused | stopped. 'stopped' whenever no `start` daemon process is alive;
    otherwise the operator's running/paused setting."""
    daemons = any(r["role"] == "start" for r in lifecycle.running_roles())
    state = logger.get_setting("run_state", "running") if daemons else "stopped"
    if state not in ("running", "paused", "stopped"):
        state = "running"
    return {"state": state, "daemons_running": daemons}


@app.post("/api/run_state")
def api_set_run_state(data: dict):
    """running/paused toggle the master's evaluation; stopped shuts down the daemons AND this
    UI (via the shared stop-file), matching `cli.py stop`."""
    state = data.get("state")
    if state not in ("running", "paused", "stopped"):
        return {"success": False, "error": "invalid state"}
    logger.set_setting("run_state", state)
    if state == "stopped":
        lifecycle.request_stop()          # closes the daemons and this server
    return {"success": True, "state": state}


@app.get("/")
def index():
    # Prefer the built React app; fall back to the legacy static dashboard.
    if (DIST_DIR / "index.html").exists():
        return FileResponse(DIST_DIR / "index.html")
    return FileResponse(STATIC_DIR / "index.html")


# Serve the Vite build's hashed assets when present, plus the legacy static mount.
if (DIST_DIR / "assets").exists():
    app.mount("/assets", StaticFiles(directory=DIST_DIR / "assets"), name="assets")
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def run_server(host: str = "127.0.0.1", port: int = 8787):
    """Serve the dashboard. Honors the shared stop-file so `cli.py stop` closes the UI too,
    and tracks a pidfile so `cli.py status`/`stop` can see it."""
    import threading
    import time
    import uvicorn
    from shared import lifecycle

    lifecycle.clear_stop()                       # don't inherit a stale stop signal at launch
    lifecycle.write_pidfile("ui")
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning"))

    def _watch_stop():
        while not server.should_exit:
            if lifecycle.stop_requested():
                server.should_exit = True        # triggers uvicorn's graceful shutdown
                return
            time.sleep(1)

    threading.Thread(target=_watch_stop, daemon=True).start()
    try:
        server.run()
    finally:
        lifecycle.remove_pidfile("ui")
