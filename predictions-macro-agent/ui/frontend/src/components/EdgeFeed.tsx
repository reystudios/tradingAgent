import { useEffect, useRef, useState } from "react";
import { Combination, getCombinations, RunState } from "../api";
import { localTime, usePoll } from "../lib";
import { Panel } from "./Panel";

const keyOf = (r: Combination) => `${r.evaluated_at}|${r.tracked_item}|${r.combination}|${r.market_question}`;
const dirColor = (d: string | null) => (d === "bullish" ? "text-bull" : d === "bearish" ? "text-bear" : "text-dim");
const arrow = (d: string | null) => (d === "bullish" ? "▲" : d === "bearish" ? "▼" : "●");

const LIVENESS: Record<RunState, { text: string; color: string }> = {
  running: { text: "live", color: "#a78bfa" },
  paused: { text: "paused", color: "#fbbf24" },
  stopped: { text: "halted", color: "#f87171" },
};

function reasonChip(reason: string) {
  if (reason === "not_price_market" || reason === "low_calibration") return "bg-patt/[0.12] text-patt";
  if (reason === "disagreement" || reason === "calendar_blackout") return "bg-warn/[0.12] text-warn";
  return "bg-panel2 text-dim";
}

const PAGE = 30;
const MAX_ROWS = 300;

// One scrollable, self-paginating table of evaluations (fired or rejected).
function ComboTable({
  title,
  fired,
  sort,
  right,
}: {
  title: string;
  fired: boolean;
  sort: "edge" | "recent";
  right?: React.ReactNode;
}) {
  const [limit, setLimit] = useState(PAGE);
  const { data } = usePoll(() => getCombinations(limit, fired, sort), 3000, [limit]);
  const rows = data ?? [];
  const prev = useRef<Set<string>>(new Set());
  const [flash, setFlash] = useState<Set<string>>(new Set());

  useEffect(() => {
    if (!data) return;
    const keys = data.map(keyOf);
    setFlash(new Set(keys.filter((k) => !prev.current.has(k))));
    prev.current = new Set(keys);
  }, [data]);

  const canPage = rows.length >= limit && limit < MAX_ROWS;
  const onScroll = (e: React.UIEvent<HTMLDivElement>) => {
    const el = e.currentTarget;
    if (canPage && el.scrollHeight - el.scrollTop - el.clientHeight < 80) {
      setLimit((l) => Math.min(MAX_ROWS, l + PAGE));
    }
  };

  return (
    <Panel title={title} bodyClass="p-0" right={right}>
      <div onScroll={onScroll} className="max-h-[340px] overflow-auto">
        <table className="w-full text-sm">
          <thead className="sticky top-0 bg-panel">
            <tr className="border-b border-edge font-mono text-[9px] uppercase tracking-[0.1em] text-dim2">
              {fired && <th className="px-4 py-2 text-right">#</th>}
              <th className={`${fired ? "px-2" : "px-4"} py-2 text-left`}>Time</th>
              <th className="px-2 py-2 text-left">Item</th>
              <th className="px-2 py-2 text-left">Market</th>
              <th className="px-2 py-2 text-left">Combination</th>
              <th className="px-2 py-2 text-right">Edge</th>
              <th className="px-4 py-2 text-left">{fired ? "" : "Reason"}</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && (
              <tr>
                <td colSpan={fired ? 7 : 6} className="px-4 py-4 text-dim">
                  {fired ? "no edges have fired yet — the feed fills as signals align" : "evaluating…"}
                </td>
              </tr>
            )}
            {rows.map((r, i) => (
              <tr
                key={keyOf(r)}
                className={`border-b border-edge/50 last:border-0 ${flash.has(keyOf(r)) ? "animate-flashRow" : ""}`}
              >
                {fired && <td className="px-4 py-1.5 text-right font-mono text-[10px] text-dim3">{i + 1}</td>}
                <td className={`${fired ? "px-2" : "px-4"} whitespace-nowrap py-1.5 font-mono text-[11px] text-dim`}>
                  {localTime(r.evaluated_at)}
                </td>
                <td className="px-2 py-1.5 text-inkmono">{r.tracked_item}</td>
                <td className="max-w-[210px] truncate px-2 py-1.5 text-dim" title={r.market_question}>
                  {r.market_question}
                </td>
                <td className="px-2 py-1.5">
                  <span className={dirColor(r.direction)}>{arrow(r.direction)}</span>{" "}
                  <span className="font-mono text-[11px] text-dim2">{r.combination}</span>
                </td>
                <td className="px-2 py-1.5 text-right font-mono tabular-nums">
                  {r.edge ? (
                    <span className={fired ? "font-semibold text-bull" : "text-inkmono"}>{r.edge.toFixed(3)}</span>
                  ) : (
                    <span className="text-dim3">—</span>
                  )}
                </td>
                <td className="px-4 py-1.5">
                  {fired ? (
                    <span className="rounded bg-bull/[0.14] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-bull">FIRED</span>
                  ) : (
                    <span className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold ${reasonChip(r.reason)}`}>
                      {r.reason}
                    </span>
                  )}
                </td>
              </tr>
            ))}
            {canPage && (
              <tr>
                <td colSpan={fired ? 7 : 6} className="py-2 text-center font-mono text-[9.5px] text-dim3">
                  scroll for more…
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

// Fired edges, ranked by edge (highest first) — the ones that actually cleared the bar.
export function FiredFeed({ runState }: { runState: RunState }) {
  const live = LIVENESS[runState];
  return (
    <ComboTable
      title="Fired edges · ranked by edge"
      fired
      sort="edge"
      right={
        <span className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-wide" style={{ color: live.color }}>
          <span className={`h-1.5 w-1.5 rounded-full ${runState === "running" ? "animate-livePulse" : ""}`} style={{ background: live.color }} />
          {live.text}
        </span>
      }
    />
  );
}

// Everything that didn't clear the bar, newest first — with the rejection reason.
export function RejectedFeed() {
  return (
    <ComboTable
      title="Rejected · didn't clear the bar"
      fired={false}
      sort="recent"
      right={
        <span className="flex flex-wrap items-center gap-x-2 font-mono text-[8.5px] text-dim2">
          <span className="text-warn">disagreement</span>
          <span className="text-patt">not_price / low_cal</span>
          <span className="text-dim">no_support · too_cheap · below_edge</span>
        </span>
      }
    />
  );
}
