'use client'

import { useState } from 'react'
import { ChevronDown, ChevronRight, Clock, Zap, Lightbulb, Trophy, AlertCircle } from 'lucide-react'
import clsx from 'clsx'
import type { Trade } from '@/lib/types'
import { getLessonLearned, getWinSummary } from '@/lib/lessons'

interface TradesTableProps {
  trades: Trade[]
}

export default function TradesTable({ trades }: TradesTableProps) {
  const [expanded, setExpanded] = useState<string | null>(null)
  const sorted = [...trades].sort(
    (a, b) => new Date(b.exitTimestamp).getTime() - new Date(a.exitTimestamp).getTime()
  )

  return (
    <div className="rounded-xl border border-slate-800/80 bg-slate-900/40 backdrop-blur-md overflow-hidden">
      <div className="px-6 py-4 border-b border-slate-800/80 flex items-center justify-between">
        <div>
          <h2 className="text-white font-semibold text-lg">Completed Trades</h2>
          <p className="text-slate-400 text-sm">{trades.length} closed positions</p>
        </div>
        <div className="flex gap-3 text-xs text-slate-500">
          <span className="flex items-center gap-1.5">
            <span className="text-base">🏆</span> Win (TP Hit)
          </span>
          <span className="flex items-center gap-1.5">
            <span className="text-base">💡</span> Lesson Learned
          </span>
        </div>
      </div>

      <div className="divide-y divide-slate-800/60">
        {sorted.length === 0 && (
          <div className="px-6 py-16 text-center text-slate-500">No trades to display</div>
        )}
        {sorted.map(trade => (
          <TradeRow
            key={trade.id}
            trade={trade}
            expanded={expanded === trade.id}
            onToggle={() => setExpanded(expanded === trade.id ? null : trade.id)}
          />
        ))}
      </div>
    </div>
  )
}

function TradeRow({
  trade,
  expanded,
  onToggle,
}: {
  trade: Trade
  expanded: boolean
  onToggle: () => void
}) {
  const isWin = trade.outcome === 'win'
  const lesson = isWin ? null : getLessonLearned(trade)
  const winSummary = isWin ? getWinSummary(trade) : null

  return (
    <div
      className={clsx(
        'group cursor-pointer transition-colors duration-150',
        expanded ? 'bg-slate-800/50' : 'hover:bg-slate-800/25'
      )}
      onClick={onToggle}
    >
      {/* Main row */}
      <div className="flex items-center gap-4 px-6 py-4">
        <div className="text-slate-600 group-hover:text-slate-400 transition-colors shrink-0">
          {expanded ? <ChevronDown className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
        </div>

        {/* Type badge */}
        <span
          className={clsx(
            'text-xs px-2 py-0.5 rounded-full font-semibold shrink-0',
            trade.type === 'options'
              ? 'bg-indigo-900/60 text-indigo-300 border border-indigo-800/50'
              : 'bg-violet-900/60 text-violet-300 border border-violet-800/50'
          )}
        >
          {trade.type === 'options' ? 'OPT' : 'STK'}
        </span>

        {/* Symbol + details */}
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="font-semibold text-white text-sm">{trade.symbol}</span>
            {trade.optionType && (
              <span
                className={clsx(
                  'text-xs px-1.5 py-0.5 rounded font-medium',
                  trade.optionType === 'call'
                    ? 'bg-emerald-900/40 text-emerald-400'
                    : 'bg-red-900/40 text-red-400'
                )}
              >
                {trade.optionType.toUpperCase()}
              </span>
            )}
            {trade.strike && (
              <span className="text-slate-400 text-xs">${trade.strike} strike</span>
            )}
            {trade.qty > 1 && <span className="text-slate-500 text-xs">×{trade.qty}</span>}
          </div>
          <div className="flex items-center gap-3 mt-0.5">
            <span className="text-indigo-400/60 text-xs">
              {trade.exitTimestamp.replace('T', ' ').slice(0, 16)}
            </span>
            {trade.holdDuration && (
              <span className="flex items-center gap-0.5 text-slate-500 text-xs">
                <Clock className="w-3 h-3" /> {trade.holdDuration}
              </span>
            )}
          </div>
        </div>

        {/* Entry → Exit price spread (on hover) */}
        {trade.entryPrice && trade.exitPrice && (
          <div className="hidden md:flex items-center gap-1.5 text-xs text-slate-500 group-hover:text-slate-300 transition-colors shrink-0">
            <span>${trade.entryPrice.toFixed(2)}</span>
            <span>→</span>
            <span className={clsx('font-medium', isWin ? 'text-emerald-400' : 'text-red-400')}>
              ${trade.exitPrice.toFixed(2)}
            </span>
          </div>
        )}

        {/* P&L */}
        <div className="text-right shrink-0">
          <div className={clsx('font-semibold text-sm', isWin ? 'text-emerald-400' : 'text-red-400')}>
            {trade.realizedPL >= 0 ? '+$' : '-$'}
            {Math.abs(trade.realizedPL).toFixed(2)}
          </div>
          <div className={clsx('text-xs', isWin ? 'text-emerald-600' : 'text-red-600')}>
            {trade.realizedPct >= 0 ? '+' : ''}
            {trade.realizedPct.toFixed(2)}%
          </div>
        </div>

        {/* Win / Lesson badge */}
        {isWin ? (
          <div className="flex items-center gap-1.5 text-xs px-2.5 py-1 rounded-full font-semibold shrink-0 bg-emerald-900/40 text-emerald-300 border border-emerald-800/50">
            <span>🏆</span> Win (TP Hit)
          </div>
        ) : (
          <div className="flex items-center gap-1.5 text-xs px-2.5 py-1 rounded-full font-semibold shrink-0 bg-amber-900/40 text-amber-300 border border-amber-800/50">
            <span>💡</span> Lesson Learned
          </div>
        )}
      </div>

      {/* Expanded detail */}
      {expanded && (
        <div className="px-6 pb-5 pl-14 space-y-3 border-t border-slate-800/40 pt-4">
          {/* Price breakdown */}
          {(trade.entryPrice || trade.exitPrice) && (
            <div className="flex flex-wrap gap-6">
              {trade.entryPrice && <Stat label="Entry" value={`$${trade.entryPrice.toFixed(2)}`} />}
              {trade.exitPrice && <Stat label="Exit" value={`$${trade.exitPrice.toFixed(2)}`} />}
              {trade.qty && <Stat label="Contracts" value={String(trade.qty)} />}
              {trade.holdDuration && <Stat label="Hold Time" value={trade.holdDuration} />}
            </div>
          )}

          {/* Execution quality (from central ledger) */}
          {(trade.rMultiple != null ||
            (trade.spreadAtEntryPct ?? 0) > 0 ||
            trade.maePct != null ||
            (trade.lessonCategory && trade.lessonCategory !== 'none')) && (
            <div className="flex flex-wrap gap-6">
              {trade.rMultiple != null && (
                <Stat
                  label="R Multiple"
                  value={`${trade.rMultiple >= 0 ? '+' : ''}${trade.rMultiple.toFixed(2)}R`}
                />
              )}
              {(trade.spreadAtEntryPct ?? 0) > 0 && (
                <Stat
                  label="Spread at Entry"
                  value={`${((trade.spreadAtEntryPct ?? 0) * 100).toFixed(1)}%`}
                />
              )}
              {trade.maePct != null && trade.mfePct != null && (
                <Stat label="MAE / MFE" value={`${trade.maePct.toFixed(1)}% / +${trade.mfePct.toFixed(1)}%`} />
              )}
              {trade.lessonCategory && trade.lessonCategory !== 'none' && (
                <Stat label="Lesson Category" value={trade.lessonCategory.replace(/_/g, ' ')} />
              )}
            </div>
          )}

          {/* Entry signal */}
          {trade.entryReason && (
            <div className="rounded-lg bg-indigo-950/30 border border-indigo-800/30 p-3">
              <div className="flex items-center gap-1.5 text-indigo-300 text-xs font-semibold mb-1.5">
                <Zap className="w-3 h-3" /> Entry Signal
              </div>
              <p className="text-slate-300 text-xs leading-relaxed">{trade.entryReason}</p>
            </div>
          )}

          {/* Exit trigger */}
          {trade.exitReason && (
            <div
              className={clsx(
                'rounded-lg border p-3',
                isWin ? 'bg-emerald-950/30 border-emerald-800/30' : 'bg-red-950/30 border-red-800/30'
              )}
            >
              <div
                className={clsx(
                  'flex items-center gap-1.5 text-xs font-semibold mb-1.5',
                  isWin ? 'text-emerald-300' : 'text-red-300'
                )}
              >
                <AlertCircle className="w-3 h-3" />
                {isWin ? 'Take-Profit Trigger' : 'Stop-Loss Trigger'}
              </div>
              <p className="text-slate-300 text-xs leading-relaxed">{trade.exitReason}</p>
            </div>
          )}

          {/* WIN: success analysis */}
          {isWin && winSummary && (
            <div className="rounded-lg bg-emerald-950/20 border border-emerald-800/20 p-3">
              <div className="flex items-center gap-1.5 text-emerald-400 text-xs font-semibold mb-1.5">
                <Trophy className="w-3 h-3" /> Why It Worked
              </div>
              <p className="text-slate-300 text-xs leading-relaxed">{winSummary}</p>
            </div>
          )}

          {/* LOSS: lesson learned analysis */}
          {!isWin && lesson && (
            <div className="rounded-lg bg-amber-950/25 border border-amber-700/40 p-4 space-y-2.5">
              <div className="flex items-center gap-2">
                <Lightbulb className="w-4 h-4 text-amber-400 shrink-0" />
                <span className="text-amber-300 text-sm font-bold">{lesson.title}</span>
                <RuleBadge rule={lesson.rule} />
              </div>
              <p className="text-slate-300 text-xs leading-relaxed">{lesson.description}</p>
              <div className="pt-1 border-t border-amber-800/30">
                <div className="text-amber-500 text-xs font-semibold mb-1">📌 Recommendation</div>
                <p className="text-slate-300 text-xs leading-relaxed">{lesson.recommendation}</p>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function RuleBadge({ rule }: { rule: string }) {
  const labels: Record<string, { label: string; color: string }> = {
    'A-overbought': { label: 'Rule A · RSI', color: 'bg-red-900/50 text-red-300 border-red-700/50' },
    'A-oversold':   { label: 'Rule A · RSI', color: 'bg-red-900/50 text-red-300 border-red-700/50' },
    'B-midday':     { label: 'Rule B · Timing', color: 'bg-blue-900/50 text-blue-300 border-blue-700/50' },
    'C-spread':     { label: 'Rule C · Spread', color: 'bg-orange-900/50 text-orange-300 border-orange-700/50' },
    'D-low-beta':   { label: 'Rule D · Beta', color: 'bg-violet-900/50 text-violet-300 border-violet-700/50' },
    generic:        { label: 'General', color: 'bg-slate-700/50 text-slate-300 border-slate-600/50' },
  }
  const { label, color } = labels[rule] ?? labels.generic
  return (
    <span className={`ml-auto text-xs px-2 py-0.5 rounded-full border font-medium ${color}`}>
      {label}
    </span>
  )
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-slate-500 text-xs mb-0.5">{label}</div>
      <div className="text-white text-sm font-medium">{value}</div>
    </div>
  )
}
