# Claude Design prompt — Macro Edge Agent dashboard (React)

> Paste everything below the line into Claude (Design) and **attach your two reference
> images**: Image 1 = the color-separation / layout reference, Image 2 = the portfolio /
> P&L chart reference. The project is already scaffolded (Vite + React + TS + Tailwind +
> Recharts) in `ui/frontend/` with a typed API client and reference components — Claude
> Design should **extend and restyle within that scaffold**, not start from scratch.

---

Redesign and polish the operator dashboard for my "Macro Edge Agent" — a read-only,
auto-refreshing cockpit for a multi-daemon system that bets on Kalshi prediction
markets. It is a monitoring dashboard, not a trading terminal: no order buttons, just rich
live visibility.

## Stack & where the code goes (already set up)

- **Vite + React 18 + TypeScript + TailwindCSS + Recharts**, in `ui/frontend/`.
- The **typed API client is `src/api.ts`** — import its types and fetchers; do NOT redefine
  types or hardcode fetch URLs. Helpers (`usePoll`, `useCountUp`, `money`, `pct`,
  `localTime`, `fmtAge`, `dirColor`) are in `src/lib.ts`.
- Reference components already exist and should be matched in quality/pattern:
  `src/components/Panel.tsx` (card surface), `src/components/Portfolio.tsx` (hero + equity
  chart), `src/components/Health.tsx` (daemon strip). `src/App.tsx` composes everything and
  has plain functional versions of the remaining panels (Items, Combinations, Trades,
  Calibration) — **restyle and enrich these**, keep them wired to `api.ts`.
- The Tailwind theme (`tailwind.config.js`) defines the palette: `base`, `panel`, `panel2`,
  `edge`, `ink`, `dim`, and semantic `bull`/`bear`/`warn`, plus cool `accent`/`accent2`.
  Use these tokens; add to the theme rather than hardcoding hex.
- Everything polls every 3s via `usePoll`. Keep that model.

## The data API (bind to `src/api.ts` — these are the real shapes)

`getConfig` → `{dry_run, max_bet_usd, daily_loss_limit_usd, edge_threshold,
confidence_floor, ttl, llm_provider, has_claude_key, has_gemini_key}` · `setLlmProvider(provider)` → POST `/api/config/llm_provider` with `{"provider": "claude" | "gemini"}` · `getPortfolio` → `{bankroll, equity, realized_pnl,
realized_pnl_pct, realized_today, open_exposure, available, committed_today,
trades:{total_trades, by_status}}` · `getSeries(window)` → `{window, equity:[{t,v}],
committed:[{t,v}], activity:[{t,fired,evaluated}]}` (window ∈ 1D|1W|1M|ALL) · `getHealth` →
`[{agent, status, last_beat, last_signal_at, stale}]` (agents: quant, sentiment, buzz,
calendar, **history**, **resolver**, master) · `getItems` → per-item **5** signal readings
(quant, sentiment, buzz, calendar, history) + `eligible` ·
`getCombinations` → the edge feed with `fired` + `reason` (reasons include `not_price_market`)
· `getTrades` · `getCalibration` → `{combo:{total,wins,accuracy}}` · `getPerformance` →
`{by_item, by_horizon, by_item_horizon: [{k, trades, resolved, wins, pnl, open_exposure}],
buckets:{"item|horizon":{total,wins,accuracy}}, bucket_min_samples, bucket_accuracy_floor}`
(where the agent makes money — realized PnL/win-rate by item and market horizon).

## Layout (keep every section; make it a polished dashboard)

1. **Top bar** — product name, **DRY RUN / LIVE** badge (amber/red), **LLM Source Toggle** (sliding pill or selector between Claude and Gemini, highlighting which are available based on `has_claude_key`/`has_gemini_key`), live clock, risk-config summary.
2. **Portfolio hero** (biggest upgrade — model on Image 2): large **equity** (count-up),
   realized **P/L** with green/red + arrow, secondary stats (available, open exposure,
   committed today, trades), a **gradient equity area chart** (blue→purple like Image 2), a
   **1D/1W/1M/ALL** toggle, and a small **activity sparkline** from `series.activity`
   (evaluated with fired highlighted) — the "system is alive" pulse, populated even before
   any trade resolves.
3. **Daemon health strip** — card per daemon, status dot (green ok / amber stale / red
   erroring), pulsing when healthy.
4. **Tracked items** — **5** signal readings per item (quant, sentiment, buzz, calendar,
   **history**) colored by direction, confidence, age, stale marker, and an eligibility
   indicator. The **history** reading is a pattern on the Kalshi market's own price
   candlesticks — its `detail` JSON carries a `pattern` field (`momentum` or `reversion`);
   surface that label (e.g. a small tag on the history chip) since it explains the read.
5. **Combination / edge feed** — live stream; FIRED = green chip, rejected = muted chip
   showing `reason`; **new rows flash/slide in** (use the `flash` animation in the theme).
6. **Trade log** — recent trades: side, bet, edge, status. Also show the fill quality:
   each trade has `market_price` (the mid at evaluation) and `entry_price` (the fill price —
   the simulated order-book VWAP in dry-run, the **actual average fill** on live). Surface
   **slippage = entry_price − market_price** (a small bps/¢ badge, red when worse) so it's
   clear what the book cost us. Status values include `dry_run`, `executed`, and
   **`unfilled`** (a live immediate-or-cancel order that found no liquidity — style it as a
   muted/neutral chip, not an error, and note it carries no position/PnL).
7. **Calibration** — accuracy per combination (bars or colored %: ≥60 green, 50–60 neutral,
   <50 red).

## Color — the #1 fix (reference Image 1)

The old UI was almost all green on near-black and hard to read. Use the scaffold's palette:
a **deep neutral slate base** with **clearly separated elevated panels** (`panel`/`panel2`
cards with `edge` borders), **green ONLY for bullish/profit/healthy**, **red for
bearish/loss/error**, **amber for stale/warning/dry-run**, and a **cool accent
(sky/indigo)** for chrome, headers, selected states, and chart strokes — NOT green. Strong
contrast, generous spacing, readability over density. Match the sectioned, calm look of
Image 1.

## Animation & liveness

Count-up money numbers (`useCountUp`), flash new feed/trade rows since last poll, pulse
healthy status dots, animate the activity sparkline and smooth chart transitions on window
change. Subtle and performant — the theme already honors `prefers-reduced-motion`.

## Kalshi domain notes (units & semantics — render these correctly)

This dashboard monitors **Kalshi** binary event contracts. The API and `api.ts` speak
**dollars in [0,1]**, not cents — a contract settles at **$1.00 if its outcome hits, $0.00
if not**, so a price is also the market's implied probability.

- **Prices are decimals 0–1** (`market_price`, `entry_price`, item signal prices, YES/NO).
  Display them as **cents (e.g. `0.62` → `62¢`)** or percent — pick one and be consistent;
  `pct`/`money` in `src/lib.ts` help. Never show a raw `0.62` unlabeled.
- **YES vs NO**: every trade has a `side` of `YES` or `NO`. This is the contract we bought,
  distinct from the signal `direction` (bullish/bearish/neutral). A bullish edge can buy
  **NO** when the matched market's YES means the item goes *down* (the `not_price_market` /
  interpreter logic) — trust `side`, don't derive it from `direction`.
- **Slippage** = `entry_price − market_price`, both in dollars. `entry_price` is the
  volume-weighted order-book fill (walking the reciprocal side of Kalshi's `orderbook_fp`);
  `market_price` is the mid at evaluation. Show the badge in **¢** (e.g. `+1.3¢`), red when
  the book cost us (positive), muted/green when neutral-or-better.
- **Kalshi charges trading fees** the paper-PnL model does not subtract, so realized numbers
  are pre-fee. If a "paper / pre-fee" caption fits a panel, add it; don't fabricate a fee line.

## Honesty about the data (don't fake it)

- Realized PnL comes from resolved markets via the resolver daemon. In a fresh dry run the
  **equity line can be flat at bankroll** until markets resolve — render that truthfully and
  lean on the **committed-capital** and **activity** series for early liveness. Do not invent
  a climbing equity curve.
- `direction` (bullish/bearish/neutral) ≠ `side` (YES/NO) — color by the semantic meaning.
- Timestamps are UTC strings; display in local time (`localTime`).

## Output

Produce/modify files under `ui/frontend/src/` (components + App), using `src/api.ts` types
and the Tailwind theme tokens. Keep it building with `npm run build`. Prefer small focused
components under `src/components/`, composed in `App.tsx`.
