'use client'

import { useState } from 'react'
import { Cpu, Zap, TrendingUp, BarChart3, ShieldCheck, HelpCircle } from 'lucide-react'
import clsx from 'clsx'

export interface UniverseScore {
  symbol: string
  score: number
  momentum: number
  gap: number
  volume: number
  news: number
  trend: number
  liquidity: number
  price: number
  spread: number
  gap_pct: number
}

interface UniverseGeneratorProps {
  data: {
    updated_at: string | null
    scores: UniverseScore[]
  } | null
}

export default function UniverseGenerator({ data }: UniverseGeneratorProps) {
  const [searchTerm, setSearchTerm] = useState('')

  if (!data || !data.scores || data.scores.length === 0) {
    return (
      <div className="rounded-xl border border-slate-800/80 bg-slate-900/40 backdrop-blur-md p-6">
        <div className="flex items-center gap-2 mb-4">
          <Cpu className="w-5 h-5 text-indigo-400" />
          <span className="text-white font-semibold text-lg">Dynamic Universe Scanner (v2)</span>
        </div>
        <div className="py-8 text-center space-y-2">
          <Zap className="w-8 h-8 text-slate-600 animate-pulse mx-auto" />
          <p className="text-slate-400 text-sm font-medium">Waiting for pre-market scanner execution...</p>
          <p className="text-slate-500 text-xs max-w-md mx-auto">
            The Dynamic Universe Scanner runs at 9:30 AM ET. It filters 300+ liquid equities and ranks them using our composite momentum, volume, and gap scoring system.
          </p>
        </div>
      </div>
    )
  }

  const filtered = data.scores.filter(
    s => s.symbol.toLowerCase().includes(searchTerm.toLowerCase())
  )

  const top3 = data.scores.slice(0, 3)

  return (
    <div className="space-y-4">
      {/* Top 3 Visual Podium */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        {top3.map((candidate, idx) => {
          const rankColors = [
            'from-amber-400/20 to-yellow-500/5 border-amber-500/40 text-amber-300', // Gold
            'from-slate-300/20 to-slate-400/5 border-slate-400/40 text-slate-300',   // Silver
            'from-amber-700/20 to-orange-950/5 border-amber-800/40 text-amber-600', // Bronze
          ]
          const rankNames = ['1st Pick', '2nd Pick', '3rd Pick']
          
          return (
            <div
              key={candidate.symbol}
              className={clsx(
                'rounded-xl border bg-gradient-to-br p-5 flex flex-col justify-between backdrop-blur-md',
                rankColors[idx] || 'border-slate-800 bg-slate-900/40 text-slate-400'
              )}
            >
              <div className="flex items-start justify-between">
                <div>
                  <span className="text-xs font-semibold tracking-wider uppercase opacity-80">
                    {rankNames[idx]}
                  </span>
                  <h3 className="text-3xl font-extrabold text-white tracking-tight mt-1">
                    {candidate.symbol}
                  </h3>
                  <p className="text-slate-400 text-xs mt-1">
                    Price: ${candidate.price.toFixed(2)} · Gap: {candidate.gap_pct >= 0 ? '+' : ''}
                    {candidate.gap_pct.toFixed(2)}%
                  </p>
                </div>
                <div className="flex flex-col items-center">
                  <div className="w-12 h-12 rounded-full border-2 border-indigo-500/30 flex items-center justify-center bg-slate-950/80">
                    <span className="text-white font-bold text-base">{candidate.score}</span>
                  </div>
                  <span className="text-[10px] text-slate-500 font-semibold mt-1">SCORE</span>
                </div>
              </div>

              <div className="grid grid-cols-3 gap-2 mt-4 pt-3 border-t border-slate-800/40 text-center text-xs">
                <div>
                  <span className="text-slate-500 text-[10px] block uppercase">MOM</span>
                  <span className="text-slate-300 font-semibold">{candidate.momentum}</span>
                </div>
                <div>
                  <span className="text-slate-500 text-[10px] block uppercase">GAP</span>
                  <span className="text-slate-300 font-semibold">{candidate.gap}</span>
                </div>
                <div>
                  <span className="text-slate-500 text-[10px] block uppercase">VOL</span>
                  <span className="text-slate-300 font-semibold">{candidate.volume}</span>
                </div>
              </div>
            </div>
          )
        })}
      </div>

      {/* Main Table & Filter */}
      <div className="rounded-xl border border-slate-800/80 bg-slate-900/40 backdrop-blur-md overflow-hidden">
        {/* Header */}
        <div className="px-6 py-4 border-b border-slate-800/80 flex items-center justify-between gap-4 flex-wrap">
          <div className="flex items-center gap-2">
            <Cpu className="w-4 h-4 text-indigo-400 animate-spin" style={{ animationDuration: '4s' }} />
            <span className="text-white font-semibold text-lg">Dynamic Universe Pipeline</span>
            {data.updated_at && (
              <span className="text-slate-500 text-xs ml-2">
                Scanned at: {new Date(data.updated_at).toLocaleTimeString()}
              </span>
            )}
          </div>
          <div className="flex items-center gap-3">
            <input
              type="text"
              placeholder="Search ticker..."
              value={searchTerm}
              onChange={e => setSearchTerm(e.target.value)}
              className="px-3 py-1 bg-slate-950/80 border border-slate-800 text-slate-300 text-xs rounded-lg focus:outline-none focus:border-indigo-500 placeholder-slate-600 transition-colors w-36"
            />
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-slate-500 border-b border-slate-800/60 bg-slate-950/20">
                <th className="px-6 py-2.5 font-medium">Rank & Ticker</th>
                <th className="px-4 py-2.5 font-medium text-right">Price</th>
                <th className="px-4 py-2.5 font-medium text-right">Gap %</th>
                <th className="px-4 py-2.5 font-medium text-right">Spread %</th>
                <th className="px-4 py-2.5 font-medium text-right">Momentum (30)</th>
                <th className="px-4 py-2.5 font-medium text-right">Gap (30)</th>
                <th className="px-4 py-2.5 font-medium text-right">RelVol (40)</th>
                <th className="px-6 py-2.5 font-medium text-right">Composite Score</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/40">
              {filtered.map((candidate, idx) => {
                const isSelected = idx < 10
                return (
                  <tr
                    key={candidate.symbol}
                    className={clsx(
                      'hover:bg-slate-800/20 transition-colors',
                      isSelected && 'bg-indigo-950/10'
                    )}
                  >
                    <td className="px-6 py-3 flex items-center gap-3">
                      <span className="text-slate-500 text-xs font-semibold w-4">{idx + 1}</span>
                      <div>
                        <span className="font-bold text-white text-sm">{candidate.symbol}</span>
                        {isSelected && (
                          <span className="ml-2 text-[9px] font-semibold text-emerald-400 bg-emerald-950/40 border border-emerald-800/30 px-1.5 py-0.5 rounded">
                            Active Watchlist
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="px-4 py-3 text-right text-slate-300">
                      ${candidate.price.toFixed(2)}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <span
                        className={clsx(
                          'font-medium',
                          candidate.gap_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'
                        )}
                      >
                        {candidate.gap_pct >= 0 ? '+' : ''}
                        {candidate.gap_pct.toFixed(2)}%
                      </span>
                    </td>
                    <td className="px-4 py-3 text-right text-slate-400">
                      {(candidate.spread * 100).toFixed(2)}%
                    </td>
                    <td className="px-4 py-3 text-right text-slate-400">
                      {candidate.momentum}
                    </td>
                    <td className="px-4 py-3 text-right text-slate-400">
                      {candidate.gap}
                    </td>
                    <td className="px-4 py-3 text-right text-slate-400">
                      {candidate.volume}
                    </td>
                    <td className="px-6 py-3 text-right">
                      <span
                        className={clsx(
                          'font-bold px-2 py-0.5 rounded text-xs',
                          candidate.score >= 80
                            ? 'bg-emerald-950/60 text-emerald-400 border border-emerald-800/30'
                            : candidate.score >= 60
                            ? 'bg-indigo-950/60 text-indigo-400 border border-indigo-800/30'
                            : 'bg-slate-900 text-slate-400 border border-slate-800/30'
                        )}
                      >
                        {candidate.score} / 100
                      </span>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
