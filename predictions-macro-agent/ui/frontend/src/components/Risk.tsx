import { getRisk } from "../api";
import { money, usePoll } from "../lib";
import { Panel } from "./Panel";

// Capital / exposure cockpit — shows the agent is trading a real bankroll, not blasting it.
export function Risk() {
  const { data: r } = usePoll(getRisk, 3000);
  if (!r) return null;
  const usedPct = r.max_exposure ? Math.min(100, (r.open_exposure / r.max_exposure) * 100) : 0;
  const items = r.per_item.filter((x) => x.exposure > 0 || x.open > 0);

  return (
    <Panel
      title="Risk · capital & exposure"
      right={
        <span className="font-mono text-[10px] uppercase tracking-wide text-dim2">
          max bet {money(r.max_bet)}
        </span>
      }
    >
      <div className="grid grid-cols-1 gap-5 md:grid-cols-[1.1fr_1.4fr]">
        {/* Bankroll usage */}
        <div>
          <div className="flex items-end justify-between">
            <div>
              <div className="font-mono text-[9.5px] uppercase tracking-[0.13em] text-dim">Deployed</div>
              <div className="mt-0.5 font-mono text-2xl font-semibold text-ink tabular-nums">
                {money(r.open_exposure)}
                <span className="ml-1 text-[13px] font-normal text-dim2">/ {money(r.max_exposure)} cap</span>
              </div>
            </div>
            <div className="text-right">
              <div className="font-mono text-[9.5px] uppercase tracking-[0.13em] text-dim">Available</div>
              <div className="mt-0.5 font-mono text-lg font-semibold text-bull tabular-nums">{money(r.available)}</div>
            </div>
          </div>
          <div className="mt-3 h-2.5 overflow-hidden rounded-full bg-panel2">
            <div
              className="h-full rounded-full transition-all"
              style={{ width: `${usedPct}%`, background: usedPct > 85 ? "#fbbf24" : "#a78bfa" }}
            />
          </div>
          <div className="mt-1 flex justify-between font-mono text-[9.5px] text-dim2">
            <span>bankroll {money(r.bankroll)}</span>
            <span>{usedPct.toFixed(0)}% of cap used</span>
          </div>

          {/* Correlation groups */}
          <div className="mt-4 space-y-1.5">
            <div className="font-mono text-[9.5px] uppercase tracking-[0.13em] text-dim">Group exposure (corr. cap)</div>
            {Object.entries(r.by_group).map(([g, e]) => {
              const pct = r.max_group_exposure ? Math.min(100, (e / r.max_group_exposure) * 100) : 0;
              return (
                <div key={g} className="flex items-center gap-2">
                  <span className="w-20 shrink-0 text-[11px] capitalize text-inkmono">{g}</span>
                  <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-panel2">
                    <div className="h-full rounded-full" style={{ width: `${pct}%`, background: pct > 90 ? "#fbbf24" : "#818cf8" }} />
                  </div>
                  <span className="w-24 shrink-0 text-right font-mono text-[10.5px] text-dim tabular-nums">
                    {money(e)} / {money(r.max_group_exposure)}
                  </span>
                </div>
              );
            })}
          </div>
        </div>

        {/* Per-item exposure */}
        <div>
          <div className="mb-2 font-mono text-[9.5px] uppercase tracking-[0.13em] text-dim">Per-item exposure</div>
          {items.length === 0 ? (
            <div className="text-[12.5px] text-dim2">No open positions — capital idle, waiting for edges.</div>
          ) : (
            <div className="space-y-2">
              {items.map((x) => {
                const pct = r.max_group_exposure ? Math.min(100, (x.exposure / r.max_group_exposure) * 100) : 0;
                return (
                  <div key={x.item} className="flex items-center gap-2">
                    <span className="w-16 shrink-0 text-[12px] text-inkmono">{x.item}</span>
                    <div className="h-2 flex-1 overflow-hidden rounded-full bg-panel2">
                      <div className="h-full rounded-full bg-accent" style={{ width: `${pct}%` }} />
                    </div>
                    <span className="w-24 shrink-0 text-right font-mono text-[10.5px] tabular-nums text-dim">
                      {money(x.exposure)} · {x.open} pos
                    </span>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </Panel>
  );
}
