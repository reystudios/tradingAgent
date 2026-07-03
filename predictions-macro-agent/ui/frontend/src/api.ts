// Typed client for the Macro Edge Agent JSON API.
// Shapes mirror ui/server.py exactly. In dev these hit the Vite proxy -> FastAPI:8787;
// in prod they are same-origin (FastAPI serves the built app). Use these types in every
// component — do NOT redefine them or compute money numbers the backend already returns.

export type Direction = "bullish" | "bearish" | "neutral";
export type Side = "YES" | "NO";
export type SignalType = "quant" | "sentiment" | "buzz" | "calendar" | "history";
export type RunState = "running" | "paused" | "stopped";

export interface Config {
  dry_run: boolean;
  bankroll_usd: number;
  max_bet_usd: number;
  daily_loss_limit_usd: number;
  edge_threshold: number;
  confidence_floor: number;
  ttl: Record<SignalType, number>;
  llm_provider: "claude" | "gemini";
  has_claude_key: boolean;
  has_gemini_key: boolean;
}

export interface Portfolio {
  bankroll: number;
  equity: number;
  realized_pnl: number;
  realized_pnl_pct: number;
  realized_today: number;
  open_exposure: number;
  available: number;
  committed_today: number;
  fees_total: number;
  max_drawdown: number;
  trades: { total_trades: number; by_status: Record<string, number> };
}

export interface SeriesPoint {
  t: string;
  v: number;
}
export interface ActivityPoint {
  t: string;
  fired: number;
  evaluated: number;
}
export interface Series {
  window: string;
  equity: SeriesPoint[];
  committed: SeriesPoint[];
  activity: ActivityPoint[];
}
export type Window = "1D" | "1W" | "1M" | "ALL";

export interface Health {
  agent: string;
  status: string | null;
  last_beat: string | null;
  last_signal_at: string | null;
  stale: boolean;
}

export interface Reading {
  direction: Direction;
  confidence: number;
  detail: string;
  published_at: string;
  fresh: boolean;
  age_sec: number;
}
export interface Item {
  key: string;
  name: string;
  asset_class: string;
  price: number | null; // underlying spot price
  eligible: boolean;
  readings: Record<SignalType, Reading | null>;
}

export interface Combination {
  evaluated_at: string;
  tracked_item: string;
  market_question: string;
  combination: string;
  direction: Direction | null;
  blended_confidence: number;
  edge: number;
  fired: 0 | 1;
  reason: string; // fired | disagreement | priced_in | not_price_market | ...
}

export interface Trade {
  created_at: string;
  tracked_item: string;
  market_question: string; // what we're betting on (e.g. "Will gold close above $4397?")
  combination: string;
  direction: Direction;
  side: Side;
  amount_usd: number;
  edge: number;
  market_price: number;
  entry_price: number | null; // actual fill price of the side bought
  status: string;
  reasoning: string;
  pnl: number; // realized once resolved, else unrealized (marked to current price)
  pnl_pct: number;
  resolved: boolean;
  outcome: string | null; // how it closed: take_profit | stop_loss | win | loss (null if open)
  target: string | null; // the price we're betting on, e.g. "≥ $4,397.99" (side-aware)
  entry_side_price: number; // price paid for the side we hold
  current_side_price: number | null; // current mark for that side
  shares: number;
  fee: number;
}

export type Calibration = Record<
  string,
  { total: number; wins: number; accuracy: number }
>;

// Where the agent makes money: grouped by tracked item / market horizon (daily|weekly|monthly).
export interface PerfRow {
  k: string; // group key, e.g. "btc", "monthly", "silver · monthly"
  trades: number;
  resolved: number;
  wins: number; // profitable closes (take-profit or resolution)
  pnl: number; // realized PnL of the group
  open_exposure: number;
}
export interface Performance {
  by_item: PerfRow[];
  by_horizon: PerfRow[];
  by_item_horizon: PerfRow[];
  buckets: Calibration; // (item|horizon) calibration buckets feeding edge evaluation
  bucket_min_samples: number;
  bucket_accuracy_floor: number;
}

export interface Risk {
  bankroll: number;
  open_exposure: number;
  available: number;
  max_exposure: number;
  max_group_exposure: number;
  max_bet: number;
  per_item: { item: string; asset_class: string; exposure: number; open: number }[];
  by_group: Record<string, number>;
}

async function get<T>(url: string): Promise<T> {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url} -> ${r.status}`);
  return (await r.json()) as T;
}

export const getConfig = () => get<Config>("/api/config");
export const getPortfolio = () => get<Portfolio>("/api/portfolio");
export const getSeries = (w: Window) => get<Series>(`/api/series?window=${w}`);
export const getHealth = () => get<Health[]>("/api/health");
export const getItems = () => get<Item[]>("/api/items");
export const getCombinations = (limit = 60, fired?: boolean, sort: "recent" | "edge" = "recent") =>
  get<Combination[]>(
    `/api/combinations?limit=${limit}&sort=${sort}${fired === undefined ? "" : `&fired=${fired ? 1 : 0}`}`
  );
export const getTrades = (limit = 40) => get<Trade[]>(`/api/trades?limit=${limit}`);
export const getCalibration = () => get<Calibration>("/api/calibration");
export const getPerformance = () => get<Performance>("/api/performance");
export const getRisk = () => get<Risk>("/api/risk");
export const setLlmProvider = (provider: "claude" | "gemini") =>
  fetch("/api/config/llm_provider", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ provider }),
  }).then((r) => {
    if (!r.ok) throw new Error(`setLlmProvider -> ${r.status}`);
    return r.json() as Promise<{ success: boolean; provider: string }>;
  });

export const getRunState = () =>
  get<{ state: RunState; daemons_running: boolean }>("/api/run_state");
export const setRunState = (state: RunState) =>
  fetch("/api/run_state", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ state }),
  }).then((r) => {
    if (!r.ok) throw new Error(`setRunState -> ${r.status}`);
    return r.json() as Promise<{ success: boolean; state: RunState }>;
  });

