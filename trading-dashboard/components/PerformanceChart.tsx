'use client'

import {
  AreaChart,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  ReferenceDot,
} from 'recharts'
import type { NavPoint } from '@/lib/types'

interface PerformanceChartProps {
  data: NavPoint[]
}

const MILESTONES = [
  { balance: 250.0, label: 'Start $250' },
  { balance: 239.0, label: 'Drawdown $239' },
  { balance: 315.28, label: 'Surge $315' },
]

function findClosestPoint(data: NavPoint[], targetBalance: number) {
  return data.reduce(
    (best, p) =>
      Math.abs(p.balance - targetBalance) < Math.abs(best.balance - targetBalance) ? p : best,
    data[0]
  )
}

export default function PerformanceChart({ data }: PerformanceChartProps) {
  if (data.length < 2) return null

  const balances = data.map(d => d.balance)
  const minVal = Math.min(...balances)
  const maxVal = Math.max(...balances)
  const padding = (maxVal - minVal) * 0.15
  const domainMin = Math.floor(minVal - padding)
  const domainMax = Math.ceil(maxVal + padding)

  const currentBalance = data[data.length - 1].balance
  const startBalance = data[0].balance
  const totalGain = currentBalance - startBalance
  const totalGainPct = (totalGain / startBalance) * 100

  return (
    <div className="rounded-xl border border-slate-800/80 bg-slate-900/40 backdrop-blur-md p-6">
      <div className="flex items-start justify-between mb-6">
        <div>
          <h2 className="text-white font-semibold text-lg">Portfolio NAV Over Time</h2>
          <p className="text-slate-400 text-sm mt-0.5">
            Cumulative balance from $250 starting capital
          </p>
        </div>
        <div className="text-right">
          <div className="text-2xl font-bold text-emerald-400">${currentBalance.toFixed(2)}</div>
          <div className="text-xs text-slate-400 mt-0.5">
            {totalGain >= 0 ? '+' : ''}${totalGain.toFixed(2)} ({totalGainPct >= 0 ? '+' : ''}
            {totalGainPct.toFixed(1)}%)
          </div>
        </div>
      </div>

      <ResponsiveContainer width="100%" height={300}>
        <AreaChart data={data} margin={{ top: 10, right: 10, left: 10, bottom: 5 }}>
          <defs>
            <linearGradient id="navGradient" x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor="#10b981" stopOpacity={0.25} />
              <stop offset="95%" stopColor="#10b981" stopOpacity={0} />
            </linearGradient>
          </defs>
          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" vertical={false} />
          <XAxis
            dataKey="date"
            tick={{ fill: '#64748b', fontSize: 11 }}
            tickLine={false}
            axisLine={false}
            interval="preserveStartEnd"
          />
          <YAxis
            domain={[domainMin, domainMax]}
            tick={{ fill: '#64748b', fontSize: 11 }}
            tickLine={false}
            axisLine={false}
            tickFormatter={v => `$${v}`}
            width={55}
          />
          <Tooltip
            contentStyle={{
              backgroundColor: '#0f172a',
              border: '1px solid #334155',
              borderRadius: '10px',
              color: '#f1f5f9',
              fontSize: '13px',
            }}
            formatter={(value: number) => [`$${value.toFixed(2)}`, 'Balance']}
            labelStyle={{ color: '#6366f1', marginBottom: '4px' }}
          />
          {MILESTONES.map(m => {
            const closest = data.length > 0 ? findClosestPoint(data, m.balance) : null
            if (!closest) return null
            return (
              <ReferenceDot
                key={m.label}
                x={closest.date}
                y={closest.balance}
                r={4}
                fill="#6366f1"
                stroke="#0f172a"
                strokeWidth={2}
                label={{
                  value: m.label,
                  fill: '#818cf8',
                  fontSize: 10,
                  position: 'top',
                  dy: -8,
                }}
              />
            )
          })}
          <Area
            type="monotone"
            dataKey="balance"
            stroke="#10b981"
            strokeWidth={2.5}
            fill="url(#navGradient)"
            dot={false}
            activeDot={{ r: 5, fill: '#10b981', stroke: '#0f172a', strokeWidth: 2 }}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  )
}
