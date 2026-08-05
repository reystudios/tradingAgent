import { AlertTriangle, CheckCircle, Play, Square, ShieldAlert } from 'lucide-react'
import type { StatusData, StrategyControl } from '@/lib/types'

interface StatusBarProps {
  status: StatusData | null
  onToggleHalt: (strategyId: string, currentHalted: boolean) => void
  onToggleLive: (strategyId: string, currentLive: boolean) => void
}

export default function StatusBar({ status, onToggleHalt, onToggleLive }: StatusBarProps) {
  if (!status || !status.strategies) {
    return (
      <div className="p-4 rounded-xl border border-slate-700/50 bg-slate-800/40 text-slate-400 text-sm">
        Initializing strategy status controls...
      </div>
    )
  }

  return (
    <div className="space-y-4">
      {status.rules_degraded && (
        <div className="flex items-center gap-2 p-3 rounded-lg border border-amber-500/30 bg-amber-500/10 text-amber-300 text-xs">
          <ShieldAlert className="w-4 h-4 text-amber-400 animate-pulse" />
          <span>Rules hot-reload failed! The system has degraded safely to the in-memory fallback config. Please repair <code>rules.json</code>.</span>
        </div>
      )}
      
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {Object.entries(status.strategies).map(([id, strat]) => (
          <StrategyCard
            key={id}
            id={id}
            strat={strat}
            onToggleHalt={onToggleHalt}
            onToggleLive={onToggleLive}
          />
        ))}
      </div>
    </div>
  )
}

function StrategyCard({
  id,
  strat,
  onToggleHalt,
  onToggleLive
}: {
  id: string
  strat: StrategyControl
  onToggleHalt: (strategyId: string, currentHalted: boolean) => void
  onToggleLive: (strategyId: string, currentLive: boolean) => void
}) {
  const isHalted = strat.halted

  return (
    <div
      className={`p-4 rounded-xl border backdrop-blur-md transition-all duration-200 ${
        isHalted
          ? 'bg-red-950/10 border-red-900/30 hover:border-red-800/50'
          : 'bg-emerald-950/10 border-emerald-900/30 hover:border-emerald-800/50'
      }`}
    >
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="font-semibold text-white text-sm tracking-tight">{strat.name}</h3>
          <p className="text-[10px] text-slate-500 mt-0.5 uppercase tracking-wider">ID: {id}</p>
        </div>
        <div
          className={`flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[10px] font-bold ${
            isHalted
              ? 'bg-red-500/10 text-red-400 border border-red-500/20'
              : 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20'
          }`}
        >
          {isHalted ? (
            <>
              <AlertTriangle className="w-2.5 h-2.5" />
              <span>HALTED</span>
            </>
          ) : (
            <>
              <CheckCircle className="w-2.5 h-2.5" />
              <span>ACTIVE</span>
            </>
          )}
        </div>
      </div>

      <div className="mt-4 flex items-center justify-between gap-4 pt-3 border-t border-slate-800/50">
        <button
          onClick={() => onToggleLive(id, strat.live)}
          title="Click to toggle between Paper and Live Money mode"
          className={`px-2 py-1 rounded text-xs font-bold transition-all border ${
            strat.live
              ? 'bg-rose-500/10 hover:bg-rose-500/20 text-rose-400 border-rose-500/20'
              : 'bg-cyan-500/10 hover:bg-cyan-500/20 text-cyan-400 border-cyan-500/20'
          }`}
        >
          {strat.live ? 'LIVE MONEY' : 'PAPER TEST'}
        </button>
        
        <button
          onClick={() => onToggleHalt(id, isHalted)}
          className={`flex items-center gap-1 px-3 py-1 rounded-md text-xs font-semibold tracking-wide transition-all ${
            isHalted
              ? 'bg-emerald-600 hover:bg-emerald-500 text-white shadow-lg shadow-emerald-900/20 animate-pulse'
              : 'bg-red-600 hover:bg-red-500 text-white shadow-lg shadow-red-900/20'
          }`}
        >
          {isHalted ? (
            <>
              <Play className="w-3 h-3 fill-current" />
              <span>ACTIVATE</span>
            </>
          ) : (
            <>
              <Square className="w-3 h-3 fill-current" />
              <span>HALT</span>
            </>
          )}
        </button>
      </div>
    </div>
  )
}
