import { TrendingUp, TrendingDown, Target, BarChart2, Activity } from 'lucide-react'
import type { FilterMode } from './FilterToggle'

interface KPIPanelProps {
  nav: number
  startCapital: number
  totalPL: number
  totalPLPct: number
  winRate: number
  wins: number
  losses: number
  totalTrades: number
  optionsTrades: number
  stockTrades: number
  filter: FilterMode
}

export default function KPIPanel({
  nav,
  startCapital,
  totalPL,
  totalPLPct,
  winRate,
  wins,
  losses,
  totalTrades,
  optionsTrades,
  stockTrades,
  filter,
}: KPIPanelProps) {
  const isProfitable = totalPL >= 0
  const navGain = nav - startCapital
  const navGainPct = (navGain / startCapital) * 100

  const tradeCountLabel =
    filter === 'combined'
      ? `${optionsTrades} options · ${stockTrades} scalps`
      : filter === 'options'
      ? 'Options trades'
      : 'Stock scalps'

  const tradeCount =
    filter === 'combined' ? optionsTrades + stockTrades : filter === 'options' ? optionsTrades : stockTrades

  return (
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
      <KPICard
        label="Total NAV"
        value={`$${nav.toFixed(2)}`}
        sub={`${navGain >= 0 ? '+' : ''}$${navGain.toFixed(2)} (${navGainPct >= 0 ? '+' : ''}${navGainPct.toFixed(1)}%) since start`}
        icon={<Activity className="w-5 h-5" />}
        accent="indigo"
      />
      <KPICard
        label="Net Profit"
        value={`${totalPL >= 0 ? '+$' : '-$'}${Math.abs(totalPL).toFixed(2)}`}
        sub={`${totalPLPct >= 0 ? '+' : ''}${totalPLPct.toFixed(2)}% return on capital`}
        icon={isProfitable ? <TrendingUp className="w-5 h-5" /> : <TrendingDown className="w-5 h-5" />}
        accent={isProfitable ? 'emerald' : 'red'}
      />
      <KPICard
        label="Win Rate"
        value={`${winRate.toFixed(1)}%`}
        sub={`${wins}W / ${losses}L of ${totalTrades} trades`}
        icon={<Target className="w-5 h-5" />}
        accent={winRate >= 50 ? 'emerald' : 'amber'}
      />
      <KPICard
        label="Trade Breakdown"
        value={String(tradeCount)}
        sub={tradeCountLabel}
        icon={<BarChart2 className="w-5 h-5" />}
        accent="indigo"
      />
    </div>
  )
}

const ACCENT_CLASSES = {
  emerald: 'text-emerald-400 bg-emerald-950/40 border-emerald-800/50',
  red: 'text-red-400 bg-red-950/40 border-red-800/50',
  indigo: 'text-indigo-400 bg-indigo-950/40 border-indigo-800/50',
  amber: 'text-amber-400 bg-amber-950/40 border-amber-800/50',
}

function KPICard({
  label,
  value,
  sub,
  icon,
  accent,
}: {
  label: string
  value: string
  sub: string
  icon: React.ReactNode
  accent: keyof typeof ACCENT_CLASSES
}) {
  return (
    <div className={`rounded-xl border backdrop-blur-md p-5 ${ACCENT_CLASSES[accent]}`}>
      <div className="flex items-center justify-between mb-3">
        <span className="text-slate-400 text-xs font-medium uppercase tracking-wider">{label}</span>
        <span className="opacity-60">{icon}</span>
      </div>
      <div className="text-2xl font-bold text-white mb-1">{value}</div>
      <div className="text-xs text-slate-400">{sub}</div>
    </div>
  )
}
