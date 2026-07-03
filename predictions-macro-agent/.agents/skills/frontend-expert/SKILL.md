---
name: frontend-expert
description: The operator dashboard for the Kalshi Macro Edge Agent — a Vite + React + TS + Tailwind + Recharts app in ui/frontend/ (with a legacy vanilla fallback), its typed API client, charts, and visual conventions. Use when editing the dashboard, adding a panel/chart, or wiring a new endpoint into the UI.
---

# Frontend: the operator dashboard

## What it is
- **Primary: `ui/frontend/`** — Vite + React 18 + TypeScript + Tailwind + Recharts. FastAPI
  serves the built `ui/frontend/dist/` at `/` when it exists (`ui/server.py`), else falls back
  to the legacy single-file `ui/static/index.html`. So the old UI keeps working until the
  first `npm run build`.
- Dev: `python cli.py ui` (API on :8787) + `cd ui/frontend && npm run dev` (:5173, proxies
  `/api` → :8787, see `vite.config.ts`). Build: `npm run build` → `dist`.
- **`src/api.ts` is the typed contract** — import its types + fetchers; never redefine types
  or hardcode fetch URLs. **`src/lib.ts`** has `usePoll(fn, ms, deps)`, `useCountUp`, and
  formatters (`money, pct, localTime, fmtAge, dirColor`). Everything polls every 3s.
- Components in `src/components/` (`Panel`, `Portfolio`, `Health`), composed in `src/App.tsx`
  (which also holds the Items/Combinations/Trades/Calibration panels). `tailwind.config.js`
  defines the palette tokens (`base, panel, panel2, edge, ink, dim, bull, bear, warn, accent,
  accent2`) + `flash`/`pulseDot` animations — use tokens, don't hardcode hex.

## The API it binds to (all GET, same origin)
`/api/config`, `/api/portfolio`, `/api/series?window=1D|1W|1M|ALL`, `/api/health`,
`/api/items`, `/api/combinations?limit=`, `/api/trades?limit=`, `/api/calibration` — all typed
in `src/api.ts`. To surface new data, add a `logger.py` reader + `server.py` endpoint (see
`backend-expert`), add the type + fetcher to `src/api.ts`, then a component. Never compute
money numbers client-side that the backend should own.

## Visual conventions
- **Semantic color is load-bearing:** green = bullish / profit / healthy, red = bearish /
  loss / error, amber = warning / stale / DRY-RUN. Use a cool accent (teal/blue/indigo) for
  neutral chrome and chart strokes — NOT green (the old UI was too monochrome-green and hard
  to read). Distinct elevated panel surfaces so each card separates clearly.
- Direction (`bullish/bearish/neutral`) vs side (`YES/NO`) are different — color by meaning.
- Show freshness: `readings.*.fresh` false → stale marker; `eligible` = fresh directional
  quant. Combination `reason` chips include `not_price_market` (rejected, not dropped).
- DRY RUN / LIVE badge from `/api/config.dry_run` (amber/red). Timestamps are UTC → format to
  local.

## Liveness (the dashboard should feel alive)
Count-up money numbers on change; flash new rows in the combo/trade feeds; pulse healthy
status dots; animate the activity sparkline (`series.activity`). Keep motion subtle and honor
`prefers-reduced-motion`. In dry-run the equity line is flat at bankroll (realized PnL 0) —
render truthfully and lean on committed-capital + activity series for early liveness.

## Regenerating the UI with Claude Design
`ui/DESIGN_PROMPT.md` is the maintained prompt. When the API changes, update that prompt's
endpoint/shape list so a regenerated `index.html` stays wired correctly.

## Verify
`python cli.py ui` → open http://127.0.0.1:8787 and confirm every panel renders against a
possibly-empty DB without console errors.
