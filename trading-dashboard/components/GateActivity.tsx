'use client'

import { useState } from 'react'
import { Shield, XCircle, CheckCircle2, Clock, Eye, TrendingUp, TrendingDown, AlertTriangle, ChevronDown, ChevronRight } from 'lucide-react'
import clsx from 'clsx'

interface BlockEntry {
  ts: string
  signal_id: string
  daemon: string
  rule_id: string
  rule_status: 'active' | 'shadow'
  signal: {
    symbol: string
    side: string
    rsi?: number
    spread_pct?: number
    minutes_since_open: number
    notional_usd: number
    qty: number
    bid: number
    ask: number
  }
}

interface CFEntry {
  signal_id: string
  rule_id: string
  sim_entry: number
  sim_exit: number
  sim_exit_reason: 'tp' | 'stop' | 'time' | 'eod'
  sim_pnl_usd: number
  resolved_at: string
  assumptions: string
}

interface Rule {
  id: string
  lesson_category: string
  status: 'active' | 'shadow' | 'retired'
  rationale: string
  shadow_until?: string
  applies_to: string[]
  condition: Record<string, unknown>
}

interface GateActivityProps {
  blocks: BlockEntry[]
  counterfactuals: CFEntry[]
  rules: Rule[]
}

type Tab = 'blocks' | 'counterfactuals' | 'rules'

export default function GateActivity({ blocks = [], counterfactuals = [], rules = [] }: GateActivityProps) {
  const [tab, setTab] = useState<Tab>('blocks')

  const todayStr = new Date().toISOString().split('T')[0]
  const blocksToday = (blocks || []).filter(b => b.ts && b.ts.startsWith(todayStr))
  const activeBlocks = (blocks || []).filter(b => b.rule_status === 'active')
  const shadowHits = (blocks || []).filter(b => b.rule_status === 'shadow')

  const savedCFs = (counterfactuals || []).filter(c => c.sim_pnl_usd < 0)
  const costCFs = (counterfactuals || []).filter(c => c.sim_pnl_usd >= 0)
  const totalSaved = savedCFs.reduce((s, c) => s + Math.abs(c.sim_pnl_usd), 0)
  const totalCost = costCFs.reduce((s, c) => s + c.sim_pnl_usd, 0)

  return (
    <div className="rounded-xl border border-slate-800/80 bg-slate-900/40 backdrop-blur-md overflow-hidden">
      {/* Header */}
      <div className="px-6 py-4 border-b border-slate-800/80 flex items-center gap-3 flex-wrap">
        <div className="flex items-center gap-2">
          <Shield className="w-4 h-4 text-indigo-400" />
          <span className="text-white font-semibold text-lg">Gate Activity</span>
        </div>
        <div className="flex gap-2 flex-wrap">
          <Chip label={`${blocksToday.length} blocks today`} color="amber" />
          {counterfactuals.length > 0 && (
            <Chip
              label={`$${totalSaved.toFixed(2)} saved · $${totalCost.toFixed(2)} cost`}
              color={totalSaved >= totalCost ? 'emerald' : 'red'}
            />
          )}
        </div>

        {/* Tabs */}
        <div className="ml-auto flex gap-1 bg-slate-800/60 p-1 rounded-lg border border-slate-700/50">
          {(['blocks', 'counterfactuals', 'rules'] as Tab[]).map(t => (
            <button
              key={t}
              onClick={() => setTab(t)}
              className={clsx(
                'px-3 py-1 rounded-md text-xs font-medium transition-all capitalize',
                tab === t
                  ? 'bg-indigo-600 text-white'
                  : 'text-slate-400 hover:text-white hover:bg-slate-700/50'
              )}
            >
              {t === 'blocks'
                ? `Blocks (${blocks.length})`
                : t === 'counterfactuals'
                ? `Counterfactuals (${counterfactuals.length})`
                : `Rules (${rules.length})`}
            </button>
          ))}
        </div>
      </div>

      {/* Content */}
      <div className="divide-y divide-slate-800/60">
        {tab === 'blocks' && <BlocksTab blocks={blocks} />}
        {tab === 'counterfactuals' && <CounterfactualsTab cfs={counterfactuals} />}
        {tab === 'rules' && <RulesTab rules={rules} />}
      </div>
    </div>
  )
}

function BlocksTab({ blocks }: { blocks: BlockEntry[] }) {
  const [expanded, setExpanded] = useState<string | null>(null)

  if (blocks.length === 0) {
    return (
      <div className="px-6 py-12 text-center space-y-2">
        <Shield className="w-8 h-8 text-indigo-400/40 mx-auto" />
        <p className="text-slate-400 text-sm font-medium">Gate is armed. No signals blocked yet.</p>
        <p className="text-slate-600 text-xs">Every signal passes the governor and rules engine before reaching the broker.</p>
      </div>
    )
  }

  return (
    <>
      {blocks.map((block, i) => {
        const id = `${block.signal_id}-${i}`
        const isExpanded = expanded === id
        const isActive = block.rule_status === 'active'
        const side = block.signal.side
        const isCall = side === 'buy_call'
        const isPut = side === 'buy_put'

        return (
          <div
            key={id}
            className="group cursor-pointer hover:bg-slate-800/25 transition-colors"
            onClick={() => setExpanded(isExpanded ? null : id)}
          >
            <div className="flex items-center gap-4 px-6 py-3">
              <div className="text-slate-600 group-hover:text-slate-400 shrink-0">
                {isExpanded ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
              </div>

              {/* Status dot */}
              <div className="shrink-0">
                {isActive ? (
                  <XCircle className="w-4 h-4 text-red-400" />
                ) : (
                  <Eye className="w-4 h-4 text-indigo-400" />
                )}
              </div>

              {/* Symbol + side */}
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-2">
                  <span className="text-white font-semibold text-sm">{block.signal.symbol}</span>
                  {isCall && <span className="text-xs bg-emerald-900/40 text-emerald-400 px-1.5 py-0.5 rounded">CALL</span>}
                  {isPut && <span className="text-xs bg-red-900/40 text-red-400 px-1.5 py-0.5 rounded">PUT</span>}
                  {side === 'buy_shares' && <span className="text-xs bg-violet-900/40 text-violet-400 px-1.5 py-0.5 rounded">SHARES</span>}
                </div>
                <div className="text-indigo-400/60 text-xs mt-0.5">
                  {block.ts.replace('T', ' ').slice(0, 16)}
                </div>
              </div>

              {/* Rule */}
              <div className="text-right shrink-0">
                <div className={clsx(
                  'text-xs font-mono px-2 py-0.5 rounded border',
                  isActive
                    ? 'bg-red-950/40 text-red-300 border-red-800/50'
                    : 'bg-indigo-950/40 text-indigo-300 border-indigo-800/50'
                )}>
                  {block.rule_id}
                </div>
                <div className="text-xs text-slate-500 mt-0.5">
                  {isActive ? 'BLOCKED' : 'shadow hit'}
                </div>
              </div>

              {/* Signal stats */}
              <div className="hidden md:flex gap-4 text-xs text-slate-500 shrink-0">
                {block.signal.rsi != null && (
                  <span>RSI <span className="text-slate-300">{block.signal.rsi.toFixed(1)}</span></span>
                )}
                <span>spread <span className="text-slate-300">{((block.signal.spread_pct ?? 0) * 100).toFixed(1)}%</span></span>
                <span>notional <span className="text-slate-300">${block.signal.notional_usd.toFixed(0)}</span></span>
              </div>
            </div>

            {isExpanded && (
              <div className="px-6 pb-3 pl-16 flex flex-wrap gap-6 border-t border-slate-800/40 pt-3">
                <DetailStat label="Daemon" value={block.daemon} />
                <DetailStat label="Qty" value={String(block.signal.qty)} />
                <DetailStat label="Bid" value={`$${block.signal.bid?.toFixed(2) ?? '—'}`} />
                <DetailStat label="Ask" value={`$${block.signal.ask?.toFixed(2) ?? '—'}`} />
                {block.signal.minutes_since_open != null && (
                  <DetailStat label="Mins since open" value={`${block.signal.minutes_since_open.toFixed(0)}m`} />
                )}
                {block.signal.rsi != null && (
                  <DetailStat label="RSI" value={block.signal.rsi.toFixed(1)} />
                )}
              </div>
            )}
          </div>
        )
      })}
    </>
  )
}

function CounterfactualsTab({ cfs }: { cfs: CFEntry[] }) {
  if (cfs.length === 0) {
    return (
      <div className="px-6 py-12 text-center space-y-2">
        <Clock className="w-8 h-8 text-slate-600 mx-auto" />
        <p className="text-slate-400 text-sm font-medium">No resolved counterfactuals yet.</p>
        <p className="text-slate-600 text-xs">When active rules block a signal, it gets tracked here to measure if the block was correct.</p>
      </div>
    )
  }

  const savedTotal = cfs.filter(c => c.sim_pnl_usd < 0).reduce((s, c) => s + Math.abs(c.sim_pnl_usd), 0)
  const costTotal = cfs.filter(c => c.sim_pnl_usd >= 0).reduce((s, c) => s + c.sim_pnl_usd, 0)

  return (
    <>
      {/* Summary bar */}
      <div className="px-6 py-3 bg-slate-800/30 flex gap-6 text-sm border-b border-slate-800/60">
        <div>
          <span className="text-slate-500 text-xs">Blocks that saved capital</span>
          <div className="text-emerald-400 font-semibold">${savedTotal.toFixed(2)}</div>
        </div>
        <div>
          <span className="text-slate-500 text-xs">Blocks that cost opportunity</span>
          <div className="text-amber-400 font-semibold">${costTotal.toFixed(2)}</div>
        </div>
        <div>
          <span className="text-slate-500 text-xs">Net gate value</span>
          <div className={clsx('font-semibold', savedTotal - costTotal >= 0 ? 'text-emerald-400' : 'text-red-400')}>
            {savedTotal - costTotal >= 0 ? '+' : ''}${(savedTotal - costTotal).toFixed(2)}
          </div>
        </div>
      </div>

      {cfs.map((cf, i) => {
        const isWouldWin = cf.sim_pnl_usd >= 0
        const exitIcon = {
          tp: <TrendingUp className="w-4 h-4 text-emerald-400" />,
          stop: <TrendingDown className="w-4 h-4 text-red-400" />,
          time: <Clock className="w-4 h-4 text-slate-400" />,
          eod: <Clock className="w-4 h-4 text-slate-400" />,
        }[cf.sim_exit_reason]

        return (
          <div key={i} className="flex items-center gap-4 px-6 py-3 hover:bg-slate-800/20">
            <div className="shrink-0">{exitIcon}</div>

            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2">
                <span className="text-white font-mono text-xs text-slate-300">{cf.rule_id}</span>
                <span className="text-xs text-slate-500">→ would have {cf.sim_exit_reason === 'tp' ? 'hit TP' : cf.sim_exit_reason === 'stop' ? 'hit SL' : 'timed out'}</span>
              </div>
              <div className="text-indigo-400/60 text-xs mt-0.5">
                {cf.resolved_at.replace('T', ' ').slice(0, 16)}
              </div>
            </div>

            <div className="text-right shrink-0">
              <div className={clsx('font-semibold text-sm', isWouldWin ? 'text-amber-400' : 'text-emerald-400')}>
                {isWouldWin ? '+' : ''}${cf.sim_pnl_usd.toFixed(2)}
              </div>
              <div className={clsx('text-xs', isWouldWin ? 'text-amber-600' : 'text-emerald-600')}>
                {isWouldWin ? 'opportunity cost' : 'loss avoided'}
              </div>
            </div>
          </div>
        )
      })}
    </>
  )
}

function RulesTab({ rules }: { rules: Rule[] }) {
  const [expanded, setExpanded] = useState<string | null>(null)

  if (rules.length === 0) {
    return (
      <div className="px-6 py-12 text-center text-slate-500 text-sm">
        No rules loaded. Add rules to <span className="font-mono text-slate-400">state/rules.json</span>.
      </div>
    )
  }

  return (
    <>
      {rules.map(rule => {
        const isExpanded = expanded === rule.id
        return (
          <div
            key={rule.id}
            className="group cursor-pointer hover:bg-slate-800/20 transition-colors"
            onClick={() => setExpanded(isExpanded ? null : rule.id)}
          >
            <div className="flex items-center gap-4 px-6 py-3">
              <div className="text-slate-600 group-hover:text-slate-400 shrink-0">
                {isExpanded ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
              </div>
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="font-mono text-sm text-white">{rule.id}</span>
                  <RuleStatusBadge status={rule.status} />
                  <span className="text-xs text-slate-500 bg-slate-800/60 px-1.5 py-0.5 rounded">
                    {rule.lesson_category}
                  </span>
                </div>
                <p className="text-slate-400 text-xs mt-0.5 truncate max-w-xl">{rule.rationale}</p>
              </div>
              <div className="hidden md:flex gap-1 shrink-0">
                {rule.applies_to.map(d => (
                  <span key={d} className="text-xs text-slate-500 bg-slate-800/40 px-1.5 py-0.5 rounded">
                    {d === 'options_morning' ? 'options' : 'scalp'}
                  </span>
                ))}
              </div>
            </div>

            {isExpanded && (
              <div className="px-6 pb-4 pl-14 space-y-2 border-t border-slate-800/40 pt-3">
                <div className="rounded-lg bg-slate-800/40 border border-slate-700/40 p-3">
                  <div className="text-slate-500 text-xs font-semibold mb-1">Condition</div>
                  <pre className="text-slate-300 text-xs overflow-x-auto">
                    {JSON.stringify(rule.condition, null, 2)}
                  </pre>
                </div>
                {rule.shadow_until && (
                  <div className="flex items-center gap-1.5 text-xs text-indigo-400">
                    <Clock className="w-3 h-3" />
                    Shadow monitoring until {rule.shadow_until} — will promote to active if win rate validates
                  </div>
                )}
              </div>
            )}
          </div>
        )
      })}
    </>
  )
}

function RuleStatusBadge({ status }: { status: 'active' | 'shadow' | 'retired' }) {
  return (
    <span className={clsx(
      'text-xs px-2 py-0.5 rounded-full font-semibold border',
      status === 'active'
        ? 'bg-emerald-900/50 text-emerald-300 border-emerald-800/50'
        : status === 'shadow'
        ? 'bg-indigo-900/50 text-indigo-300 border-indigo-800/50'
        : 'bg-slate-800/50 text-slate-500 border-slate-700/50'
    )}>
      {status}
    </span>
  )
}

function Chip({ label, color }: { label: string; color: 'amber' | 'emerald' | 'red' | 'indigo' }) {
  const cls = {
    amber: 'bg-amber-950/40 text-amber-300 border-amber-800/50',
    emerald: 'bg-emerald-950/40 text-emerald-300 border-emerald-800/50',
    red: 'bg-red-950/40 text-red-300 border-red-800/50',
    indigo: 'bg-indigo-950/40 text-indigo-300 border-indigo-800/50',
  }[color]
  return <span className={`text-xs px-2 py-0.5 rounded-full border font-medium ${cls}`}>{label}</span>
}

function DetailStat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-slate-600 text-xs">{label}</div>
      <div className="text-slate-300 text-xs font-medium">{value}</div>
    </div>
  )
}
