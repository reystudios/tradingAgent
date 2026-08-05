'use client'

export type FilterMode = 'combined' | 'options' | 'stocks'

interface FilterToggleProps {
  value: FilterMode
  onChange: (v: FilterMode) => void
}

const OPTIONS: { label: string; value: FilterMode }[] = [
  { label: 'Combined Portfolio', value: 'combined' },
  { label: 'Only Options', value: 'options' },
  { label: 'Only Stock Scalps', value: 'stocks' },
]

export default function FilterToggle({ value, onChange }: FilterToggleProps) {
  return (
    <div className="flex gap-1 bg-slate-800/60 p-1 rounded-lg border border-slate-700/50">
      {OPTIONS.map(opt => (
        <button
          key={opt.value}
          onClick={() => onChange(opt.value)}
          className={`px-3 py-1.5 rounded-md text-sm font-medium transition-all duration-150 ${
            value === opt.value
              ? 'bg-indigo-600 text-white shadow-sm'
              : 'text-slate-400 hover:text-white hover:bg-slate-700/50'
          }`}
        >
          {opt.label}
        </button>
      ))}
    </div>
  )
}
