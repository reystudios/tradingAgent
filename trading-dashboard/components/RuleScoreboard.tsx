'use client'

import { Target, ShieldCheck, ShieldX, Hourglass } from 'lucide-react'
import clsx from 'clsx'
import type { RuleScoreboardEntry } from '@/lib/types'

interface RuleScoreboardProps {
  entries: RuleScoreboardEntry[]
}

export default function RuleScoreboard({ entries }: RuleScoreboardProps) {
  const sorted = [...entries].sort((a, b) => b.netSavedUsd - a.netSavedUsd)
  const totalSaved = entries.reduce((s, e) => s + e.netSavedUsd, 0)
  const totalTriggers = entries.reduce((s, e) => s + e.triggers, 0)

  return (
    <div className="rounded-xl border border-slate-800/80 bg-slate-900/40 backdrop-blur-md overflow-hidden">
      {/* Header */}
      <div className="px-6 py-4 border-b border-slate-800/80 flex items-center gap-3 flex-wrap">
        <div className="flex items-center gap-2">
          <Target className="w-4 h-4 text-indigo-400" />
          <span className="text-white font-semibold text-lg">Rule Scoreboard</span>
        </div>
        <span className="text-slate-500 text-xs">
          {totalTriggers} total triggers · active rules scored vs. counterfactuals, shadow rules vs. realized trades
        </span>
        <span
          className={clsx(
            'ml-auto text-xs px-2.5 py-1 rounded-full border font-semibold',
            totalSaved >= 0
              ? 'bg-emerald-950/40 text-emerald-300 border-emerald-800/50'
              : 'bg-red-950/40 text-red-300 border-red-800/50'
          )}
        >
          Net gate value: {totalSaved >= 0 ? '+' : '-'}${Math.abs(totalSaved).toFixed(2)}
        </span>
      </div>

      {sorted.length === 0 ? (
        <div className="px-6 py-12 text-center space-y-2">
          <Target className="w-8 h-8 text-slate-600 mx-auto" />
          <p className="text-slate-400 text-sm font-medium">No rules configured yet.</p>
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-slate-500 border-b border-slate-800/60">
                <th className="px-6 py-2.5 font-medium">Rule</th>
                <th className="px-4 py-2.5 font-medium">Status</th>
                <th className="px-4 py-2.5 font-medium text-right">Triggers</th>
                <th className="px-4 py-2.5 font-medium text-right">
                  <span className="inline-flex items-center gap-1">
                    <ShieldCheck className="w-3 h-3 text-emerald-500" /> Losses Prevented
                  </span>
                </th>
                <th className="px-4 py-2.5 font-medium text-right">
                  <span className="inline-flex items-center gap-1">
                    <ShieldX className="w-3 h-3 text-amber-500" /> Wins Missed
                  </span>
                </th>
                <th className="px-4 py-2.5 font-medium text-right">
                  <span className="inline-flex items-center gap-1">
                    <Hourglass className="w-3 h-3 text-slate-500" /> Pending
                  </span>
                </th>
                <th className="px-6 py-2.5 font-medium text-right">Est. $ Saved</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/40">
              {sorted.map(entry => {
                const pendingCount = entry.triggers - entry.evaluated
                return (
                  <tr key={entry.ruleId} className="hover:bg-slate-800/20 transition-colors">
                    <td className="px-6 py-3">
                      <span className="font-mono text-xs text-white">{entry.ruleId}</span>
                      {entry.lessonCategory && (
                        <span className="ml-2 text-xs text-slate-500 bg-slate-800/60 px-1.5 py-0.5 rounded">
                          {entry.lessonCategory}
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3">
                      <span
                        className={clsx(
                          'text-xs px-2 py-0.5 rounded-full font-semibold border',
                          entry.status === 'active'
                            ? 'bg-emerald-900/50 text-emerald-300 border-emerald-800/50'
                            : entry.status === 'shadow'
                            ? 'bg-indigo-900/50 text-indigo-300 border-indigo-800/50'
                            : 'bg-slate-800/50 text-slate-500 border-slate-700/50'
                        )}
                      >
                        {entry.status}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-right text-slate-300">{entry.triggers}</td>
                    <td className="px-4 py-3 text-right">
                      <span className={entry.saves > 0 ? 'text-emerald-400 font-medium' : 'text-slate-600'}>
                        {entry.saves}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-right">
                      <span className={entry.falseBlocks > 0 ? 'text-amber-400 font-medium' : 'text-slate-600'}>
                        {entry.falseBlocks}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-right">
                      <span className={pendingCount > 0 ? 'text-slate-400' : 'text-slate-600'}>{pendingCount}</span>
                    </td>
                    <td className="px-6 py-3 text-right">
                      <span
                        className={clsx(
                          'font-semibold',
                          entry.netSavedUsd > 0
                            ? 'text-emerald-400'
                            : entry.netSavedUsd < 0
                            ? 'text-red-400'
                            : 'text-slate-500'
                        )}
                      >
                        {entry.netSavedUsd >= 0 ? '+' : '-'}${Math.abs(entry.netSavedUsd).toFixed(2)}
                      </span>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
