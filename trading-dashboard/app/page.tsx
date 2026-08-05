'use client'

import { useEffect, useState, useCallback } from 'react'
import { RefreshCw } from 'lucide-react'
import KPIPanel from '@/components/KPIPanel'
import PerformanceChart from '@/components/PerformanceChart'
import TradesTable from '@/components/TradesTable'
import StatusBar from '@/components/StatusBar'
import FilterToggle, { type FilterMode } from '@/components/FilterToggle'
import RiskGovernorPanel from '@/components/RiskGovernorPanel'
import GateActivity from '@/components/GateActivity'
import RuleScoreboard from '@/components/RuleScoreboard'
import UniverseGenerator from '@/components/UniverseGenerator'
import type {
  Trade,
  NavPoint,
  DashboardData,
  StatusData,
  OptionsJournalEntry,
  StockLedgerEntry,
  NavBaseline,
  RuleScoreboardEntry,
} from '@/lib/types'

interface GateData {
  blocks: Record<string, unknown>[]
  counterfactuals: Record<string, unknown>[]
  pendingCount: number
  rules: Record<string, unknown>[]
  rulesVersion: number
  rulesUpdatedAt: string | null
  dayTrades: number
  dailyPnl: number
  weeklyPnl: number
  scoreboard: RuleScoreboardEntry[]
  universeScores?: any
}

function buildTrades(data: DashboardData): Trade[] {
  // The central ledger is the source of truth: one row per closed trade, no
  // option_id pairing (which collapsed repeat round trips on the same contract).
  // Journal buys only enrich rows with option metadata (type/strike/entry reason).
  const buysBySymbol: Record<string, OptionsJournalEntry[]> = {}
  for (const entry of data.optionsJournal) {
    if (entry.action === 'options_buy') {
      ;(buysBySymbol[entry.symbol] ??= []).push(entry)
    }
  }

  const centralTrades: Trade[] = data.centralLedger.map((e, i) => {
    const isOptions = e.daemon === 'options_morning'
    const exitMs = new Date(e.ts).getTime()

    // Latest journal buy for this symbol at or before the exit
    let buy: OptionsJournalEntry | undefined
    if (isOptions) {
      for (const b of buysBySymbol[e.symbol] ?? []) {
        if (new Date(b.timestamp).getTime() <= exitMs) buy = b
      }
    }

    const holdMins = e.time_in_trade_sec != null ? Math.round(e.time_in_trade_sec / 60) : undefined
    const entryTimestamp =
      e.time_in_trade_sec != null
        ? new Date(exitMs - e.time_in_trade_sec * 1000).toISOString()
        : buy?.timestamp ?? e.ts

    return {
      id: `central-${i}-${e.ts}`,
      type: isOptions ? ('options' as const) : ('stock' as const),
      symbol: e.symbol,
      optionType: buy?.type,
      strike: buy?.strike,
      qty: e.qty,
      entryPrice: e.entry_price,
      exitPrice: e.exit_price,
      realizedPL: e.realized_pl,
      realizedPct: e.realized_pct,
      entryReason: buy?.reason,
      exitReason: e.setup,
      entryTimestamp,
      exitTimestamp: e.ts,
      holdDuration: holdMins != null && holdMins > 0 ? `${holdMins}m` : undefined,
      outcome: e.realized_pl >= 0 ? ('win' as const) : ('loss' as const),
      setup: e.setup,
      rMultiple: e.r_multiple,
      spreadAtEntryPct: e.spread_at_entry_pct,
      maePct: e.mae_pct,
      mfePct: e.mfe_pct,
      lessonCategory: e.lesson_category,
      signalId: e.signal_id,
    }
  })

  const stockTrades: Trade[] = data.stocksLedger.map(
    (entry: StockLedgerEntry, i: number) => ({
      id: `stock-${i}-${entry.timestamp}`,
      type: 'stock' as const,
      symbol: entry.symbol,
      qty: 1,
      realizedPL: entry.realized_pl,
      realizedPct: entry.realized_pct,
      entryTimestamp: entry.timestamp,
      exitTimestamp: entry.timestamp,
      outcome: entry.realized_pl >= 0 ? ('win' as const) : ('loss' as const),
      setup: entry.outcome,
    })
  )

  return [...centralTrades, ...stockTrades].sort(
    (a, b) => new Date(a.exitTimestamp).getTime() - new Date(b.exitTimestamp).getTime()
  )
}

function buildNavHistory(data: DashboardData): NavPoint[] {
  const allEntries = [
    ...data.optionsLedger.map(e => ({ realized_pl: e.realized_pl, timestamp: e.timestamp })),
    ...data.stocksLedger.map(e => ({ realized_pl: e.realized_pl, timestamp: e.timestamp })),
  ].sort((a, b) => new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime())

  const optionsBaseline = (data.optionsNav as NavBaseline | null)?.baseline ?? 0
  const stocksBaseline = (data.stocksNav as NavBaseline | null)?.baseline ?? 0
  const combinedBaseline = optionsBaseline + stocksBaseline
  const totalLedgerPL = allEntries.reduce((sum, e) => sum + e.realized_pl, 0)
  const impliedStart = Math.round((combinedBaseline - totalLedgerPL) * 100) / 100

  let balance = impliedStart
  const points: NavPoint[] = [
    {
      date: allEntries[0]?.timestamp.split('T')[0] ?? '2026-06-19',
      balance: impliedStart,
      label: 'Start',
    },
  ]

  for (const entry of allEntries) {
    balance = Math.round((balance + entry.realized_pl) * 100) / 100
    points.push({ date: entry.timestamp.split('T')[0], balance })
  }

  return points
}

export default function Dashboard() {
  const [trades, setTrades] = useState<Trade[]>([])
  const [navHistory, setNavHistory] = useState<NavPoint[]>([])
  const [status, setStatus] = useState<StatusData | null>(null)
  const [gateData, setGateData] = useState<GateData | null>(null)
  const [universeScores, setUniverseScores] = useState<{ updated_at: string | null; scores: any[] } | null>(null)
  const [filter, setFilter] = useState<FilterMode>('combined')
  const [loading, setLoading] = useState(true)
  const [lastUpdated, setLastUpdated] = useState<string>('')
  const [refreshing, setRefreshing] = useState(false)
  const [baselineNAV, setBaselineNAV] = useState(0)

  const fetchData = useCallback(async () => {
    setRefreshing(true)
    try {
      const [dataRes, statusRes, gateRes] = await Promise.all([
        fetch('/api/data', { cache: 'no-store' }),
        fetch('/api/status', { cache: 'no-store' }),
        fetch('/api/gate', { cache: 'no-store' }),
      ])
      const data: DashboardData = await dataRes.json()
      const statusData: StatusData = await statusRes.json()
      const gate: GateData = await gateRes.json()

      const optionsBaseline = (data.optionsNav as NavBaseline | null)?.baseline ?? 0
      const stocksBaseline = (data.stocksNav as NavBaseline | null)?.baseline ?? 0
      const optionsBaselineDate = (data.optionsNav as NavBaseline | null)?.date ?? '9999-01-01'
      const stocksBaselineDate = (data.stocksNav as NavBaseline | null)?.date ?? '9999-01-01'

      const optionsPostPL = data.optionsLedger
        .filter(e => e.timestamp.split('T')[0] > optionsBaselineDate)
        .reduce((s, e) => s + e.realized_pl, 0)
      const stocksPostPL = data.stocksLedger
        .filter(e => e.timestamp.split('T')[0] > stocksBaselineDate)
        .reduce((s, e) => s + e.realized_pl, 0)

      const nav = Math.round((optionsBaseline + optionsPostPL + stocksBaseline + stocksPostPL) * 100) / 100
      setBaselineNAV(nav)
      setTrades(buildTrades(data))
      setNavHistory(buildNavHistory(data))
      setStatus(statusData)
      setGateData(gate)
      setUniverseScores(gate.universeScores ?? null)
      setLastUpdated(new Date().toLocaleTimeString())
    } catch (err) {
      console.error('Failed to fetch dashboard data:', err)
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }, [])

  const handleToggleHalt = useCallback(async (strategy: string, currentHalted: boolean) => {
    try {
      const res = await fetch('/api/status', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ strategy, field: 'halted', value: !currentHalted })
      })
      if (res.ok) {
        fetchData()
      }
    } catch (err) {
      console.error('Failed to toggle halt state:', err)
    }
  }, [fetchData])

  const handleToggleLive = useCallback(async (strategy: string, currentLive: boolean) => {
    try {
      const res = await fetch('/api/status', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ strategy, field: 'live', value: !currentLive })
      })
      if (res.ok) {
        fetchData()
      }
    } catch (err) {
      console.error('Failed to toggle live state:', err)
    }
  }, [fetchData])

  useEffect(() => {
    fetchData()
    const interval = setInterval(fetchData, 30_000)
    return () => clearInterval(interval)
  }, [fetchData])

  const filteredTrades = trades.filter(t => {
    if (filter === 'options') return t.type === 'options'
    if (filter === 'stocks') return t.type === 'stock'
    return true
  })

  const optionsTrades = trades.filter(t => t.type === 'options')
  const stockTrades = trades.filter(t => t.type === 'stock')
  const wins = filteredTrades.filter(t => t.outcome === 'win')
  const losses = filteredTrades.filter(t => t.outcome === 'loss')
  const totalPL = filteredTrades.reduce((s, t) => s + t.realizedPL, 0)
  const allPL = trades.reduce((s, t) => s + t.realizedPL, 0)
  const currentNAV = baselineNAV > 0 ? baselineNAV : allPL
  const totalPLPct = currentNAV > 0 ? (totalPL / currentNAV) * 100 : 0
  const winRate = filteredTrades.length > 0 ? (wins.length / filteredTrades.length) * 100 : 0

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <div className="text-center space-y-3">
          <div className="w-10 h-10 border-2 border-indigo-500 border-t-transparent rounded-full animate-spin mx-auto" />
          <p className="text-slate-400 text-sm">Loading trading data...</p>
        </div>
      </div>
    )
  }

  return (
    <main className="min-h-screen p-4 md:p-6 lg:p-8">
      <div className="max-w-7xl mx-auto space-y-5">

        {/* Header */}
        <div className="flex items-start justify-between gap-4 flex-wrap">
          <div>
            <h1 className="text-2xl font-bold text-white tracking-tight">
              Trading Agent Dashboard
            </h1>
            <p className="text-slate-400 text-sm mt-0.5">
              Options + Stock Scalp · Pre-trade gate active
            </p>
          </div>
          <div className="flex items-center gap-3">
            {lastUpdated && (
              <span className="text-xs text-slate-500">Updated {lastUpdated}</span>
            )}
            <button
              onClick={fetchData}
              disabled={refreshing}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800/60 border border-slate-700/50 text-slate-400 hover:text-white text-sm transition-colors disabled:opacity-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? 'animate-spin' : ''}`} />
              Refresh
            </button>
          </div>
        </div>

        {/* Filter toggle */}
        <FilterToggle value={filter} onChange={setFilter} />

        {/* Daemon kill-switch status */}
        <StatusBar status={status} onToggleHalt={handleToggleHalt} onToggleLive={handleToggleLive} />

        {/* Dynamic Universe Scanner Pipeline */}
        <UniverseGenerator data={universeScores} />

        {/* Risk Governor Panel */}
        {gateData && (
          <RiskGovernorPanel
            nav={currentNAV}
            dailyPnl={gateData.dailyPnl}
            weeklyPnl={gateData.weeklyPnl}
            dayTrades={gateData.dayTrades}
            rules={gateData.rules as unknown as Parameters<typeof RiskGovernorPanel>[0]['rules']}
            pendingCFs={gateData.pendingCount}
          />
        )}

        {/* KPI cards */}
        <KPIPanel
          nav={currentNAV}
          startCapital={currentNAV - allPL}
          totalPL={totalPL}
          totalPLPct={totalPLPct}
          winRate={winRate}
          wins={wins.length}
          losses={losses.length}
          totalTrades={filteredTrades.length}
          optionsTrades={optionsTrades.length}
          stockTrades={stockTrades.length}
          filter={filter}
        />

        {/* Gate Activity */}
        {gateData && (
          <GateActivity
            blocks={gateData.blocks as unknown as Parameters<typeof GateActivity>[0]['blocks']}
            counterfactuals={gateData.counterfactuals as unknown as Parameters<typeof GateActivity>[0]['counterfactuals']}
            rules={gateData.rules as unknown as Parameters<typeof GateActivity>[0]['rules']}
          />
        )}

        {/* Rule Scoreboard */}
        {gateData && <RuleScoreboard entries={gateData.scoreboard ?? []} />}

        {/* Performance chart */}
        <PerformanceChart data={navHistory} />

        {/* Trades list */}
        <TradesTable trades={filteredTrades} />
      </div>
    </main>
  )
}
