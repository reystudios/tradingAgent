"""
Polymarket Gamma API market fetch.

PORTED from polymarket-pipeline/markets.py — the Gamma /markets fetch, the outcomePrices
/ clobTokenIds parsing, the Market dataclass, get_token_id, and the CLOB fallback are
reused close to as-is. The category-inference filter is RE-POINTED: instead of broad
categories (ai/crypto/politics), markets are matched to our tracked-item watchlist by
keyword so each Market carries the tracked_item it belongs to.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

import config
from shared import http

GAMMA_API = "https://gamma-api.polymarket.com"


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
    tracked_item: str = ""          # which watchlist key this market maps to
    matched_keywords: list[str] = field(default_factory=list)

    @property
    def implied_probability(self) -> float:
        return self.yes_price


def _parse_json_field(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (json.JSONDecodeError, ValueError):
            return []
    return value or []


def _build_market(m: dict) -> Market | None:
    try:
        prices = _parse_json_field(m.get("outcomePrices", ""))
        yes_price, no_price = 0.5, 0.5
        if isinstance(prices, list) and len(prices) >= 2:
            try:
                yes_price = float(prices[0])
                no_price = float(prices[1])
            except (ValueError, TypeError):
                pass

        clob_token_ids = _parse_json_field(m.get("clobTokenIds", ""))
        token_list = []
        outcomes = ["Yes", "No"]
        for i, tid in enumerate(clob_token_ids if isinstance(clob_token_ids, list) else []):
            token_list.append({
                "token_id": tid,
                "outcome": outcomes[i] if i < len(outcomes) else f"Outcome_{i}",
                "price": yes_price if i == 0 else no_price,
            })

        vol = float(m.get("volume", m.get("volumeNum", 0)) or 0)
        question = m.get("question", "")

        # Skip resolved / no-info markets
        if yes_price in (0.0, 1.0) and vol == 0:
            return None

        return Market(
            condition_id=m.get("conditionId", m.get("condition_id", m.get("id", ""))),
            question=question,
            yes_price=yes_price,
            no_price=no_price,
            volume=vol,
            end_date=m.get("endDate", m.get("end_date_iso", "")),
            active=m.get("active", True),
            tokens=token_list,
        )
    except (KeyError, ValueError, TypeError):
        return None


def fetch_active_markets(limit: int = 200) -> list[Market]:
    """Fetch active, liquid markets from Gamma (CLOB fallback on failure)."""
    try:
        resp = http.get(
            f"{GAMMA_API}/markets",
            params={"limit": limit, "active": True, "closed": False,
                    "order": "volume", "ascending": False},
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:  # noqa: BLE001
        print(f"[markets] Gamma API error: {e}, falling back to CLOB...")
        return _fetch_from_clob(limit)

    items = data if isinstance(data, list) else data.get("data", [])
    markets = [mk for mk in (_build_market(m) for m in items) if mk]
    markets.sort(key=lambda x: x.volume, reverse=True)
    return markets


def _fetch_from_clob(limit: int) -> list[Market]:
    markets: list[Market] = []
    try:
        resp = http.get(
            f"{config.POLYMARKET_HOST}/markets",
            params={"limit": limit, "active": True},
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:  # noqa: BLE001
        print(f"[markets] CLOB API error: {e}")
        return markets

    items = data if isinstance(data, list) else data.get("data", data.get("markets", []))
    for m in items:
        try:
            tokens = m.get("tokens", [])
            yes_price, no_price = 0.5, 0.5
            for t in tokens:
                outcome = t.get("outcome", "").lower()
                price = float(t.get("price", 0.5))
                if outcome == "yes":
                    yes_price = price
                elif outcome == "no":
                    no_price = price
            markets.append(Market(
                condition_id=m.get("condition_id", m.get("id", "")),
                question=m.get("question", ""),
                yes_price=yes_price, no_price=no_price,
                volume=float(m.get("volume", 0)),
                end_date=m.get("end_date_iso", m.get("end_date", "")),
                active=m.get("active", True), tokens=tokens,
            ))
        except (KeyError, ValueError):
            continue
    return markets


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


def get_markets_for_watchlist(items, limit: int = 300,
                              niche_only: bool = True) -> dict[str, list[Market]]:
    """Fetch once, then map markets to each tracked item -> {item_key: [Market]}."""
    all_markets = fetch_active_markets(limit=limit)
    if niche_only:
        all_markets = [
            m for m in all_markets
            if config.MIN_VOLUME_USD <= m.volume <= config.MAX_VOLUME_USD
        ]
    result: dict[str, list[Market]] = {}
    for item in items:
        result[item.key] = match_markets_to_item(item, all_markets)
    return result


def get_token_id(market: Market, side: str) -> str | None:
    for t in market.tokens:
        if t.get("outcome", "").upper() == side.upper():
            return t.get("token_id")
    return None


if __name__ == "__main__":
    from config import get_watchlist
    wl = get_watchlist()
    mapping = get_markets_for_watchlist(wl, niche_only=False)
    for key, mkts in mapping.items():
        print(f"\n[{key}] {len(mkts)} matching markets")
        for m in mkts[:5]:
            print(f"  YES {m.yes_price:.2f} | ${m.volume:,.0f} | {m.question[:70]}")
