import { getItems, Reading, SignalType } from "../api";
import { fmtAge, money, usePoll } from "../lib";
import { Panel } from "./Panel";

const SIGNALS: SignalType[] = ["quant", "sentiment", "buzz", "calendar", "history"];

const arrow = (d: string) => (d === "bullish" ? "▲" : d === "bearish" ? "▼" : "●");
const color = (d: string) => (d === "bullish" ? "text-bull" : d === "bearish" ? "text-bear" : "text-dim");

function patternOf(detail: string): string | null {
  try {
    const p = JSON.parse(detail)?.pattern;
    return p === "momentum" || p === "reversion" ? p : null;
  } catch {
    return null;
  }
}

export function Items() {
  const { data } = usePoll(getItems, 3000);
  const items = data ?? [];
  return (
    <Panel title="Tracked items — live signal readings" bodyClass="p-0">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[860px] border-collapse text-sm">
          <thead>
            <tr className="border-b border-edge font-mono text-[9.5px] uppercase tracking-[0.1em] text-dim">
              <th className="px-4 py-2.5 text-left">Item</th>
              <th className="px-3 py-2.5 text-right">Price</th>
              {SIGNALS.map((s) => (
                <th key={s} className="px-3 py-2.5 text-left">
                  {s}
                </th>
              ))}
              <th className="px-3 py-2.5 text-left">Eligible</th>
            </tr>
          </thead>
          <tbody>
            {items.length === 0 && (
              <tr>
                <td colSpan={SIGNALS.length + 3} className="px-4 py-4 text-dim">
                  no items reporting yet
                </td>
              </tr>
            )}
            {items.map((it) => (
              <tr key={it.key} className="border-b border-edge/60 last:border-0">
                <td className="px-4 py-2.5">
                  <div className="font-medium text-ink">{it.name}</div>
                  <div className="font-mono text-[10px] text-dim2">{it.asset_class}</div>
                </td>
                <td className="px-3 py-2.5 text-right font-mono text-[12.5px] text-inkmono tabular-nums">
                  {it.price != null ? money(it.price) : <span className="text-dim3">—</span>}
                </td>
                {SIGNALS.map((s) => (
                  <td key={s} className="px-3 py-2.5">
                    <SignalCell r={it.readings[s]} />
                  </td>
                ))}
                <td className="px-3 py-2.5">
                  {it.eligible ? (
                    <span className="rounded-md bg-bull/[0.12] px-2 py-1 font-mono text-[10.5px] font-semibold text-bull">● ELIGIBLE</span>
                  ) : (
                    <span className="rounded-md bg-panel2 px-2 py-1 font-mono text-[10.5px] text-dim2">○ no</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

function SignalCell({ r }: { r: Reading | null }) {
  if (!r) return <span className="text-dim3">—</span>;
  const pat = patternOf(r.detail);
  return (
    <div title={r.detail}>
      <div className="flex items-center gap-1.5">
        <span className={color(r.direction)}>{arrow(r.direction)}</span>
        <span className="font-mono text-[12px] text-inkmono tabular-nums">{r.confidence.toFixed(2)}</span>
        {pat && (
          <span className="rounded bg-patt/[0.14] px-1 py-px font-mono text-[9px] font-semibold text-patt">{pat}</span>
        )}
      </div>
      <div className="mt-0.5 font-mono text-[9.5px] text-dim2">
        {fmtAge(r.age_sec)}
        {!r.fresh && <span className="ml-1 text-bear">✗</span>}
      </div>
    </div>
  );
}
