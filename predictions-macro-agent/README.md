# Kalshi Macro Edge Agent

## Overview

This is a second, standalone agent in the `tradingAgent` repo. It has nothing to do with the swing-trade equities engine — it trades **Kalshi prediction markets** on a watchlist of "tracked items": commodities (gold, silver, copper, oil), Bitcoin, and individual companies/brands that have a Kalshi market tied to a measurable outcome (price threshold, earnings beat/miss, stock threshold). It runs from the terminal, is built on top of an internal reference pipeline project, and is designed to find genuine edge rather than just following the crowd price.

It is built as a **multi-agent / multi-daemon system**, not a single script:

```text
Sub-agent daemons (each its own process, each independently fetches + processes its own signal):

  Quant Agent        — real price/momentum on the underlying asset
  Sentiment Agent     — Claude classification of trusted financial news + curated financial
                        X accounts + sources like Yahoo Finance
  Buzz Agent           — quantifiable social buzz on X, hunting for hidden edges (secondary signal)
  Calendar Agent        — financial/economic calendar + earnings calendar
  [future signal agents plug in the same way]
        ↓  (each publishes normalized signals to a shared signal bus)
Master Agent (orchestrator daemon)
  - reads the latest signal from every sub-agent, per tracked item
  - generates every valid COMBINATION of currently-available signals, where QUANT IS
    ALWAYS REQUIRED IN THE COMBINATION plus one or more of {sentiment, buzz, calendar, history}
  - evaluates each combination independently for agreement + edge + confidence
  - dedupes overlapping combinations that fire on the same market
        ↓
Quarter-Kelly sizing → dry-run by default → Kalshi execution → SQLite trade log → calibration
```

## Why This Is Different From The Reference Pipeline

The reference pipeline is a single synchronous/async script that compares one Claude sentiment classification against the market price. This agent needs more, for two reasons: it has multiple genuinely independent signal sources worth checking, and none of those sources should be a hard dependency for the others.

### Multiple independent signals, not all required at once

Five signal types, each produced by its own independent sub-agent:

1. **Quant signal** — momentum/trend where a real, continuously-quoted price exists (gold, silver, copper, oil, BTC, and a company's public stock price if it has one).
2. **Sentiment signal** — Claude classification of a *curated, trusted* feed: financial news accounts on X that we explicitly point the agent to, Yahoo Finance, and similar trusted outlets. This is a **curated-source** feed, not a "listen to everything" feed.
3. **Buzz signal** — quantifiable social buzz on X, watching for *hidden* edges — e.g. a company quietly turning around its marketing and social presence (mentions, sentiment, engagement, follower growth all shifting positive) well before that shows up in an earnings report. This is the least important signal of the five and should never be treated as a primary driver — it's a supplementary lens that helps find edges the other signals miss, not one the system depends on.
4. **Calendar signal** — a financial/economic calendar (rate decisions, CPI/PPI/NFP/GDP, OPEC+ meetings, company earnings dates) for timing and event-risk context.
5. **History signal** — pattern detection on the Kalshi market's *own* price candlesticks (momentum vs. mean-reversion in the market's implied probability), translated to the item's direction. Supplementary, weighted below quant; see the History Agent section below.

### No signal is required, but no edge comes from just one — and quant is never optional

The old design required either all signals to be present, or split fusion into rigid market-type paths. That's wrong for two reasons: requiring everything to line up at once creates interference — real edges get thrown out just because one unrelated signal is silent or neutral — and a single signal alone is too weak/noisy to trade on, even a strong one.

The actual rule: **the master agent tries every combination of available signals for a tracked item that includes the quant signal plus one or more of {sentiment, buzz, calendar}, and any such combination that clears its bar becomes its own independent edge.** `quant + sentiment` is the baseline, simplest edge and should fire on its own whenever those two agree. `quant + buzz`, `quant + calendar`, `quant + sentiment + buzz`, and every other quant-anchored combination are all valid, separate ways to find a trade.

**Quant is the one non-negotiable signal.** It's the only signal grounded in a real, independent, continuously-quoted price — sentiment, buzz, and calendar context are all useful confirmation, but none of them alone is a reliable enough read on direction to trade on. Combinations like `sentiment + buzz` or `sentiment + calendar` or `buzz + calendar` — anything that excludes quant — are never generated, no matter how strongly those signals agree with each other. If quant isn't available or isn't fresh for a tracked item, no edge is generated for that item at all, full stop, regardless of what the other signals say.

## Target Markets

Kalshi questions about:

```text
Gold price thresholds (e.g. "Will gold close above $X by [date]")
Bitcoin price thresholds / new highs
WTI / Brent crude oil price thresholds
Copper price thresholds
Silver price thresholds
Fed rate decisions and their knock-on effect on the above
Individual companies/brands with a live Kalshi market tied to price, earnings,
  or another measurable outcome — restricted to publicly traded names with a real,
  independent, continuously-quoted stock price, since quant is a required signal for
  every tracked item (see below). The initial watchlist should further focus on
  consumer-facing names where social/marketing buzz is plausibly a leading indicator
  (restaurants, retail, consumer brands, consumer tech) on top of that requirement.
  Private/pre-IPO companies with no tradable price are out of scope until/unless a
  reliable proxy price feed exists for them.
```

## The Sub-Agents

Each sub-agent is a separate long-running daemon process. It owns its own data fetching and processing end-to-end, and its only job is to publish a normalized signal to the shared signal bus — it has no knowledge of the other sub-agents, the fusion logic, or trading. This keeps them independently testable and means new signal types can be added later without touching existing agents or the master.

### Quant Agent — the mandatory anchor signal
```text
Polls real prices for gold/silver/copper/oil/BTC and any tracked public company stock
Computes momentum/trend, publishes direction + strength per tracked item
Data: metals-api.com/twelvedata (gold/silver), LME/twelvedata (copper), EIA API or
  Alpha Vantage (WTI/Brent), Coinbase/Binance public feed (BTC), same equities data
  provider as swing-trade-signal-engine for a tracked stock

This is the one signal every edge combination must include. It is why a tracked item's
eligibility requires a genuine, independent, continuously-quoted price in the first
place — if this agent can't produce a fresh reading for an item, the master agent
must not generate any edge for that item, regardless of what sentiment/buzz/calendar say.
```

### Sentiment Agent
```text
Curated, trusted-source feed only — NOT a broad keyword firehose:
  - A configurable list of specific financial X accounts we point it to (e.g. major wire
    services, respected financial journalists/analysts — configured per deployment, not
    hardcoded to one set)
  - Yahoo Finance news (and similar trusted outlets/RSS as configured)
Claude / Gemini classifies each relevant item: bullish/bearish/neutral + materiality (0-1),
  same prompt pattern as the reference repo's classifier.py
Publishes direction + materiality per tracked item
```

### Buzz Agent
```text
Quantifiable, broad social buzz on X & Reddit (mention volume, engagement, sentiment, follower
  growth) for a tracked item, measured as a TREND vs. its own recent baseline — a
  noticeable acceleration/turnaround, not a one-off viral post
Purpose: hidden-edge detection — catching a shift (e.g. a marketing overhaul turning a
  brand's social presence around) before it's obvious in news headlines
This is explicitly the lowest-weighted / most supplementary of the signals —
  useful for finding extra combinations, never load-bearing on its own
Secondary corroboration sources: Reddit, Google Trends, StockTwits — but X/Reddit is
  the primary focus per this agent's design
```

### Calendar Agent
```text
Scheduled macro events: central bank rate decisions, CPI/PPI/NFP/GDP/PMI releases, OPEC+
  meetings — a ForexFactory-calendar-style feed. Scraping economic calendars is disallowed
  by terms; we use a reliable economic calendar API equivalent providing the same event/time/impact
  data (such as Financial Modeling Prep's economic calendar)
Per-company earnings dates via a standard earnings-calendar API
Publishes: is there a scheduled event coming up for this item, how close, and how
  high-impact
```

### History Agent
```text
Pattern detection on the KALSHI MARKET's own price history (not the outside world). Pulls the
  representative market's daily candlesticks (Kalshi historical/live candlestick API) and reads
  the YES-mid price series for two repeatable, tradable shapes:
    - momentum : a sustained, consistent drift -> lean with it
    - reversion: a sharp recent over-reaction spike vs a flat/opposite base -> fade it
Translates the YES-price read to the item's direction via the market's yes_is_bullish
  interpretation (so inverted "close BELOW" markets flip correctly).
Supplementary only: confidence is capped below quant and it never anchors an edge on its own
  (quant stays mandatory). No matched market / too few candles / no clear pattern -> no signal.
  Like buzz/calendar it can't be cleanly backtested and must prove itself via calibration.
```

### Future Sub-Agents
```text
New signal types (e.g. COT positioning, options skew, cross-asset correlation) should be
  addable as new daemons that publish to the same signal bus, without modifying the
  master agent's core loop or any existing sub-agent.
```

## Master Agent

The orchestrator daemon. Responsibilities:

```text
Read the latest fresh signal from each sub-agent, per tracked item, from the shared
  signal bus
For a tracked item to be eligible for ANY edge, the quant agent must have a fresh
  signal for it — if not, skip the item entirely this cycle, no matter how strong
  sentiment/buzz/calendar look
For eligible items, enumerate every combination of {quant} + one-or-more of the
  currently-available, fresh {sentiment, buzz, calendar, history} signals — e.g. {quant,
  sentiment}, {quant, buzz}, {quant, calendar}, {quant, sentiment, buzz}, {quant,
  sentiment, calendar}, {quant, buzz, calendar}, {quant, sentiment, buzz, calendar}.
  Combinations that don't include quant (e.g. {sentiment, buzz}) are never generated.
Evaluate each combination independently:
  - do the signals in this combination agree on direction (no contradiction within
    the combination)
  - does combined confidence/materiality clear the threshold for that combination
  - does the resulting edge vs. Kalshi's implied probability clear EDGE_THRESHOLD
Any combination that clears its bar is a valid, independent edge candidate
Dedupe: if multiple combinations fire on the SAME market at the same time, take only
  one trade — prefer the combination with more agreeing signals and/or the highest
  confidence, never stack size across overlapping combinations
Dedupe across strikes too: every strike of one event ladder (e.g. the silver-monthly
  "above $62.99 / $63.99 / $67.99" markets) settles off the SAME closing price, so take
  at most one position per event, and never add a strike to a ladder already held
Learn WHERE the edge wins, not just with which signals: calibration is tracked per
  signal combination AND per (item, horizon) bucket — daily / weekly / monthly by
  time-to-resolution. A bucket with a proven losing record is vetoed; a proven winner
  boosts confidence. Prefer (in priority and in stake) fast-resolving markets: a daily
  recycles capital and produces calibration feedback within hours, a monthly locks both
  for weeks
Hand qualifying edges to quarter-Kelly sizing and the executor
```

Hard floors: **never generate a trade from a single signal, and never generate an edge
combination that excludes quant.** Quant plus one or more of the others, always.

## Shared Signal Bus

Sub-agents run as separate daemons/processes, so they need a simple shared mechanism to hand signals to the master rather than direct function calls. Start simple: a SQLite table (`signals`) that each sub-agent daemon appends normalized rows to (tracked_item, signal_type, direction, confidence, detail, published_at), and the master agent polls for fresh rows per tracked item. This matches the reference repo's existing use of SQLite (`logger.py`) and avoids adding infrastructure (Redis/message broker) until there's a real latency reason to. A message-broker upgrade path (Redis pub/sub, ZeroMQ) is a fine future enhancement if polling latency becomes a problem.

## Operator UI

A multi-daemon system is hard to reason about from scattered terminal logs — with four sub-agents plus a master all running independently, we need a real visual layer, not just a `rich` terminal table like the reference repo's `dashboard.py`.

Build a local web-based UI (e.g. a small FastAPI backend + a single-page HTML/JS frontend, or React dashboard) that runs alongside the daemons and shows, at a glance:

```text
Daemon health — is each sub-agent (quant/sentiment/buzz/calendar) and the master agent
  alive, when did it last publish a signal, is it erroring
Per tracked item — the latest reading from each sub-agent side by side (direction,
  confidence, timestamp), so it's visually obvious which items currently have enough
  live signals to even be eligible for an edge
Live combination/edge feed — as the master agent evaluates combinations, show which
  ones fired, which were rejected and why (missing quant, disagreement, below threshold),
  and the resulting edge size
Trade log — open/closed positions, dry-run vs. live, P&L
Calibration view — accuracy per signal combination over time (this is the same data
  calibrator.py tracks, just visualized instead of read from a table)
```

It should read from the same SQLite signal bus and trade/calibration tables the daemons already write to — no separate data pipeline, just a UI layer on top of data that already exists. Polling every few seconds is fine; this doesn't need to be sub-second real time.

## Architecture

```text
predictions-macro-agent/
  README.md
  .env.example
  requirements.txt
  setup.sh
  config.py               # settings, API keys, thresholds, tracked-item watchlist,
                           #   curated X account list for the sentiment agent
  shared/
    signal_bus.py           # shared SQLite-backed signal store — sub-agents publish, master reads
    models.py                # Signal dataclass: tracked_item, signal_type, direction,
                              #   confidence, detail, published_at
    markets.py                # Kalshi API fetch, filtered to markets on tracked items
  agents/
    quant_agent.py             # daemon — price/momentum per tracked item
    sentiment_agent.py          # daemon — curated X accounts + Yahoo Finance -> Claude/Gemini classification
    buzz_agent.py                 # daemon — broad X/Reddit buzz-trend tracking (secondary signal)
    calendar_agent.py              # daemon — economic + earnings calendar
  master_agent.py                # orchestrator daemon — combination generation, evaluation, dedup, sizing
  edge.py                         # combination-evaluation + quarter-Kelly sizing logic used by master_agent
  executor.py                     # dry-run + live Kalshi order execution
  logger.py                       # SQLite — trades, signals, calibration
  calibrator.py                    # tracks accuracy PER SIGNAL COMBINATION, not just overall
  backtest.py                      # historical replay against resolved markets
  ui/
    server.py                       # local web server (FastAPI or similar) serving the dashboard + read APIs
    static/ or templates/            # frontend — daemon health, per-item signals, live edge feed, trades,
                                      #   calibration, all reading from the existing SQLite tables
  cli.py                            # start (launches master + all sub-agent daemons), ui (launches the web
                                    #   dashboard), watch, backtest, calibrate, verify, and --only <agent>
                                    #   to run a single daemon standalone
  tests/
    test_edge_combinations.py
    test_quant_agent.py
    test_sentiment_agent.py
    test_buzz_agent.py
    test_calendar_agent.py
```

## Risk Management

```text
DRY_RUN=true by default — no live orders until explicitly enabled
MAX_BET_USD — single-bet cap
DAILY_LOSS_LIMIT_USD — pipeline halts if breached
MAX_VOLUME_USD / MIN_VOLUME_USD — same niche-market filter as the reference pipeline
Quarter-Kelly position sizing, never full-Kelly
Never trade on a single signal — 2 or more must agree
Quant must always be one of the signals in any combination — no edge is ever generated
  from sentiment/buzz/calendar alone, and no edge is generated at all for an item if
  the quant agent has no fresh signal for it
If multiple combinations fire on the same market at once, take exactly one trade
  (highest agreement/confidence), never stack
Buzz signal is supplementary only — weight it lower, never let it dominate a
  combination's confidence score
No new entries immediately ahead of a major scheduled calendar event without a fresh,
  confirming signal
Paper-trade (dry-run) validation period required before flipping DRY_RUN off
```

## MVP Acceptance Criteria

```text
Each sub-agent (quant, sentiment, buzz, calendar) runs as its own daemon process and
  independently fetches, processes, and publishes normalized signals to the shared
  signal bus.
The master agent daemon reads fresh signals per tracked item and enumerates every
  valid 2-or-more combination.
The master agent evaluates each combination independently (agreement + confidence +
  edge threshold) and treats each qualifying combination as its own edge.
Every combination the master agent evaluates includes the quant signal — combinations
  of only sentiment/buzz/calendar are never generated, and items with no fresh quant
  signal produce no edge at all that cycle.
The master agent dedupes overlapping combinations that fire on the same market —
  exactly one trade per market per event, not one per combination.
The app never generates a trade from a single signal.
The app logs every sub-agent signal, every combination evaluated, every trade, and
  every outcome to SQLite.
The app runs in dry-run mode by default and never places live orders without an
  explicit flag.
The app has a backtest command that replays resolved markets and reports accuracy
  PER SIGNAL COMBINATION (so it's possible to see, e.g., that quant+sentiment is more
  reliable than quant+buzz).
cli.py can launch all daemons together (`start`) or run a single sub-agent standalone
  for debugging (`--only <agent>`).
A local web UI (`cli.py ui`) shows daemon health, per-item signal readings, the live
  combination/edge feed with rejection reasons, the trade log, and per-combination
  calibration — all reading from the existing SQLite tables.
```

## Future Enhancements

```text
CFTC Commitment of Traders (COT) positioning as an added sub-agent signal for commodities
Cross-asset correlation checks (e.g. DXY vs. gold, rates vs. gold) as another sub-agent
Options-implied skew on correlated futures as a sentiment proxy
Message-broker signal bus (Redis pub/sub or ZeroMQ) if SQLite polling latency becomes
  a real bottleneck
Per-combination calibration dashboards — surfacing which signal combinations are
  actually profitable over time, so weighting can be tuned per combination
App store ranking / download-trend data as an additional buzz input for consumer companies
TikTok trend data, if a workable API/access path exists
Slack/Discord alerting on fused signals before auto-execution
```

## Development Notes

Build and validate one sub-agent daemon at a time — each should run standalone and print
real signals before it's wired into the shared signal bus. Bring the master agent online
only once at least two sub-agents are reliably publishing. Do not enable live trading until
`backtest.py` and a real dry-run period both show specific signal combinations are actually
predictive, not just plausible-sounding — the per-combination calibration data is what
should decide that, not intuition.
