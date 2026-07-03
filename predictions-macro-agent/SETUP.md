# Setup & Operating Guide

Everything you need to take this repo from a fresh clone to a fully working, dry-run
Kalshi Macro Edge Agent — then the gated checklist for eventually going live.

The system is **built to run keyless in dry-run today**. API keys progressively unlock
more of it (sentiment, calendar, the deferred X source). Nothing here places a real order
until you deliberately turn that on (last section).

---

## 0. TL;DR

```bash
cd predictions-macro-agent
bash setup.sh                      # venv + deps + .env + verify
# edit .env  → add ANTHROPIC_API_KEY and FMP_API_KEY (both free-ish, both optional)
python cli.py verify               # confirm keys + connectivity
python cli.py probe                # one live reading per agent
python cli.py start                # terminal A: all 5 sub-agents + master (DRY-RUN)
python cli.py ui                   # terminal B: dashboard → http://127.0.0.1:8787
```

Let it run for days in dry-run, then `python cli.py calibrate` to see which signal
combinations are actually predictive. Only then consider live (Section 7).

---

## 1. Prerequisites

- **Python 3.9+** (developed on 3.11).
- macOS/Linux/WSL, or Windows with Git Bash / PowerShell.
- Outbound HTTPS to: Coinbase, Yahoo Finance (yfinance), Kalshi API, StockTwits,
  Google Trends, and (if keyed) Anthropic + Financial Modeling Prep.

> **Corporate/VPN networks:** if `pip` or the app fails with
> `CERTIFICATE_VERIFY_FAILED`, your network runs a TLS-intercepting proxy. See
> [Troubleshooting → TLS/SSL](#tls--ssl-certificate-errors). **Do not** set the insecure
> flag on a normal home/office connection — it isn't needed there.

---

## 2. Install

**Option A — script (recommended):**
```bash
cd predictions-macro-agent
bash setup.sh
```
This creates `.venv`, installs `requirements.txt`, copies `.env.example` → `.env`, and
runs `verify`.

**Option B — manual:**
```bash
cd predictions-macro-agent
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

---

## 3. API keys — what to add and what each unlocks

Copy `.env.example` to `.env` and fill in what you want. **All keys are optional for
dry-run** — the app degrades gracefully and tells you what's inactive. Priority order:

| Key | Unlocks | Get it | Cost | Priority |
|---|---|---|---|---|
| `ANTHROPIC_API_KEY` | **Sentiment agent** (Claude classifies headlines). Without it sentiment is always `neutral`, so **no `quant+sentiment` edges fire** — this is the single most valuable key. | [console.anthropic.com](https://console.anthropic.com) | pay-as-you-go, pennies (uses Haiku) | **High** |
| `FMP_API_KEY` | **Calendar agent** (economic + earnings calendar) and the pre-event blackout rule. Without it, calendar is "unavailable" and no `*+calendar` combos form. | [financialmodelingprep.com](https://site.financialmodelingprep.com/developer/docs) | free tier (~250 req/day) | **High** |
| `REDDIT_CLIENT_ID` / `REDDIT_CLIENT_SECRET` | Extra buzz corroboration via Reddit. Buzz already works keyless via StockTwits + Google Trends. | [reddit.com/prefs/apps](https://www.reddit.com/prefs/apps) (script app) | free | Low |
| `TWELVEDATA_API_KEY` | Backup quant price source. Default quant uses keyless Coinbase + yfinance; yfinance is unofficial, so a keyed backup is worth having before production. | [twelvedata.com](https://twelvedata.com/pricing) | free tier (800 req/day) | Low |
| `X_BEARER_TOKEN` | The **deferred X source** for curated-account sentiment + broad buzz. Free X tier can't read timelines/recent-search, so this needs a **paid** plan. Code path exists; it stays off until this is set. | [developer.x.com](https://developer.x.com) | ~$100/mo (Basic) | Optional |
| `KALSHI_KEY_ID` / `KALSHI_PRIVATE_KEY` / `KALSHI_PRIVATE_KEY_PATH` / `KALSHI_USE_DEMO` | **Live order execution only.** Not needed for dry-run or backtest. | Kalshi account / API credentials | — | Live only |

Risk/behavior settings also live in `.env` (safe defaults shown in `.env.example`):
`DRY_RUN`, `MAX_BET_USD`, `DAILY_LOSS_LIMIT_USD`, `EDGE_THRESHOLD`,
`MIN_VOLUME_USD`/`MAX_VOLUME_USD`, `COMBINATION_CONFIDENCE_FLOOR`, the per-signal TTLs,
and `CALENDAR_BLACKOUT_HOURS`/`_CONF`.

> **Never commit `.env`.** It's gitignored. Keys come from the environment only.

---

## 4. Verify the install

```bash
python cli.py verify
```
Reads like this (SKIP just means an optional key isn't set):

```
PASS  Python 3.11.9
PASS  core dependencies installed
PASS  .env file
SKIP  ANTHROPIC_API_KEY (sentiment stays neutral without it)
SKIP  FMP_API_KEY (calendar agent unavailable without it)
SKIP  Kalshi API Key ID (needed only for --live)
PASS  Coinbase price feed
PASS  Kalshi API (5 markets)
PASS  SQLite schema
READY
```

Turn the two High-priority SKIPs into PASS by adding `ANTHROPIC_API_KEY` and `FMP_API_KEY`
to `.env`, then re-run `verify`.

---

## 5. First smoke test — one reading per agent

```bash
python cli.py probe                       # test watchlist: btc, gold, chipotle, starbucks
python cli.py probe --items btc,nike      # any watchlist keys
```
You should see real quant prices/momentum immediately. Sentiment shows real direction only
once `ANTHROPIC_API_KEY` is set; calendar shows rows only once `FMP_API_KEY` is set; buzz
works keyless (Google Trends + StockTwits) but is intentionally low-confidence.

---

## 6. Run the system (dry-run)

Two terminals (same venv, from `predictions-macro-agent/`):

**Terminal A — daemons + master:**
```bash
python cli.py start                 # all 5 sub-agents + master, DRY-RUN by default
# debug a single daemon instead:
python cli.py --only quant          # or sentiment | buzz | calendar | history | master
```

**Terminal B — dashboard:**
```bash
python cli.py ui                    # http://127.0.0.1:8787  (polls every 3s)
```

What the dashboard shows (all reading the same SQLite the daemons write):
- **Daemon Health** — each sub-agent + master: alive / last-signal-time / erroring.
- **Tracked Items** — every sub-agent's latest reading side by side. An item is
  **eligible** (green) only when it has a *fresh, directional quant* signal — that's the
  hard gate for any edge.
- **Combination / Edge Feed** — every combination the master evaluated, `FIRED` or the
  rejection reason (`no_fresh_quant`, `disagreement`, `below_confidence`, `below_edge`,
  `priced_in`, `calendar_blackout`).
- **Trade Log** — dry-run vs. live, side, size, edge.
- **Calibration** — accuracy per signal combination (fills in after `calibrate`).

`python cli.py watch` is a terminal-only alternative that prints the master's fusion
decisions each cycle.

> Expect **few or no trades at first** — that's correct. Edges only fire when a fresh
> directional quant signal agrees with at least one other fresh signal *and* clears the
> confidence + edge thresholds against a matching, niche-volume Kalshi market.

---

## 7. Validate before going live (do NOT skip)

Live trading is gated on **evidence**, not vibes. The design intentionally makes you earn it.

1. **Run dry-run for a sustained period** (days, ideally weeks) with `cli.py start` up.
2. **Backtest what's reconstructable:**
   ```bash
   python cli.py backtest --limit 40
   ```
   This reports accuracy/PnL per combination — but only `quant` (+ proxy `sentiment`) is
   historically reconstructable. **Buzz and calendar combinations cannot be backtested**
   and must prove themselves in live dry-run.
3. **Check per-combination calibration** as dry-run trades resolve:
   ```bash
   python cli.py calibrate
   ```
   Look for combinations with **≥ 20 resolved trades AND ≥ 60% accuracy**. Treat
   `quant+buzz*` combinations with extra suspicion — buzz is the weakest signal.
4. **Sanity-check risk settings** in `.env`: `MAX_BET_USD`, `DAILY_LOSS_LIMIT_USD`,
   volume filter, `EDGE_THRESHOLD`, `COMBINATION_CONFIDENCE_FLOOR`.

### Turning live on (only after the above)

```bash
# in .env:
#   DRY_RUN=false
#   KALSHI_KEY_ID=...
#   KALSHI_PRIVATE_KEY=... (or path)
#   KALSHI_USE_DEMO=true          # rehearse against the demo host FIRST, then flip to false
python cli.py start --live                      # BOTH DRY_RUN=false AND --live required
```
A live order is placed **only** when `DRY_RUN=false` *and* `--live` is passed. Start with
the smallest `MAX_BET_USD` you can and watch the first fills closely.

> **Environments & credentials.** `KALSHI_USE_DEMO=true` routes to the demo host
> `https://external-api.demo.kalshi.co`; `false` routes to production
> `https://external-api.kalshi.com` (both add the `/trade-api/v2` prefix automatically).
> **Credentials are not shared between environments** — demo keys are issued at
> [demo.kalshi.co](https://demo.kalshi.co/) and only work against demo; production keys only
> work against production. Rehearse the full `--live` path against demo (real signing, fake
> money) before pointing it at production.

---

## 8. Troubleshooting

### TLS / SSL certificate errors
Symptom: `CERTIFICATE_VERIFY_FAILED` on `pip install` or when the app fetches data.
Cause: a TLS-intercepting proxy (corporate network / some sandboxes) whose root CA isn't
in your trust store.
- `pip`: `pip install --trusted-host pypi.org --trusted-host files.pythonhosted.org -r requirements.txt`
- App (dev only): set `MACRO_INSECURE_SSL=1` in the environment to disable verification.
  It logs a loud warning and **must never be used for live trading** or on a normal
  network. The proper fix is installing your proxy's root CA into the system trust store.

### `yfinance` returns no data / "possibly delisted"
Unofficial API; it rate-limits and occasionally hiccups. Re-run; the daemon retries with
backoff. For production, add `TWELVEDATA_API_KEY` as a backup source.

### Buzz shows `neutral 0.00` or "no buzz source reachable"
StockTwits and Google Trends rate-limit (HTTP 429). This is expected intermittently —
buzz is supplementary and never load-bearing. It recovers on the next cycle.

### An item never becomes "eligible"
It has no *fresh directional quant* signal: either the price fetch is failing (check
Health), or momentum is flat (`neutral`). No quant → no edge, by design.

### "0 markets matched" for an item
Kalshi may currently have no niche-volume market whose question mentions that item's
keywords. Widen `MAX_VOLUME_USD` in `.env` to include larger markets, or wait for relevant
markets to list. Matching is word-boundary based (so "gold" won't match "Golden State").

### No trades ever fire
Usually correct behavior. Loosen gradually if you understand the tradeoff:
lower `COMBINATION_CONFIDENCE_FLOOR` or `EDGE_THRESHOLD`, or set `ANTHROPIC_API_KEY` so
sentiment can contribute direction. Re-tighten before live.

---

## 9. Operational notes

- **Database:** `macro_agent.db` (SQLite, WAL) in the package dir — shared by all daemons
  and the UI. Delete it to reset all signals/trades/calibration (it's recreated on start).
  It's gitignored.
- **Freshness TTLs** (env-tunable): quant 15m, sentiment 6h, buzz 24h, calendar 24h. A
  signal older than its TTL is ignored by the master.
- **Loop intervals** (env-tunable): quant 5m, sentiment 15m, buzz 60m, calendar 60m,
  master 2m.
- **Watchlist:** edit `WATCHLIST` in `config.py`. Every item must have a real, continuously
  quoted price (`quant_symbol`) — that's the eligibility requirement for a required quant
  signal.
- **Tests:** `python -m pytest tests/ -q` (no network needed).

---

## 10. Syncing your data between machines

The agent's edge gets smarter as `trades`/`outcomes`/`calibration` accumulate (the
calibration-aware veto/boost and the item+horizon buckets read them every cycle), so you
want ONE track record that follows you — not a fresh blank slate per machine.

The snapshot is **personal trading data and is never committed** — `data/` is gitignored
(like `macro_agent.db` and `.env`), so the repo stays clean/shareable for other developers.
Move the file by hand (portable SSD/USB, direct copy):

```bash
# On the machine that has the data (e.g. desktop, after a night of dry-run):
python cli.py data export            # writes data/agent_data.sql (gitignored)
# copy data/agent_data.sql to the portable drive

# On the other machine (e.g. laptop, after a normal clone):
bash setup.sh                        # normal install (venv, deps, .env)
cd ui/frontend && npm install && npm run build && cd ../..   # dashboard (dist/ is gitignored)
# copy agent_data.sql from the drive into this repo's data/ folder
python cli.py data import            # replays the snapshot into the local macro_agent.db
python cli.py calibrate              # sanity check: the track record should be there
```

What travels: `trades`, `outcomes`, `calibration` (the track record), and
`market_interpretations` (the cached LLM market-semantics verdicts — saves re-interpreting
hundreds of markets, i.e. real API cost). What doesn't: raw `signals` and
`combinations_evaluated` telemetry (bulky, pruned after `PRUNE_KEEP_DAYS` anyway) and
`.env` (carry your keys over manually — it's never committed either).

**One machine at a time.** Export where you last ran the agent, import where you run next.
Running both live in parallel and merging is not supported (row ids would collide;
`import` overwrites same-id rows).

---

## 11. What's intentionally not done yet

- **X source** (curated-account sentiment + broad buzz) is stubbed behind `X_BEARER_TOKEN`
  because the free X tier can't read timelines/recent-search. Buzz runs on StockTwits +
  Google Trends until you add a paid X plan.
- **Live Kalshi path** is implemented but requires Kalshi API Key and RSA credentials.
- **Buzz and calendar combinations** have no historical backtest — validate them in live
  dry-run via `calibrate` before trusting them.
