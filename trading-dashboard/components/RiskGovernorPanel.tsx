'use client'

import { ShieldCheck, ShieldAlert, AlertTriangle, Clock, Activity } from 'lucide-react'
import clsx from 'clsx'

interface Rule {
  id: string
  lesson_category: string
  status: 'active' | 'shadow' | 'retired'
  shadow_until?: string
  applies_to: string[]
}

interface RiskGovernorPanelProps {
  nav: number
  dailyPnl: number
  weeklyPnl: number
  dayTrades: number
  rules: Rule[]
  pendingCFs: number
}

const DAILY_LIMIT_PCT = 0.03
const WEEKLY_LIMIT_PCT = 0.06
const MAX_DAY_TRADES = 3

export default function RiskGovernorPanel({
  nav,
  dailyPnl,
  weeklyPnl,
  dayTrades,
  rules,
  pendingCFs,
}: RiskGovernorPanelProps) {
  const dailyLimit = nav * DAILY_LIMIT_PCT
  const weeklyLimit = nav * WEEKLY_LIMIT_PCT

  const dailyUsedPct = dailyLimit > 0 ? Math.min(Math.abs(Math.min(dailyPnl, 0)) / dailyLimit, 1) : 0
  const weeklyUsedPct = weeklyLimit > 0 ? Math.min(Math.abs(Math.min(weeklyPnl, 0)) / weeklyLimit, 1) : 0
  const pdtUsedPct = dayTrades / MAX_DAY_TRADES

  const activeRules = (rules || []).filter(r => r.status === 'active')
  const shadowRules = (rules || []).filter(r => r.status === 'shadow')

  const isDailyBreached = dailyPnl <= -(dailyLimit)
  const isWeeklyBreached = weeklyPnl <= -(weeklyLimit)
  const isPdtWarning = dayTrades >= 2

  return (
    <div className="rounded-xl border border-slate-800/80 bg-slate-900/40 backdrop-blur-md p-4">
      <div className="flex items-center gap-2 mb-4">
        <ShieldCheck className="w-4 h-4 text-indigo-400" />
        <span className="text-white text-sm font-semibold">Risk Governor</span>
        <span className="text-slate-500 text-xs ml-1">Fail-closed limits</span>
        <div className="ml-auto flex items-center gap-2">
          {(isDailyBreached || isWeeklyBreached) && (
            <span className="flex items-center gap-1 text-xs text-red-400 bg-red-950/40 border border-red-800/50 px-2 py-0.5 rounded-full">
              <ShieldAlert className="w-3 h-3" /> Halt Active
            </span>
          )}
          {pendingCFs > 0 && (
            <span className="text-xs text-indigo-400 bg-indigo-950/40 border border-indigo-800/40 px-2 py-0.5 rounded-full">
              {pendingCFs} counterfactuals pending
            </span>
          )}
        </div>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        {/* Day Trades Counter */}
        <GovernorGauge
          label="Day Trades"
          icon={<Clock className="w-3.5 h-3.5" />}
          value={`${dayTrades}`}
          sub="unlimited (modernized)"
          filledPct={0}
          status="ok"
        />

        {/* Daily Drawdown */}
        <GovernorGauge
          label="Daily Drawdown"
          icon={<Activity className="w-3.5 h-3.5" />}
          value={`${dailyPnl >= 0 ? '+' : ''}$${dailyPnl.toFixed(2)}`}
          sub={`limit: -$${dailyLimit.toFixed(2)} (-3%)`}
          filledPct={dailyUsedPct}
          status={isDailyBreached ? 'danger' : dailyUsedPct >= 0.75 ? 'warning' : 'ok'}
          warningMsg={isDailyBreached ? 'Daily loss limit hit — daemon halted' : undefined}
        />

        {/* Weekly Drawdown */}
        <GovernorGauge
          label="Weekly Drawdown"
          icon={<Activity className="w-3.5 h-3.5" />}
          value={`${weeklyPnl >= 0 ? '+' : ''}$${weeklyPnl.toFixed(2)}`}
          sub={`limit: -$${weeklyLimit.toFixed(2)} (-6%)`}
          filledPct={weeklyUsedPct}
          status={isWeeklyBreached ? 'danger' : weeklyUsedPct >= 0.75 ? 'warning' : 'ok'}
          warningMsg={isWeeklyBreached ? 'Weekly loss limit hit — daemon halted' : undefined}
        />

        {/* Rules Status */}
        <div className="space-y-1.5">
          <div className="flex items-center gap-1.5 text-slate-400 text-xs font-medium">
            <ShieldCheck className="w-3.5 h-3.5" />
            Rules Engine
          </div>
          <div className="space-y-1">
            {activeRules.length > 0 && (
              <div className="flex items-center gap-2">
                <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 shrink-0" />
                <span className="text-emerald-300 text-xs font-medium">
                  {activeRules.length} active
                </span>
                <span className="text-slate-500 text-xs">(blocking)</span>
              </div>
            )}
            {shadowRules.length > 0 && (
              <div className="flex items-center gap-2">
                <span className="w-1.5 h-1.5 rounded-full bg-indigo-400 shrink-0" />
                <span className="text-indigo-300 text-xs font-medium">
                  {shadowRules.length} shadow
                </span>
                <span className="text-slate-500 text-xs">(monitoring)</span>
              </div>
            )}
            {(!rules || rules.length === 0) && (
              <span className="text-slate-500 text-xs">No rules loaded</span>
            )}
            {shadowRules[0]?.shadow_until && (
              <div className="text-slate-600 text-xs">
                Promotes: {shadowRules[0].shadow_until}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

function GovernorGauge({
  label,
  icon,
  value,
  sub,
  filledPct,
  status,
  warningMsg,
}: {
  label: string
  icon: React.ReactNode
  value: string
  sub: string
  filledPct: number
  status: 'ok' | 'warning' | 'danger'
  warningMsg?: string
}) {
  const barColor = {
    ok: 'bg-emerald-500',
    warning: 'bg-amber-500',
    danger: 'bg-red-500',
  }[status]

  const valueColor = {
    ok: 'text-white',
    warning: 'text-amber-300',
    danger: 'text-red-400',
  }[status]

  return (
    <div className="space-y-1.5">
      <div className="flex items-center gap-1.5 text-slate-400 text-xs font-medium">
        {icon}
        {label}
      </div>
      <div className={clsx('text-lg font-bold', valueColor)}>{value}</div>
      <div className="w-full bg-slate-800 rounded-full h-1.5 overflow-hidden">
        <div
          className={clsx('h-full rounded-full transition-all duration-500', barColor)}
          style={{ width: `${Math.round(filledPct * 100)}%` }}
        />
      </div>
      <div className="text-slate-500 text-xs">{sub}</div>
      {warningMsg && (
        <div className="flex items-center gap-1 text-xs text-red-400 mt-0.5">
          <AlertTriangle className="w-3 h-3 shrink-0" />
          {warningMsg}
        </div>
      )}
    </div>
  )
}
