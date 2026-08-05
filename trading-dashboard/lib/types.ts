export interface OptionsJournalEntry {
  action: 'options_buy' | 'options_exit'
  symbol: string
  option_id: string
  qty: number
  price?: number
  dte?: number
  type?: 'call' | 'put'
  strike?: number
  reason: string
  timestamp: string
  entry?: number
  exit?: number
  pnl_usd?: number
  pnl_pct?: number
}

export interface OptionsLedgerEntry {
  symbol: string
  realized_pl: number
  realized_pct: number
  entry_price: number
  exit_price: number
  contracts: number
  setup: string
  timestamp: string
}

export interface StockLedgerEntry {
  symbol: string
  outcome: 'stop' | 'target' | 'manual'
  realized_pl: number
  realized_pct: number
  timestamp: string
}

// Row in the central ledger (state/ledger.jsonl) — one entry per closed trade,
// written by both daemons. Backfilled historical rows omit the richer fields.
export interface CentralLedgerEntry {
  ts: string
  daemon: 'options_morning' | 'morning_scalp'
  signal_id?: string | null
  symbol: string
  qty: number
  entry_price: number
  exit_price: number
  realized_pl: number
  realized_pct: number
  setup: string
  risk_at_entry_usd?: number
  r_multiple?: number
  spread_at_entry_pct?: number
  mae_pct?: number
  mfe_pct?: number
  time_in_trade_sec?: number
  lesson_category?: string
  gate_version?: number
  backfilled?: boolean
}

export interface RuleScoreboardEntry {
  ruleId: string
  status: 'active' | 'shadow' | 'retired' | 'unknown'
  lessonCategory?: string
  triggers: number
  saves: number
  falseBlocks: number
  netSavedUsd: number
  evaluated: number
}

export interface NavBaseline {
  date: string
  baseline: number
}

export interface DaemonControl {
  halted?: boolean
  reason?: string
  timestamp?: string
}

export interface Trade {
  id: string
  type: 'options' | 'stock'
  symbol: string
  optionType?: 'call' | 'put'
  strike?: number
  qty: number
  entryPrice?: number
  exitPrice?: number
  realizedPL: number
  realizedPct: number
  entryReason?: string
  exitReason?: string
  entryTimestamp: string
  exitTimestamp: string
  holdDuration?: string
  outcome: 'win' | 'loss'
  setup?: string
  rMultiple?: number
  spreadAtEntryPct?: number
  maePct?: number
  mfePct?: number
  lessonCategory?: string
  signalId?: string | null
}

export interface NavPoint {
  date: string
  balance: number
  label?: string
}

export interface DashboardData {
  optionsJournal: OptionsJournalEntry[]
  optionsLedger: OptionsLedgerEntry[]
  stocksLedger: StockLedgerEntry[]
  centralLedger: CentralLedgerEntry[]
  optionsNav: NavBaseline | null
  stocksNav: NavBaseline | null
}

export interface StrategyControl {
  name: string
  halted: boolean
  live: boolean
}

export interface StatusData {
  halted?: boolean
  halt_reason?: string
  live?: boolean
  losses_acknowledged?: boolean
  rules_degraded?: boolean
  strategies?: Record<string, StrategyControl>
}
