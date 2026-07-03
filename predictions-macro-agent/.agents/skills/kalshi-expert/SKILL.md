---
name: kalshi-expert
description: Kalshi market fetching/matching (V2 API), the Market model, the AI market-semantics interpreter, and live Kalshi order execution for the Macro Edge Agent. Use when touching shared/markets.py, agents/market_interpreter.py, executor.py live path, or anything about mapping signals to markets and choosing YES/NO.
---

# Kalshi integration

## Market fetch & matching (shared/markets.py)
- `fetch_active_markets` hits the Kalshi API (`GET /trade-api/v2/markets?status=open`) using `shared/kalshi.py`; parses `yes_ask_dollars`/`no_ask_dollars` into the `Market` dataclass.
- `match_markets_to_item` is **word-boundary keyword** matching (so "gold" ≠ "Golden State", "oil" ≠ "turmoil"). Markets are filtered to niche volume (`MIN_VOLUME_USD..MAX_VOLUME_USD`) by default.
- `get_markets_for_watchlist(items, interpret=True)` fetches once, matches per item, then (when `interpret`) annotates via the market interpreter.

## The correctness trap this system already fixes
A keyword match is not a direction. "Will gold close **below** $2000?" matches gold, but its YES means gold went DOWN. The old code assumed YES == item-up everywhere and would place a wrong-direction trade. Two fields on `Market` fix this:
- `yes_is_bullish` — True if YES == item price up, False if YES == down, None if uninterpreted (no API key -> falls back to the historical YES==bullish assumption).
- `applies` — False if the market's resolution doesn't track the item's price at all (keyword coincidence, e.g. sports/sponsorship).
`edge.evaluate_combination` uses `yes_is_bullish` to buy the correct side and rejects `applies=False` with reason `not_price_market` (visible in the feed — NOT dropped).

## The AI interpreter (agents/market_interpreter.py)
- `interpret_market(item, market)` asks the LLM (Claude or Gemini, depending on the active provider setting) for `{applies, yes_is_bullish, reasoning}`, cached per `(item.key, condition_id)` — a market's question is fixed for its lifetime.
- `annotate(item, markets)` sets `.applies` / `.yes_is_bullish` on each market and returns all of them (never drops).
- **Degrades to a no-op without API keys**: `applies=True, yes_is_bullish=None`.
- This runs at market-fetch time (slow-changing, cached) — OFF the per-cycle decision hot path.

## Book-aware fills (shared/orderbook.py)
`executor._apply_book_fill` (gated by `config.BOOK_AWARE_FILLS`, default on) records the volume-weighted fill price for the stake as the trade's `entry_price`, instead of the mid.
`shared/orderbook.py` reads the public `/orderbook` endpoint via `shared/kalshi.py`.
Since binary markets are reciprocal:
- Buying YES is filled by selling NO to the highest NO bids (YES ask price = 1.0 - NO bid price).
- Buying NO is filled by selling YES to the highest YES bids (NO ask price = 1.0 - YES bid price).
Any failure/thin book falls back to the mid.

## Live execution (executor.py `_execute_live`)
- Double-gated: only when `config.DRY_RUN is False` AND `--live`. Needs cryptography request signing + Key ID.
- `kalshi.place_order` → `POST /trade-api/v2/portfolio/events/orders` (create-order v2), RSA-PSS signed.
  Body: `side` "bid"=buy YES / "ask"=sell YES(=buy NO); `price` is ALWAYS YES-denominated
  (so a NO buy sends `1 - no_price`); `count` is a 2-dp fixed-point string; `time_in_force`
  defaults to `config.KALSHI_TIME_IN_FORCE` (immediate_or_cancel) + `self_trade_prevention_type`.
  The 201 response is flat (`order_id`, `fill_count`, `remaining_count`, `average_fill_price`, ...) — no nested `order` key.
- `_execute_live` records the ACTUAL fill: reads `fill_count`/`average_fill_price` (YES-denominated),
  converts to the held side's price, and recomputes committed $ from the real fill. `fill_count==0`
  (IOC no-liquidity) → status `unfilled`, no position, excluded from PnL.
- Resolution (calibrator/backtest): a settled market has `status` ∈ {determined, finalized}
  ("settled" is only a fetch-filter alias) and a `result` ∈ {yes, no, scalar} — read `result`,
  don't infer from a mark price.

## History signal (agents/history_agent.py + kalshi.fetch_candlesticks)
- `kalshi.fetch_candlesticks(ticker, ...)` tries the LIVE tier `GET /series/{series}/markets/{ticker}/candlesticks`
  (series = ticker prefix before first `-`), then falls back to the historical tier
  `GET /historical/markets/{ticker}/candlesticks`. Prices are fixed-point dollars (0-1).
- The history agent reads the representative (highest-volume) matched market's YES-mid close
  series for momentum/reversion patterns, maps to item direction via `yes_is_bullish`. It's a
  supplementary optional signal (weight 0.5, cap `HISTORY_MAX_CONFIDENCE`); quant stays mandatory.

## Gotchas
- All HTTP through `shared/http.py`.
- `markets.py __main__` passes `interpret=False` to avoid LLM calls during quick debug prints.
