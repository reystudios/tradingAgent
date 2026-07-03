"""
Calibration — accuracy PER SIGNAL COMBINATION, not one overall score.

Check open trades, query Kalshi for resolution, read the settled market's `result` (yes/no),
and write calibration and outcome rows. Calibration is keyed to the winning combination
(quant+sentiment vs quant+buzz etc.), so we can see which combinations actually predict.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import config
import logger

log = logging.getLogger(__name__)


@dataclass
class CalibrationReport:
    total: int
    by_combination: dict[str, dict] = field(default_factory=dict)
    recommendation: str = ""
    by_bucket: dict[str, dict] = field(default_factory=dict)   # 'item|horizon' -> stats


def _paper_pnl(side: str, side_entry_price: float, amount_usd: float,
              yes_won: bool) -> tuple[str, float]:
    """Precise paper PnL for one resolved binary trade, NET of the Kalshi entry fee.
    `side_entry_price` is the ACTUAL price paid for the side bought. We hold
    `amount_usd / side_entry_price` shares, each settling at $1 if that side wins else $0.
    Holding to resolution has no exit fee (only the entry fill was charged). Returns
    (result, pnl)."""
    from shared import fees
    entry = min(max(side_entry_price, 0.01), 0.99)          # clamp; avoids div-by-zero
    fee = fees.entry_fee(entry, amount_usd)
    won = (side == "YES" and yes_won) or (side == "NO" and not yes_won)
    if won:
        shares = amount_usd / entry
        return "win", round(shares - amount_usd - fee, 2)   # payout (shares*$1) - stake - fee
    return "loss", round(-amount_usd - fee, 2)


def check_resolutions() -> int:
    """Check unresolved (dry-run/executed) trades for market resolution; on resolution write
    BOTH a calibration row (per-combination accuracy) AND an outcome row (result + paper
    PnL, which feeds the equity curve). Idempotent — resolved trades leave the queue."""
    open_trades = logger.get_unresolved_trades(limit=500)
    resolved = 0

    for trade in open_trades:
        market_id = trade["market_id"]
        try:
            from shared import kalshi
            m = kalshi.fetch_market_details(market_id)
            if not m:
                continue

            # Per the market-lifecycle docs the resolved statuses are `determined` (result
            # known, settlement timer running) and `finalized` (terminal, paid out). Note
            # `settled` is only a query-filter alias, never the value of the `status` field,
            # so a market whose `determined` window we missed shows up as `finalized`.
            status = m.get("status", "active")
            if status not in ("determined", "finalized"):
                continue

            # A resolved market carries `result` ∈ {yes, no, scalar}; use it directly. Fall
            # back to the settlement mark price only for legacy responses without `result`.
            result_field = str(m.get("result", "")).lower()
            if result_field in ("yes", "no"):
                yes_won = result_field == "yes"
            else:
                mark_price_data = m.get("settlement_mark_price")
                mark_price_val = mark_price_data.get("price") if isinstance(mark_price_data, dict) else None
                if mark_price_val is None:
                    continue                                 # scalar / unknown -> can't score a binary
                yes_won = float(mark_price_val) >= 1.0

            exit_price = 1.0 if yes_won else 0.0
            entry_yes = trade["market_price"]               # YES price at entry (direction calc)
            if exit_price > entry_yes:
                actual = "bullish"
            elif exit_price < entry_yes:
                actual = "bearish"
            else:
                actual = "neutral"

            correct = trade.get("direction") == actual
            logger.log_calibration(
                trade_id=trade["id"],
                combination=trade.get("combination", "?"),
                direction=trade.get("direction", "neutral"),
                blended_confidence=trade.get("blended_confidence", 0.0),
                entry_price=entry_yes,
                exit_price=exit_price,
                actual_direction=actual,
                correct=correct,
                tracked_item=trade.get("tracked_item"),
                horizon=trade.get("horizon"),
            )

            # Precise PnL from the recorded fill price of the side actually bought; fall back
            # to reconstructing from the YES price only for legacy rows without entry_price.
            side = trade.get("side", "YES")
            side_entry = trade.get("entry_price")
            if side_entry is None:
                side_entry = entry_yes if side == "YES" else (1.0 - entry_yes)
            result, pnl = _paper_pnl(side, side_entry, trade.get("amount_usd", 0.0), yes_won)
            logger.log_outcome(trade_id=trade["id"], result=result, pnl=pnl)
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

    # Where we win: the (item, horizon) buckets that veto/boost edges once they have
    # HORIZON_MIN_SAMPLES resolved outcomes (e.g. 'btc|daily' vs 'silver|monthly').
    by_bucket = logger.get_calibration_by_bucket()
    if by_bucket:
        blines = [f"{b}: {s['accuracy']:.1f}% ({s['wins']}/{s['total']})"
                  f"{'' if s['total'] >= config.HORIZON_MIN_SAMPLES else ' — building record'}"
                  for b, s in sorted(by_bucket.items(),
                                     key=lambda kv: kv[1]["accuracy"], reverse=True)]
        rec += "\n\nPer item+horizon (vetoes below "
        rec += f"{config.HORIZON_ACCURACY_FLOOR:.0f}% once >= {config.HORIZON_MIN_SAMPLES} samples):\n  "
        rec += "\n  ".join(blines)
    return CalibrationReport(total, by_combo, rec, by_bucket)


if __name__ == "__main__":
    print("Checking resolutions...")
    print("Resolved:", check_resolutions())
    r = get_report()
    print(f"\nTotal resolved: {r.total}\n{r.recommendation}")
