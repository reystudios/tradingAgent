"""
Kalshi API market fetch.

Fetches active open markets from Kalshi's V2 REST API, maps them to the internal Market
dataclass representation, and supports watchlist matching and category/keyword boundary matches.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

import config
from shared import http


@dataclass
class Market:
    condition_id: str
    question: str
    yes_price: float
    no_price: float
    volume: float
    end_date: str
    active: bool
    tokens: list[dict]
    open_date: str = ""             # market open_time (ISO); used to pick the longest-lived market
    tracked_item: str = ""          # which watchlist key this market maps to
    matched_keywords: list[str] = field(default_factory=list)
    # Set by agents.market_interpreter: True if YES == item price up, False if YES == down,
    # None if uninterpreted (no API key) -> edge.py falls back to assuming YES is bullish.
    yes_is_bullish: bool | None = None
    # False if the interpreter judged this market's resolution NOT tied to the item's price
    # (keyword coincidence). edge.py rejects it with reason 'not_price_market' rather than
    # dropping it, so it stays visible in the combination feed.
    applies: bool = True

    @property
    def implied_probability(self) -> float:
        return self.yes_price


def _build_market(m: dict) -> Market | None:
    try:
        ticker = m.get("ticker", "")
        title = m.get("title", m.get("question", ""))
        if not ticker or not title:
            return None

        # Read YES/NO prices in dollars
        yes_price = 0.5
        no_price = 0.5
        
        # Check modern _dollars fields first
        if "yes_ask_dollars" in m:
            yes_price = float(m["yes_ask_dollars"])
        elif "yes_ask" in m:
            yes_price = float(m["yes_ask"]) / 100.0
        elif "price_dollars" in m:
            yes_price = float(m["price_dollars"])
        elif "last_price" in m:
            yes_price = float(m["last_price"]) / 100.0

        if "no_ask_dollars" in m:
            no_price = float(m["no_ask_dollars"])
        elif "no_ask" in m:
            no_price = float(m["no_ask"]) / 100.0
        else:
            no_price = round(1.0 - yes_price, 4)

        vol = float(m.get("volume", m.get("volume_24h", m.get("volume_notional_value_dollars", 0))) or 0)
        # A tradable market's `status` field is "active" ("open" is only a query-filter alias).
        status = m.get("status", "active")
        active = status in ("active", "open")

        # Skip resolved / inactive
        if yes_price in (0.0, 1.0) and vol == 0:
            return None

        # Standard tokens format mapping ticker to yes/no sides
        token_list = [
            {"token_id": ticker + "_YES", "outcome": "Yes", "price": yes_price},
            {"token_id": ticker + "_NO", "outcome": "No", "price": no_price}
        ]

        return Market(
            condition_id=ticker,
            question=title,
            yes_price=yes_price,
            no_price=no_price,
            volume=vol,
            end_date=m.get("close_time") or m.get("close_ts") or m.get("settlement_ts") or "",
            open_date=m.get("open_time") or "",
            active=active,
            tokens=token_list,
        )
    except Exception:
        return None


def fetch_active_markets(limit: int = 200) -> list[Market]:
    """Fetch active, open markets from Kalshi (untargeted global scan). Used only by the
    connectivity check — the global list is dominated by sports markets, so real discovery
    goes through fetch_markets_for_series."""
    markets: list[Market] = []
    try:
        from shared import kalshi
        items = kalshi.fetch_markets(limit=limit)
    except Exception as e:
        print(f"[markets] Kalshi API error: {e}")
        return markets

    markets = [mk for mk in (_build_market(m) for m in items) if mk]
    markets.sort(key=lambda x: x.volume, reverse=True)
    return markets


def fetch_markets_for_series(series_list: list[str], limit_per_series: int = 300) -> list[Market]:
    """Targeted discovery: fetch and build Markets for each Kalshi series ticker, deduped by
    ticker. This is how we actually find an item's markets (e.g. KXGOLDW -> gold price
    markets) without scanning Kalshi's sports-dominated global list."""
    from shared import kalshi
    out: list[Market] = []
    seen: set[str] = set()
    for st in series_list or []:
        try:
            raw = kalshi.fetch_markets(limit=limit_per_series, series_ticker=st)
        except Exception as e:  # noqa: BLE001
            print(f"[markets] Kalshi series {st} error: {e}")
            continue
        for m in (_build_market(x) for x in raw):
            if m and m.condition_id not in seen:
                seen.add(m.condition_id)
                out.append(m)
    out.sort(key=lambda x: x.volume, reverse=True)
    return out


def _tag_item(m: Market, item) -> Market:
    """Tag a series-sourced market to its tracked item. Series membership IS the match, so we
    don't keyword-filter here (many price-market titles omit the item name); keywords found in
    the title are recorded for display only."""
    m.tracked_item = item.key
    q = m.question.lower()
    m.matched_keywords = [kw for kw in item.market_keywords
                          if re.search(rf"\b{re.escape(kw.lower())}\b", q)]
    return m


def match_markets_to_item(item, markets: list[Market]) -> list[Market]:
    """Return markets whose question mentions any of the item's keywords, tagged with
    the tracked_item key. Replaces the reference repo's broad category filter."""
    out: list[Market] = []
    for m in markets:
        q = m.question.lower()
        # Word-boundary match so "gold" doesn't hit "Golden State" and "oil" doesn't
        # hit "turmoil"/"soil".
        hits = [kw for kw in item.market_keywords
                if re.search(rf"\b{re.escape(kw.lower())}\b", q)]
        if hits:
            out.append(Market(
                condition_id=m.condition_id, question=m.question,
                yes_price=m.yes_price, no_price=m.no_price, volume=m.volume,
                end_date=m.end_date, active=m.active, tokens=m.tokens,
                tracked_item=item.key, matched_keywords=hits,
            ))
    return out


def get_markets_for_watchlist(items, limit: int = 300, niche_only: bool = False,
                              interpret: bool = True) -> dict[str, list[Market]]:
    """Discover each tracked item's Kalshi markets via its `kalshi_series` -> {item_key: [Market]}.

    Targeted per-series fetch (not a global scan), tagged to the item. When `interpret` is on
    (and an API key is set), each item's markets are passed through
    agents.market_interpreter.annotate — rejecting markets whose resolution doesn't track the
    item's price and tagging the rest with `yes_is_bullish` so edge.py buys the correct side.
    Without a key this is a no-op passthrough.

    `niche_only` applies the MIN/MAX_VOLUME_USD band; it defaults OFF because Kalshi price
    markets frequently report 0 recorded volume yet are perfectly tradable (they have live
    order books), so the old volume floor would drop everything."""
    import time
    result: dict[str, list[Market]] = {}
    for i, item in enumerate(items):
        markets = fetch_markets_for_series(item.kalshi_series, limit_per_series=limit)
        if niche_only:
            markets = [
                m for m in markets
                if config.MIN_VOLUME_USD <= m.volume <= config.MAX_VOLUME_USD
            ]
        # Keep the most tradeable markets (nearest 50/50); a price series can list hundreds of
        # strike/date markets and interpreting them all is slow/costly. Priced-in extremes get
        # rejected downstream anyway.
        markets.sort(key=lambda m: abs(m.yes_price - 0.5))
        markets = markets[:config.MAX_MARKETS_PER_ITEM]
        tagged = [_tag_item(m, item) for m in markets]
        if interpret:
            from agents import market_interpreter   # lazy: avoids shared<-agents import cycle
            tagged = market_interpreter.annotate(item, tagged)
        result[item.key] = tagged
        if i < len(items) - 1:
            time.sleep(1.0)
    return result


def get_token_id(market: Market, side: str) -> str | None:
    for t in market.tokens:
        if t.get("outcome", "").upper() == side.upper():
            return t.get("token_id")
    return None


if __name__ == "__main__":
    from config import get_watchlist
    wl = get_watchlist()
    mapping = get_markets_for_watchlist(wl, niche_only=False, interpret=False)
    for key, mkts in mapping.items():
        print(f"\n[{key}] {len(mkts)} matching markets")
        for m in mkts[:5]:
            print(f"  YES {m.yes_price:.2f} | ${m.volume:,.0f} | {m.question[:70]}")
