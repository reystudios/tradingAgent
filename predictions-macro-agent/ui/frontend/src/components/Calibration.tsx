import { getCalibration } from "../api";
import { usePoll } from "../lib";
import { Panel } from "./Panel";

const tone = (a: number) => (a >= 60 ? "#34d399" : a >= 50 ? "#9d93b5" : "#f87171");

export function Calibration() {
  const { data } = usePoll(getCalibration, 5000);
  const rows = Object.entries(data ?? {}).sort((a, b) => b[1].accuracy - a[1].accuracy);
  return (
    <Panel
      title="Calibration · accuracy per combination"
      right={<span className="font-mono text-[9.5px] uppercase tracking-wide text-dim2">resolved markets only</span>}
    >
      {rows.length === 0 ? (
        <div className="py-2 text-sm text-dim">No resolved markets yet — accuracy fills in as dry-run trades settle.</div>
      ) : (
        <div className="space-y-2.5">
          {rows.map(([k, s]) => (
            <div key={k} className="flex items-center gap-3">
              <div className="w-40 shrink-0 font-mono text-[11px] text-inkmono">{k}</div>
              <div className="w-24 shrink-0 font-mono text-[10.5px] text-dim2">
                {s.total} res · {s.wins} W
              </div>
              <div className="h-2 flex-1 overflow-hidden rounded-full bg-panel2">
                <div
                  className="h-full rounded-full transition-all"
                  style={{ width: `${Math.max(2, Math.min(100, s.accuracy))}%`, background: tone(s.accuracy) }}
                />
              </div>
              <div className="w-12 shrink-0 text-right font-mono text-[12px] font-semibold tabular-nums" style={{ color: tone(s.accuracy) }}>
                {s.accuracy}%
              </div>
            </div>
          ))}
        </div>
      )}
    </Panel>
  );
}
