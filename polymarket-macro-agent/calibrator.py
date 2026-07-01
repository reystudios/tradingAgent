"""
Calibration — accuracy PER SIGNAL COMBINATION, not one overall score.

PORTED from polymarket-pipeline/calibrator.py: the check_resolutions() flow (pull open
trades, query Gamma for resolution, infer actual direction from the resolved price, write
a calibration row) and the report/recommendation shape. EXTENDED: calibration is keyed to
the winning combination (quant+sentiment vs quant+buzz etc.), so we can see which
combinations actually predict — exactly what the design doc says should gate live trading.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

import config
import logger
from shared import http

log = logging.getLogger(__name__)
GAMMA_API = "https://gamma-api.polymarket.com"


@dataclass
class CalibrationReport:
    total: int
    by_combination: dict[str, dict] = field(default_factory=dict)
    recommendation: str = ""


def check_resolutions() -> int:
    """Check open (dry-run/executed) trades for market resolution; write calibration rows
    keyed to each trade's combination. Ported flow, per-combination output."""
    trades = logger.get_recent_trades(limit=200)
    open_trades = [t for t in trades if t.get("status") in ("dry_run", "executed")]
    resolved = 0

    for trade in open_trades:
        market_id = trade["market_id"]
        try:
            resp = http.get(f"{GAMMA_API}/markets", params={"condition_id": market_id})
            data = resp.json()
            items = data if isinstance(data, list) else data.get("data", [])
            if not items:
                continue
            m = items[0]
            if not m.get("closed", False):
                continue

            prices = m.get("outcomePrices", "")
            if isinstance(prices, str):
                prices = json.loads(prices)
            if not prices or len(prices) < 2:
                continue

            exit_price = float(prices[0])
            entry_price = trade["market_price"]
            if exit_price > entry_price:
                actual = "bullish"
            elif exit_price < entry_price:
                actual = "bearish"
            else:
                actual = "neutral"

            correct = trade.get("direction") == actual
            logger.log_calibration(
                trade_id=trade["id"],
                combination=trade.get("combination", "?"),
                direction=trade.get("direction", "neutral"),
                blended_confidence=trade.get("blended_confidence", 0.0),
                entry_price=entry_price,
                exit_price=exit_price,
                actual_direction=actual,
                correct=correct,
            )
            resolved += 1
        except Exception as e:  # noqa: BLE001
            log.debug("[calibrator] error checking %s: %s", market_id, e)
            continue

    if resolved:
        log.info("[calibrator] resolved %d trades", resolved)
    return resolved


def get_report() -> CalibrationReport:
    by_combo = logger.get_calibration_by_combination()
    total = sum(v["total"] for v in by_combo.values())
    if total == 0:
        return CalibrationReport(0, {}, "Not enough data — need resolved trades per "
                                         "combination before any combination goes live.")

    lines = []
    for combo, s in sorted(by_combo.items(), key=lambda kv: kv[1]["accuracy"], reverse=True):
        verdict = ("live-candidate" if s["accuracy"] >= 60 and s["total"] >= 20
                   else "keep validating" if s["accuracy"] >= 50
                   else "underperforming")
        lines.append(f"{combo}: {s['accuracy']:.1f}% ({s['wins']}/{s['total']}) — {verdict}")
    rec = ("Per-combination accuracy (only combinations with >=20 resolved trades AND "
           ">=60% accuracy should be considered for live):\n  " + "\n  ".join(lines))
    return CalibrationReport(total, by_combo, rec)


if __name__ == "__main__":
    print("Checking resolutions...")
    print("Resolved:", check_resolutions())
    r = get_report()
    print(f"\nTotal resolved: {r.total}\n{r.recommendation}")
