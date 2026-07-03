"""
Calendar Agent — economic + earnings calendar.

Design note on ForexFactory: their terms/robots do NOT permit programmatic scraping, so
this agent does NOT scrape ForexFactory. It uses Financial Modeling Prep's (FMP) economic
calendar (rate decisions, CPI/PPI/NFP/GDP/PMI) and earnings calendar instead — the same
event/time/impact data via a documented API with a free tier.

A calendar signal is directionally NEUTRAL: it contributes timing + event-impact context,
not a bullish/bearish vote. Its `detail` is a JSON blob so the master agent can read the
nearest event's proximity for the "no new entry right before a high-impact event without a
confirming signal" blackout rule.

Without FMP_API_KEY the agent reports unavailable (returns None -> no fresh calendar
signal -> the master simply never forms a {..calendar} combination).

Written fresh; daemon loop reuses shared/daemon.py's backoff shape.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone, timedelta

import config
from shared import http
from shared.models import Signal, TrackedItem

log = logging.getLogger(__name__)

AGENT = "calendar"
# FMP "stable" API. The legacy /api/v3 calendar endpoints are retired (403 "Legacy Endpoint").
# earnings-calendar is available on the free tier; economic-calendar is a paid endpoint and
# degrades quietly (402) — earnings still power the equity items' event-risk context.
FMP = "https://financialmodelingprep.com/stable"
LOOKAHEAD_DAYS = int(getattr(config, "CALENDAR_LOOKAHEAD_DAYS", 7))
IMPACT_WEIGHT = {"High": 0.9, "Medium": 0.5, "Low": 0.2}


def _get(path: str, params: dict) -> list | None:
    if not config.FMP_API_KEY:
        return None
    params = {**params, "apikey": config.FMP_API_KEY}
    try:
        resp = http.get(f"{FMP}/{path}", params=params)
        if resp.status_code in (401, 402, 403):
            # Endpoint not included in this FMP plan (e.g. economic-calendar is paid) — degrade
            # quietly to "no events" rather than erroring every cycle.
            log.info("[calendar] FMP %s not on this plan (HTTP %s)", path, resp.status_code)
            return []
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, list) else []
    except Exception as e:  # noqa: BLE001
        log.warning("[calendar] FMP %s error: %s", path, e)
        return None


def _parse_dt(s: str) -> datetime | None:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except (ValueError, TypeError):
            continue
    return None


def _upcoming_macro(country: str, now: datetime) -> list[dict]:
    end = now + timedelta(days=LOOKAHEAD_DAYS)
    rows = _get("economic-calendar", {"from": now.strftime("%Y-%m-%d"),
                                      "to": end.strftime("%Y-%m-%d")})
    if rows is None:
        return []
    events = []
    for r in rows:
        if country and r.get("country") not in (country, "US", "USD"):
            continue
        dt = _parse_dt(r.get("date", ""))
        if not dt or dt < now:
            continue
        events.append({
            "event": r.get("event", "event"),
            "impact": r.get("impact", "Low"),
            "hours": round((dt - now).total_seconds() / 3600, 1),
        })
    return events


def _upcoming_earnings(symbol: str, now: datetime) -> list[dict]:
    end = now + timedelta(days=LOOKAHEAD_DAYS)
    rows = _get("earnings-calendar", {"from": now.strftime("%Y-%m-%d"),
                                     "to": end.strftime("%Y-%m-%d")})
    if rows is None:
        return []
    events = []
    for r in rows:
        if r.get("symbol") != symbol:
            continue
        dt = _parse_dt(r.get("date", ""))
        if not dt or dt < now:
            continue
        events.append({"event": f"{symbol} earnings", "impact": "High",
                       "hours": round((dt - now).total_seconds() / 3600, 1)})
    return events


def read_calendar(item: TrackedItem) -> Signal | None:
    """One calendar reading. None when FMP is unavailable (no key / error)."""
    if not config.FMP_API_KEY:
        return None
    now = datetime.now(timezone.utc)

    events: list[dict] = []
    if item.earnings_symbol:
        events += _upcoming_earnings(item.earnings_symbol, now)
    if item.calendar_country or item.asset_class in ("commodity", "crypto"):
        events += _upcoming_macro(item.calendar_country or "US", now)

    if not events:
        return Signal(item.key, AGENT, "neutral", 0.0,
                      json.dumps({"nearest": None, "events": 0}))

    events.sort(key=lambda e: e["hours"])
    nearest = events[0]
    confidence = IMPACT_WEIGHT.get(nearest["impact"], 0.2)
    detail = json.dumps({
        "nearest": nearest, "events": len(events),
        "high_impact_soon": any(
            e["impact"] == "High" and e["hours"] <= config.CALENDAR_BLACKOUT_HOURS
            for e in events),
    })
    return Signal(item.key, AGENT, "neutral", confidence, detail)


async def run(items: list[TrackedItem], interval: int | None = None):
    from shared.daemon import run_periodic
    await run_periodic(AGENT, items, read_calendar, interval or config.CALENDAR_INTERVAL)
