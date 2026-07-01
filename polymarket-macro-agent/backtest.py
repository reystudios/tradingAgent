"""
Backtest — replay resolved markets, broken out PER SIGNAL COMBINATION.

PORTED from polymarket-pipeline/backtest.py: fetch_resolved_markets (Gamma closed=True +
volume filter), the per-market replay loop, the win/PnL bookkeeping, and the rich report.
EXTENDED: instead of one classifier score, it reconstructs the signals we CAN reconstruct
at (approximately) trade time and runs them through the real edge.evaluate_combination,
tallying accuracy and PnL per combination.

HONEST LIMITATION (also surfaced in the run summary): only QUANT is truly reconstructable
point-in-time here (historical price momentum ending at the market's close date, via
yfinance). SENTIMENT is approximated with the classifier on a question-derived headline
(as the reference did). BUZZ and CALENDAR are NOT historically reconstructable offline —
they are excluded from backtest and MUST be validated in a live dry-run period instead.
"""
from __future__ import annotations

import time
import logging
from dataclasses import dataclass, field

from rich.console import Console
from rich.table import Table

import config
import edge
from shared import http
from shared.markets import Market, match_markets_to_item, _build_market
from shared.models import Signal, TrackedItem

log = logging.getLogger(__name__)
console = Console()
GAMMA_API = "https://gamma-api.polymarket.com"


@dataclass
class ComboStat:
    total: int = 0
    wins: int = 0
    pnl: float = 0.0

    @property
    def accuracy(self) -> float:
        return round(self.wins / self.total * 100, 1) if self.total else 0.0


def fetch_resolved_markets(limit: int = 100) -> list[dict]:
    """Ported: recently resolved markets from Gamma, volume-filtered to niche range."""
    try:
        resp = http.get(f"{GAMMA_API}/markets",
                        params={"limit": limit, "closed": True,
                                "order": "volume", "ascending": False})
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:  # noqa: BLE001
        console.print(f"[red]Error fetching resolved markets: {e}[/red]")
        return []

    items = data if isinstance(data, list) else data.get("data", [])
    out = []
    for m in items:
        import json
        prices = m.get("outcomePrices", "")
        try:
            prices = json.loads(prices) if isinstance(prices, str) else prices
        except (json.JSONDecodeError, TypeError):
            continue
        if not prices or len(prices) < 2:
            continue
        vol = float(m.get("volume", m.get("volumeNum", 0)) or 0)
        if not (config.MIN_VOLUME_USD <= vol <= config.MAX_VOLUME_USD):
            continue
        out.append({
            "question": m.get("question", ""),
            "condition_id": m.get("conditionId", m.get("condition_id", "")),
            "resolved_yes_price": float(prices[0]),
            "end_date": m.get("endDate", ""),
            "volume": vol,
            "tokens": [],
        })
    return out


def _historical_quant(item: TrackedItem, end_date: str) -> Signal | None:
    """Reconstruct a point-in-time quant momentum signal ending at end_date (real)."""
    try:
        import yfinance as yf
        from datetime import datetime, timedelta
        end = datetime.fromisoformat(end_date.replace("Z", "+00:00")) if end_date else None
        session = http.yfinance_session()
        ticker = yf.Ticker(item.quant_symbol, session=session) if session else yf.Ticker(item.quant_symbol)
        if end:
            start = end - timedelta(days=40)
            hist = ticker.history(start=start.date().isoformat(), end=end.date().isoformat(),
                                  interval="1d")
        else:
            hist = ticker.history(period="2mo", interval="1d")
        closes = [float(c) for c in hist["Close"].dropna().tolist()]
    except Exception as e:  # noqa: BLE001
        log.debug("[backtest] quant reconstruct failed for %s: %s", item.key, e)
        return None
    if len(closes) < 3:
        return None
    from agents.quant_agent import compute_momentum
    direction, conf, pct = compute_momentum(closes, config.QUANT_MOMENTUM_LOOKBACK)
    return Signal(item.key, "quant", direction, conf, f"hist {pct:+.2f}%")


def _proxy_sentiment(item: TrackedItem, question: str) -> Signal | None:
    """Approximate sentiment via the classifier on a question-derived headline (as the
    reference backtest did with synthetic headlines). Neutral without an API key."""
    from agents.sentiment_agent import classify_headline
    headline = f"Developments suggest '{question}' outcome shifting"
    out = classify_headline(headline, item, "backtest")
    if out["direction"] == "neutral":
        return None
    return Signal(item.key, "sentiment", out["direction"], out["materiality"], "proxy")


def run_backtest(limit: int = 40) -> dict[str, ComboStat]:
    console.print("[bold]Fetching resolved niche markets...[/bold]")
    resolved = fetch_resolved_markets(limit=limit)
    watchlist = config.get_watchlist()
    console.print(f"Found {len(resolved)} resolved niche markets; "
                  f"matching to {len(watchlist)} tracked items...")

    stats: dict[str, ComboStat] = {}
    tested = 0

    for m_data in resolved:
        # Which tracked item (if any) does this market belong to?
        fake = _build_market({"question": m_data["question"], "conditionId": m_data["condition_id"],
                              "outcomePrices": "[\"0.5\",\"0.5\"]", "volume": m_data["volume"]})
        if fake is None:
            continue
        matched_item = None
        for item in watchlist:
            if match_markets_to_item(item, [fake]):
                matched_item = item
                break
        if matched_item is None:
            continue

        entry_price = 0.5
        market = Market(condition_id=m_data["condition_id"], question=m_data["question"],
                        yes_price=entry_price, no_price=0.5, volume=m_data["volume"],
                        end_date=m_data["end_date"], active=False, tokens=[])

        signals: dict[str, Signal] = {}
        q = _historical_quant(matched_item, m_data["end_date"])
        if q:
            signals["quant"] = q
        s = _proxy_sentiment(matched_item, m_data["question"])
        if s:
            signals["sentiment"] = s
        # buzz/calendar intentionally omitted — not historically reconstructable here.

        if "quant" not in signals:
            continue
        tested += 1
        actual = "bullish" if m_data["resolved_yes_price"] > entry_price else "bearish"

        for combo in edge.enumerate_combinations(set(signals.keys())):
            ev = edge.evaluate_combination(matched_item.key, combo, signals, market)
            if not ev.fired:
                continue
            label = edge.combo_label(combo)
            st = stats.setdefault(label, ComboStat())
            st.total += 1
            won = ev.candidate.direction == actual
            if won:
                st.wins += 1
                st.pnl += ev.candidate.bet_amount * ((1.0 / entry_price) - 1)
            else:
                st.pnl -= ev.candidate.bet_amount
        time.sleep(0.2)  # be polite to yfinance/Gamma

    _print_report(stats, tested)
    return stats


def _print_report(stats: dict[str, ComboStat], tested: int):
    table = Table(title="Backtest — per signal combination", header_style="bold cyan")
    table.add_column("Combination")
    table.add_column("Trades", justify="right")
    table.add_column("Accuracy", justify="right")
    table.add_column("PnL", justify="right")
    if not stats:
        console.print(f"[yellow]No reconstructable combinations fired "
                      f"(tested {tested} matched markets). Note: buzz & calendar are not "
                      f"backtestable here — validate them in live dry-run.[/yellow]")
        return
    for label, s in sorted(stats.items(), key=lambda kv: kv[1].accuracy, reverse=True):
        pnl = f"+${s.pnl:.2f}" if s.pnl >= 0 else f"-${abs(s.pnl):.2f}"
        table.add_row(label, str(s.total), f"{s.accuracy:.1f}%", pnl)
    console.print(table)
    console.print("[dim]Only quant (+ proxy sentiment) is reconstructable offline. "
                  "buzz & calendar combinations MUST be validated in a live dry-run "
                  "period before considering live capital.[/dim]")


if __name__ == "__main__":
    run_backtest(limit=30)
