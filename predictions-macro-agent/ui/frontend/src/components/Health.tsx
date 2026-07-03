import { getHealth, Health as HealthRow } from "../api";
import { fmtAge, usePoll } from "../lib";
import { Panel } from "./Panel";

const ORDER = ["quant", "sentiment", "buzz", "calendar", "history", "resolver", "master"];

const ageOf = (iso: string | null) => {
  if (!iso) return null;
  const ms = Date.now() - new Date(iso.replace(" ", "T") + (iso.endsWith("Z") ? "" : "Z")).getTime();
  return Math.max(0, Math.round(ms / 1000));
};

// Daemon health strip: one card per daemon with a ping-ringed status dot; healthy dots pulse.
export function Health() {
  const { data } = usePoll(getHealth, 3000);
  const rows = (data ?? []).slice().sort((a, b) => ORDER.indexOf(a.agent) - ORDER.indexOf(b.agent));

  return (
    <Panel
      title="Daemon health"
      right={
        <div className="flex items-center gap-3 font-mono text-[9.5px] uppercase tracking-wide text-dim">
          <Legend color="#34d399" label="ok" />
          <Legend color="#fbbf24" label="stale" />
          <Legend color="#f87171" label="error" />
        </div>
      }
    >
      {rows.length === 0 ? (
        <span className="text-sm text-dim">no daemons have reported yet</span>
      ) : (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-7">
          {rows.map((a) => (
            <Card key={a.agent} row={a} />
          ))}
        </div>
      )}
    </Panel>
  );
}

function Legend({ color, label }: { color: string; label: string }) {
  return (
    <span className="flex items-center gap-1">
      <span className="h-1.5 w-1.5 rounded-full" style={{ background: color }} /> {label}
    </span>
  );
}

function Card({ row }: { row: HealthRow }) {
  const state =
    row.status === "erroring" ? "error" : row.status === "stopped" ? "idle" : row.stale ? "stale" : "ok";
  const c = { ok: "#34d399", stale: "#fbbf24", error: "#f87171", idle: "#6b6285" }[state];
  const border =
    state === "error" ? "border-bear/40 bg-bear/[0.06]" : state === "stale" ? "border-warn/30 bg-warn/[0.05]" : "border-edge bg-panel2";
  const healthy = state === "ok";
  const beat = ageOf(row.last_beat);
  const sig = ageOf(row.last_signal_at);

  return (
    <div className={`rounded-xl border px-3 py-2.5 ${border}`}>
      <div className="flex items-center justify-between">
        <span className="font-mono text-[10.5px] font-semibold uppercase tracking-wide text-inkmono">{row.agent}</span>
        <span className="relative flex h-2 w-2">
          {healthy && (
            <span className="absolute inset-0 rounded-full animate-pingRing" style={{ background: c }} />
          )}
          <span className={`relative h-2 w-2 rounded-full ${healthy ? "animate-pulseDot" : ""}`} style={{ background: c }} />
        </span>
      </div>
      <div className="mt-1.5 text-[12px] font-medium capitalize" style={{ color: c }}>
        {row.status ?? "—"}
      </div>
      <div className="mt-0.5 font-mono text-[10px] text-dim2">
        beat {beat != null ? fmtAge(beat) : "—"} · sig {sig != null ? fmtAge(sig) : "—"}
      </div>
    </div>
  );
}
