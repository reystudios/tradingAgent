import { useState } from "react";
import { getTrades, Trade } from "../api";
import { localTime, money, signedMoney, usePoll } from "../lib";
import { Panel } from "./Panel";

const statusClass = (s: string) =>
  s.startsWith("error")
    ? "bg-bear/[0.12] text-bear"
    : s === "executed"
    ? "bg-accent/[0.14] text-accent"
    : s === "unfilled" || s === "skipped_too_small"
    ? "bg-warn/[0.12] text-warn"
    : "bg-panel2 text-dim";

function slipCents(t: Trade): number | null {
  if (t.entry_price == null) return null;
  const sideMid = t.side === "YES" ? t.market_price : 1 - t.market_price;
  return (t.entry_price - sideMid) * 100;
}

export function Trades() {
  const { data } = usePoll(() => getTrades(40), 3000);
  const rows = data ?? [];
  const [sel, setSel] = useState<Trade | null>(null);

  return (
    <Panel
      title="Trade log"
      bodyClass="p-0"
      right={<span className="font-mono text-[9.5px] uppercase tracking-wide text-dim2">click a row for detail</span>}
    >
      <div className="max-h-[360px] overflow-auto">
        <table className="w-full text-sm">
          <thead className="sticky top-0 bg-panel">
            <tr className="border-b border-edge font-mono text-[9px] uppercase tracking-[0.1em] text-dim2">
              <th className="px-4 py-2 text-left">Time</th>
              <th className="px-2 py-2 text-left">Betting</th>
              <th className="px-2 py-2 text-left">Side</th>
              <th className="px-2 py-2 text-right">Bet</th>
              <th className="px-3 py-2 text-right">P/L</th>
              <th className="px-4 py-2 text-left">Status</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && (
              <tr>
                <td colSpan={6} className="px-4 py-4 text-dim">
                  No trades yet — daemons are still evaluating.
                </td>
              </tr>
            )}
            {rows.map((t, i) => {
              const up = t.pnl >= 0;
              return (
                <tr
                  key={i}
                  onClick={() => setSel(t)}
                  className="cursor-pointer border-b border-edge/50 align-top last:border-0 hover:bg-panel2/60"
                >
                  <td className="whitespace-nowrap px-4 py-2 font-mono text-[11px] text-dim">{localTime(t.created_at)}</td>
                  <td className="px-2 py-2">
                    <div className="max-w-[240px] truncate text-[12.5px] text-inkmono" title={t.market_question}>
                      {t.market_question || t.tracked_item}
                    </div>
                    <div className="font-mono text-[10px] text-dim2">
                      {t.tracked_item} · {t.combination}
                      {t.target && <span className="ml-1 text-patt">{t.target}</span>}
                    </div>
                  </td>
                  <td className="px-2 py-2">
                    <span className={`font-semibold ${t.side === "YES" ? "text-bull" : "text-bear"}`}>{t.side}</span>
                    <div className="font-mono text-[9px] text-dim3">{t.side === "YES" ? "will happen" : "won't"}</div>
                  </td>
                  <td className="px-2 py-2 text-right font-mono text-inkmono tabular-nums">{money(t.amount_usd)}</td>
                  <td className={`px-3 py-2 text-right font-mono font-semibold tabular-nums ${up ? "text-bull" : "text-bear"}`}>
                    {signedMoney(t.pnl)}
                    <div className={`text-[9px] font-normal ${t.resolved ? "text-dim3" : "text-dim2"}`}>
                      {t.resolved ? (t.outcome ?? "realized").replace("_", " ") : "live"}
                    </div>
                  </td>
                  <td className="px-4 py-2">
                    <span className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold ${statusClass(t.status)}`}>
                      {t.status}
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {sel && <TradeDetail t={sel} onClose={() => setSel(null)} slip={slipCents(sel)} />}
    </Panel>
  );
}

function TradeDetail({ t, onClose, slip }: { t: Trade; onClose: () => void; slip: number | null }) {
  const up = t.pnl >= 0;
  const rows: [string, string][] = [
    ["Item · combo", `${t.tracked_item} · ${t.combination}`],
    ["Side", `${t.side} — ${t.side === "YES" ? "the outcome happens" : "the outcome does NOT happen"}`],
    ["Betting", t.target ? `${t.target} (${t.direction})` : t.direction],
    ["Bet size", `${money(t.amount_usd)} · ${t.shares} contracts`],
    ["Entry price", `${(t.entry_side_price * 100).toFixed(1)}¢`],
    ["Current mark", t.current_side_price != null ? `${(t.current_side_price * 100).toFixed(1)}¢` : "—"],
    ["Slippage", slip == null ? "—" : `${slip >= 0 ? "+" : ""}${slip.toFixed(1)}¢`],
    ["Fees", money(t.fee)],
    ["Status", t.resolved ? `closed · ${(t.outcome ?? "resolved").replace("_", " ")}` : `open · ${t.status}`],
  ];
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      style={{ background: "rgba(6,5,12,0.72)", backdropFilter: "blur(4px)" }}
      onClick={onClose}
    >
      <div
        className="w-[460px] max-w-full rounded-2xl border border-edge bg-panel p-5 shadow-modal"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <div className="text-[10px] font-semibold uppercase tracking-[0.13em] text-dim">Trade detail</div>
            <div className="mt-1 text-[13.5px] text-ink">{t.market_question || t.tracked_item}</div>
          </div>
          <button onClick={onClose} className="rounded-md border border-edge px-2 py-1 text-dim hover:text-ink">✕</button>
        </div>

        <div className={`mt-4 rounded-xl border border-edge bg-panel2 p-3 text-center`}>
          <div className="font-mono text-[9.5px] uppercase tracking-[0.13em] text-dim">
            {t.resolved ? "Realized P/L" : "Live P/L (marked to current price)"}
          </div>
          <div className={`mt-1 font-mono text-2xl font-semibold tabular-nums ${up ? "text-bull" : "text-bear"}`}>
            {signedMoney(t.pnl)} <span className="text-[13px]">({t.pnl_pct >= 0 ? "+" : ""}{t.pnl_pct}%)</span>
          </div>
        </div>

        <dl className="mt-4 space-y-1.5 text-[12.5px]">
          {rows.map(([k, v]) => (
            <div key={k} className="flex justify-between gap-4">
              <dt className="text-dim">{k}</dt>
              <dd className="text-right font-mono text-inkmono">{v}</dd>
            </div>
          ))}
        </dl>
        {t.reasoning && (
          <div className="mt-3 rounded-lg bg-panel2 p-2.5 font-mono text-[10.5px] leading-relaxed text-dim">
            {t.reasoning}
          </div>
        )}
      </div>
    </div>
  );
}
