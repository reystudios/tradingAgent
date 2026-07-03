# Handoff: Macro Edge Agent — Operator Cockpit (redesign + run control)

## Overview
Read-only, auto-refreshing monitoring dashboard for the **Macro Edge Agent** — a multi-daemon
system that bets on Polymarket prediction markets. This handoff covers a full **visual redesign**
(dark blue/purple/pink theme, replacing the old blue-dominant look) plus one **new functional
feature**: an **agent run control** (Start / Pause) and a **shutdown/close** action.

The target codebase is already scaffolded: **Vite + React 18 + TypeScript + Tailwind + Recharts**
in `ui/frontend/`, with a typed API client at `src/api.ts` and helpers in `src/lib.ts`
(`usePoll`, `useCountUp`, `money`, `pct`, `localTime`, `fmtAge`, `dirColor`). Reference components
exist: `Panel.tsx`, `Portfolio.tsx`, `Health.tsx`, and `App.tsx` composes everything. Everything
polls every 3s via `usePoll`.

## About the Design Files
`Macro Edge Agent.dc.html` in this bundle is a **design reference created in HTML** — a working
prototype showing the intended look and behavior. It is **not production code to copy directly**.
The task is to **recreate this design inside the existing `ui/frontend/` React + TypeScript +
Tailwind + Recharts scaffold**, using its established patterns: bind to `src/api.ts` types and
fetchers (do not redefine types or hardcode URLs), use `src/lib.ts` helpers, keep the `usePoll`
3s model, and add palette tokens to `tailwind.config.js` rather than hardcoding hex.

The prototype fakes all data client-side (mock series, feed, trades) purely to demonstrate the UI.
Ignore the mock data generators; wire the real components to `api.ts`.

## Fidelity
**High-fidelity.** Final colors, typography, spacing, and interactions are all intended as shown.
Recreate the UI faithfully using the scaffold's Tailwind theme + Recharts. Exact hex values,
font sizes, and radii are listed in **Design Tokens** below.

---

## NEW FEATURE — Agent Run Control + Shutdown

This is the primary functional addition and the one piece the prototype **cannot infer from
`api.ts`** — the backend contract must be defined. The operator added start/stop/pause to the
agent backend; the UI needs to drive it.

### Run states
Three states: `running` | `paused` | `stopped`.
- **running** — daemons active, edge feed streaming, liveness indicators pulsing (violet).
- **paused** — daemons keep heartbeating but no new evaluations/fires; **the edge feed stops
  receiving new rows**; liveness reads "feed paused" (amber, static dot).
- **stopped** — agent shut down; feed halted; liveness reads "agent stopped" (red, static dot).
  In the real app, **Stop closes the cockpit / shuts down the process** — see Shutdown below.

### Run control UI (top bar, left of the risk-config summary)
A rounded pill-group container (`bg #16131f`, `1px #2c2640` border, radius 11px, padding
`5px 6px 5px 10px`, flex, gap 9px) containing:
1. **Status pill** — `● {STATE}` in IBM Plex Mono 10.5px/600, letter-spacing 0.08em, padding
   `6px 11px`, radius 8px. Colored by state: running = green `#34d399` on `rgba(52,211,153,0.13)`
   with `1px rgba(52,211,153,0.30)` border; paused = amber `#fbbf24` family; stopped = red
   `#f87171` family. The status dot pulses (`pulseDot` 2s) **only when running**.
2. A vertical divider (`1px #2c2640`, `padding-left 7px`).
3. Two action buttons **Start** (▶) and **Pause** (❚❚), IBM Plex Sans 11px/600, padding `6px 11px`,
   radius 7px, gap 6px, `transition:all .15s`. The button matching the **current** state is
   filled with that state's color and dark text `#0c0a14`; inactive buttons are transparent with
   `#9d93b5` text and the glyph tinted in the button's own color.
   - Clicking **Start** → set run state `running` (resume).
   - Clicking **Pause** → set run state `paused`.

> Note: **Stop is intentionally NOT in this group** — because Stop closes the app, it lives as a
> separate corner action (below). Keep them separate.

### Shutdown / Close (top-right corner)
A single **✕ icon button** pinned to the far top-right of the header: 34×34px, radius 9px,
`1px #2c2640` border, `bg #16131f`, color `#9d93b5`, font-size 15px. Hover: `bg
rgba(248,113,113,0.12)`, border `rgba(248,113,113,0.35)`, color `#f87171` (red). `title`/`aria-label`
= "Stop agent & close cockpit".

Clicking ✕ opens a **confirm modal** (does NOT close immediately):
- Fixed full-screen overlay, `bg rgba(6,5,12,0.72)`, `backdrop-filter: blur(4px)`, centered card.
- Card: 380px max, padding 22px, `bg #16131f`, `1px #2c2640` border, radius 16px, shadow
  `0 30px 80px -20px rgba(0,0,0,0.85)`.
- Header row: red square glyph `■` in a 34×34 rounded tile (`bg rgba(248,113,113,0.12)`, red),
  then title **"Stop agent & close?"** (IBM Plex Sans 15px/600, `#ece8f5`).
- Body: "This shuts down every daemon, halts the edge feed, and closes the cockpit. Open positions
  are unaffected." (12.5px/400, `#9d93b5`, line-height 1.55).
- Actions (right-aligned, gap 9px): **Cancel** (ghost, `#9d93b5`, `1px #2c2640`) and **Stop &
  close** (red: `rgba(248,113,113,0.14)` bg, `rgba(248,113,113,0.32)` border, `#f87171` text).
  - Cancel → dismiss modal, no state change.
  - Stop & close → set run state `stopped`, then perform the real shutdown/close.

### Backend contract to define (not in current api.ts)
- `getRunState()` → `{ state: 'running' | 'paused' | 'stopped' }` — poll alongside the 3s `usePoll`.
- `setRunState(state)` → `POST` that starts / pauses / stops the agent. Start & pause are
  reversible; stop shuts the process (and the UI closes — e.g. `window.close()`, route away, or
  whatever the deployment uses).
- While `paused` or `stopped`, the client should stop appending new edge-feed rows and reflect the
  state in the liveness indicators (top-bar clock sub-line + edge-feed header "live/paused/halted").

---

## Screens / Views

Single scrolling dashboard, `max-width: 1480px`, centered, `padding: 0 22px 60px`. Sections top→bottom:

### 1. Top bar (sticky)
`position:sticky; top:0; z-index:30`, flex space-between, wraps. `padding:14px 4px 13px`, bottom
border `1px #2c2640`, `bg rgba(12,10,20,0.86)` + `backdrop-filter: blur(10px)`.
- **Left:** 30×30 rounded-8 logo tile with gradient `linear-gradient(135deg,#a78bfa,#f472b6)`,
  dark glyph `◈`; title **"Macro Edge Agent"** (16px/600) + mono subtitle **"KALSHI ·
  MULTI-DAEMON COCKPIT"** (10.5px, `#9d93b5`, letter-spacing 0.04em).
- **Right cluster (gap 16px, wraps):** run control (above) · risk-config summary · LLM toggle ·
  DRY RUN badge · clock block · ✕ close button (rightmost / corner).
- **Risk-config summary:** mono chips `edge ≥{edge_threshold}` · `conf ≥{confidence_floor}` ·
  `max ${max_bet_usd}` · `daily ${daily_loss_limit_usd}` (from `getConfig`), 11.5px, `#9d93b5`,
  values in `#ece8f5`, container `1px #2c2640` / `bg #16131f` / radius 10px.
- **LLM toggle:** segmented Claude / Gemini with a sliding gradient highlight
  (`linear-gradient(135deg,#a78bfa,#f472b6)`); availability driven by `has_claude_key`/`has_gemini_key`
  (disabled + grey dot when key missing, green dot when available). This is a client display toggle.
- **DRY RUN badge:** amber pill (`rgba(251,191,36,*)`) with pulsing dot, shown when `config.dry_run`.
  In LIVE mode show a red LIVE badge instead.
- **Clock block:** live local time (mono 15px/600) + sub-line liveness indicator (see run states).

### 2. Portfolio hero (`getPortfolio` + `getSeries(window)`)
Panel: `bg #16131f`, `1px #2c2640`, radius 16px, shadow `0 14px 40px -20px rgba(0,0,0,0.8)`.
Header row: "PORTFOLIO" label + "paper · pre-fee" tag; right side a **HERO A/B/C** layout toggle
and a **1D/1W/1M/ALL** window toggle (both segmented, active = violet `#a78bfa` on
`rgba(167,139,250,0.16)`).
Three interchangeable hero layouts (keep all three; A is default):
- **A — classic split:** left column = big **EQUITY** (mono 42px, count-up via `useCountUp`),
  realized-P/L chip (green/red + ▲/▼ arrow + pct + "realized"), then a stat list (Available,
  Open exposure, Committed today, Trades). Right column = gradient equity area chart (fills
  remaining height) + an ACTIVITY bar sparkline (evaluated bars in `#2f2947`, fired overlaid in
  `#a78bfa`) with an "N fired / M eval" summary.
- **B — stat cards + dual chart:** row of 5 stat cards (Equity, Realized P/L, Available, Open
  exposure, Committed today) over a 1.8fr/1fr grid: equity area chart + committed-capital chart +
  activity bars.
- **C — centered overlay:** oversized equity (mono 48px) + realized chip on top; full-width equity
  area chart **with the committed-capital line overlaid** (amber dashed); legend + inline stats below.

**Equity area chart** (Recharts `AreaChart`): fill gradient top→bottom violet→purple→transparent
(`#a78bfa` @0.32 → `#a855f7` @0.10 → `#f472b6` @0), stroke a left→right gradient `#a78bfa`→`#f472b6`
at 2.4px, smooth (monotone) curve, last-point dot `#f472b6` r3.6 with a soft ring. Committed-capital
line = amber `#fbbf24` dashed (`4 4`), 1.7px, opacity 0.72.

**Honesty rule (keep):** in a fresh dry run, realized P/L and equity are **flat at bankroll** until
the resolver settles markets. Do NOT invent a climbing curve. Lean on committed-capital + activity
series for early liveness. `direction` (bullish/bearish/neutral) ≠ `side` (YES/NO) — color by
semantic meaning. Timestamps are UTC → render via `localTime`.

### 3. Daemon health strip (`getHealth`)
Panel; header "DAEMON HEALTH" + legend (ok/stale/error). Auto-fit grid of cards (min 150px). Each
card: agent name (mono uppercase), status dot top-right with a **ping ring** + pulse when healthy,
status label colored (ok green / stale amber / error red / idle grey), and "beat {age} · sig {age}"
(via `fmtAge`). Card border/bg tints toward amber/red when stale/erroring. Agents: quant, sentiment,
buzz, calendar, history, resolver, master.

### 4. Tracked items (`getItems`)
Panel with a horizontally-scrollable table (min-width 840px). Columns: ITEM, then 5 signal columns
(quant, sentiment, buzz, calendar, history), then ELIGIBLE. Each signal cell = direction arrow
(▲ bullish green / ▼ bearish red / ● neutral grey) + confidence (mono 2-dp) + age + stale mark (✗)
+ optional pattern chip (momentum/reversion, purple `#c4b5fd` on `rgba(192,132,252,*)`). Null
readings render a muted em-dash cell. Eligible = green "● ELIGIBLE" pill, else muted "○ no".

### 5. Combination / edge feed (`getCombinations`)
Panel; header "Combination · edge feed" + a liveness indicator that reflects run state
(live/paused/halted). Grid header: TIME, ITEM, MARKET, COMBINATION, EDGE, STATUS. Rows stream in
(max-height 340px scroll). **New rows flash-slide in** using the `flashRow` animation
(`background rgba(167,139,250,0.20)→transparent` + `translateY(-5px)→0` over 1.15s). FIRED = green
chip; rejected = muted/amber/purple chip showing the `reason` (reasons include `not_price_market`,
`below_edge`, `below_confidence`, `disagreement`, `calendar_blackout`, `quant_neutral`).
Direction arrow colored by semantic direction. **When not running, stop appending rows.**

### 6. Trade log (`getTrades`)
Panel; columns TIME, ITEM (+combo), SIDE (YES green / NO red), BET, ENTRY, SLIP (¢, red if >0.05,
green otherwise), STATUS (executed = violet, dry_run = grey, unfilled = amber, error = red).
Empty state: "No trades yet — daemons are still evaluating."

### 7. Calibration (`getCalibration`)
Panel; header "Calibration · accuracy per combination", "resolved markets only". Rows: combo name,
"N res", "N W", a horizontal accuracy bar, and accuracy % colored ≥60 green / 50–59 grey / <50 red.
Empty state when no resolved markets.

## Interactions & Behavior
- **Run control:** Start → running, Pause → paused (see state table). ✕ → confirm modal → Stop &
  close sets stopped + performs shutdown.
- **Toggles:** HERO A/B/C swaps hero layout; 1D/1W/1M/ALL refetches `getSeries(window)`; LLM toggle
  is a client display toggle gated by key availability.
- **Count-up** on equity/realized via `useCountUp`.
- **Flash** new feed/trade rows since last poll (`flashRow`).
- **Pulse** healthy status dots; **ping ring** on healthy daemons.
- **prefers-reduced-motion:** disable all animations/transitions (already respected in prototype).

## State Management
- `runState: 'running'|'paused'|'stopped'` (from `getRunState`, mutated by `setRunState`).
- `confirmClose: boolean` (shutdown modal open).
- `heroVariant: 'A'|'B'|'C'`, `window: '1D'|'1W'|'1M'|'ALL'`, `llm: 'claude'|'gemini'` (client UI).
- Polled data: config, portfolio, series(window), health, items, combinations, trades, calibration —
  all via `usePoll` @ 3s, bound to `api.ts`.
- Feed accumulation: append new combination rows; **gate on `runState === 'running'`**.

## Design Tokens
**Colors (dark blue/purple/pink theme):**
- Base bg `#0c0a14` (with-alpha `rgba(12,10,20,α)`)
- Panel `#16131f` · elevated/panel2 `#1e1a2b` (`rgba(30,26,43,α)`)
- Border/edge `#2c2640` (`rgba(44,38,64,α)`) · activity-bar track `#2f2947`
- Text: ink `#ece8f5` · bright-mono `#d6cdec` · dim `#9d93b5` · dim2 `#6b6285` · dim3 `#574d70`
- **Accent violet `#a78bfa`** (chrome, selected states, chart stroke start, live pulse) —
  with-alpha `rgba(167,139,250,α)`
- Chart mid **purple `#a855f7`** · accent2 **pink `#f472b6`** (gradient end, markers, LLM highlight)
- Pattern accent light-purple `#c4b5fd` on `rgba(192,132,252,α)`
- Semantic (unchanged): bull/profit/healthy green `#34d399` (`rgba(52,211,153,α)`);
  bear/loss/error red `#f87171` (`rgba(248,113,113,α)`); stale/warn/dry-run amber `#fbbf24`
  (`rgba(251,191,36,α)`)
- Signature gradient: `linear-gradient(135deg,#a78bfa,#f472b6)` (logo, LLM highlight);
  chart fill `#a78bfa→#a855f7→transparent`, chart stroke `#a78bfa→#f472b6`.
- Overlay scrim `rgba(6,5,12,0.72)` + blur(4px).

**Typography:** IBM Plex Sans (UI text) + IBM Plex Mono (numbers, labels, times). Weights 400/500/600/700.
Section labels ~9.5–11px/600, letter-spacing ~0.13em, uppercase, `#9d93b5`. Big equity 42–48px mono/600.

**Radius:** chips/cells 5–9px · buttons 7px · pills 8–9px · panels 14–16px · logo tile 8px.
**Shadows:** panels `0 12px 32px -16px rgba(0,0,0,0.7)`; hero `0 14px 40px -20px rgba(0,0,0,0.8)`;
modal `0 30px 80px -20px rgba(0,0,0,0.85)`.
**Spacing:** page gutter 22px; section gap 16px; panel padding 14–22px; card gap 12px.
**Animations:** `flashRow` 1.15s ease-out; `pulseDot` 2s; `ping` 2.2s; `livePulse` 1.6s;
window/count-up transitions ~700ms ease-out.

> Add these to `tailwind.config.js` theme tokens (`base`, `panel`, `panel2`, `edge`, `ink`, `dim`,
> `accent`, `accent2`, `bull`/`bear`/`warn`) rather than hardcoding hex in components.

## Assets
None external. Logo is a CSS gradient tile with a `◈` glyph; arrows/dots are Unicode + CSS.
Fonts load from Google Fonts (IBM Plex Sans + IBM Plex Mono). Charts should use Recharts (the
prototype hand-rolls SVG only because it can't import Recharts — use Recharts in the app).

## Files
- `Macro Edge Agent.dc.html` — the full design reference (all sections, run control, shutdown modal,
  mock data). Open in a browser to see live behavior.
- Target scaffold (already in your repo): `ui/frontend/src/api.ts`, `src/lib.ts`,
  `src/components/{Panel,Portfolio,Health}.tsx`, `src/App.tsx`, `tailwind.config.js`.
