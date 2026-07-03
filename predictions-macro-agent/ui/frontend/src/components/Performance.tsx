import { getPerformance, PerfRow } from "../api";
import { signedMoney, usePoll } from "../lib";
import { Panel } from "./Panel";

// Where the agent actually makes money: realized PnL + win rate by tracked item and by
// market horizon (daily/weekly/monthly). This is what feeds the (item, horizon)
// calibration buckets that veto/boost edge evaluation.

const pnlColor = (n: number) => (n > 0 ? "text-bull" : n < 0 ? "text-bear" : "text-dim");

function Group({ title, rows }: { title: string; rows: PerfRow[] }) {
  if (!rows.length)
    return (
      <div>
        <div className="mb-1.5 font-mono text-[9.5px] uppercase tracking-wide text-dim2">{title}</div>
        <div className="text-[12px] text-dim">no trades yet</div>
      </div>
    );
  return (
    <div>
      <div className="mb-1.5 font-mono text-[9.5px] uppercase tracking-wide text-dim2">{title}</div>
      <div className="space-y-1.5">
        {rows.map((r) => {
          const rate = r.resolved ? Math.round((r.wins / r.resolved) * 100) : null;
          return (
            <div key={r.k} className="flex items-center gap-3">
              <div className="w-32 shrink-0 truncate font-mono text-[11px] text-inkmono">{r.k}</div>
              <div className="w-28 shrink-0 font-mono text-[10.5px] text-dim2">
                {r.resolved}/{r.trades} res · {r.wins} W
              </div>
              <div className="w-12 shrink-0 text-right font-mono text-[11px] tabular-nums text-dim">
                {rate === null ? "—" : `${rate}%`}
              </div>
              <div className={`w-20 shrink-0 text-right font-mono text-[12px] font-semibold tabular-nums ${pnlColor(r.pnl)}`}>
                {signedMoney(r.pnl)}
              </div>
              <div className="flex-1 text-right font-mono text-[10.5px] text-dim2">
                {r.open_exposure > 0 ? `$${r.open_exposure.toFixed(2)} open` : ""}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function Performance() {
  const { data } = usePoll(getPerformance, 5000);
  const buckets = Object.entries(data?.buckets ?? {});
  return (
    <Panel
      title="Performance · where the edge wins"
      right={
        <span className="font-mono text-[9.5px] uppercase tracking-wide text-dim2">
          realized pnl · profitable closes
        </span>
      }
    >
      <div className="space-y-4">
        <Group title="by item" rows={data?.by_item ?? []} />
        <Group title="by horizon" rows={data?.by_horizon ?? []} />
        <Group title="by item + horizon" rows={data?.by_item_horizon ?? []} />
        {buckets.length > 0 && data && (
          <div className="border-t border-edge pt-2 text-[11px] leading-relaxed text-dim">
            Learning: buckets with ≥{data.bucket_min_samples} resolved outcomes steer sizing —
            below {data.bucket_accuracy_floor}% accuracy an item+horizon is vetoed.{" "}
            <span className="font-mono text-[10.5px] text-inkmono">
              {buckets
                .map(([k, s]) => `${k} ${s.accuracy}% (${s.wins}/${s.total})`)
                .join(" · ")}
            </span>
          </div>
        )}
      </div>
    </Panel>
  );
}
