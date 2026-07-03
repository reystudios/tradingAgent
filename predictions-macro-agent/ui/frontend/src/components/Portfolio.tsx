import { useState } from "react";
import { Area, AreaChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { getPortfolio, getSeries, Portfolio as P, Series, Window } from "../api";
import { money, pct, signedMoney, useCountUp, usePoll } from "../lib";
import { Panel, Segmented } from "./Panel";

const WINDOWS: Window[] = ["1D", "1W", "1M", "ALL"];
const HEROES = ["A", "B", "C"] as const;
type Hero = (typeof HEROES)[number];

export function Portfolio() {
  const [win, setWin] = useState<Window>("ALL");
  const [hero, setHero] = useState<Hero>("A");
  const { data: p } = usePoll(getPortfolio, 3000);
  const { data: s } = usePoll(() => getSeries(win), 3000, [win]);

  return (
    <Panel
      title={
        <span className="flex items-center gap-2">
          PORTFOLIO
          <span className="rounded bg-panel2 px-1.5 py-0.5 text-[9px] tracking-normal text-dim2">paper · pre-fee</span>
        </span>
      }
      className="shadow-hero"
      right={
        <div className="flex items-center gap-2">
          <Segmented options={HEROES} value={hero} onChange={setHero} size="xs" />
          <Segmented options={WINDOWS} value={win} onChange={setWin} size="xs" />
        </div>
      }
    >
      {hero === "A" && <HeroA p={p} s={s} />}
      {hero === "B" && <HeroB p={p} s={s} />}
      {hero === "C" && <HeroC p={p} s={s} />}
    </Panel>
  );
}

/* ----------------------------------------------------------------- hero layouts */
function HeroA({ p, s }: { p: P | null; s: Series | null }) {
  return (
    <div className="grid grid-cols-1 gap-5 md:grid-cols-[1fr_1.9fr]">
      <div className="flex flex-col">
        <EquityBig value={p?.equity ?? 0} size={42} />
        <RealizedChip p={p} />
        <StatList p={p} />
      </div>
      <div className="flex min-h-[220px] flex-col gap-3">
        <div className="min-h-[150px] flex-1">
          <EquityChart s={s} />
        </div>
        <ActivityBars s={s} />
      </div>
    </div>
  );
}

function HeroB({ p, s }: { p: P | null; s: Series | null }) {
  return (
    <div className="flex flex-col gap-4">
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-5">
        <StatCard label="Equity" value={money(p?.equity ?? 0)} accent />
        <StatCard label="Realized P/L" value={signedMoney(p?.realized_pnl ?? 0)} tone={(p?.realized_pnl ?? 0) >= 0 ? "bull" : "bear"} />
        <StatCard label="Available" value={money(p?.available ?? 0)} />
        <StatCard label="Open exposure" value={money(p?.open_exposure ?? 0)} />
        <StatCard label="Committed today" value={money(p?.committed_today ?? 0)} />
      </div>
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-[1.8fr_1fr]">
        <div className="h-[190px]">
          <EquityChart s={s} />
        </div>
        <div className="flex flex-col gap-3">
          <div className="h-[120px]">
            <CommittedChart s={s} />
          </div>
          <ActivityBars s={s} />
        </div>
      </div>
    </div>
  );
}

function HeroC({ p, s }: { p: P | null; s: Series | null }) {
  return (
    <div className="flex flex-col items-center gap-4">
      <div className="flex flex-col items-center">
        <EquityBig value={p?.equity ?? 0} size={48} center />
        <RealizedChip p={p} center />
      </div>
      <div className="h-[210px] w-full">
        <EquityChart s={s} committed />
      </div>
      <div className="flex flex-wrap justify-center gap-x-6 gap-y-1.5 text-[13px]">
        <InlineStat label="Available" value={money(p?.available ?? 0)} />
        <InlineStat label="Open exposure" value={money(p?.open_exposure ?? 0)} />
        <InlineStat label="Committed today" value={money(p?.committed_today ?? 0)} />
        <InlineStat label="Trades" value={String(p?.trades.total_trades ?? 0)} />
      </div>
    </div>
  );
}

/* ----------------------------------------------------------------- pieces */
function EquityBig({ value, size, center }: { value: number; size: number; center?: boolean }) {
  const v = useCountUp(value);
  return (
    <div className={center ? "text-center" : ""}>
      <div className="font-mono text-[9.5px] font-semibold uppercase tracking-[0.13em] text-dim">Equity</div>
      <div className="mt-1 font-mono font-semibold text-ink tabular-nums" style={{ fontSize: size }}>
        {money(v)}
      </div>
    </div>
  );
}

function RealizedChip({ p, center }: { p: P | null; center?: boolean }) {
  const r = p?.realized_pnl ?? 0;
  const up = r >= 0;
  return (
    <div className={`mt-2 ${center ? "flex justify-center" : ""}`}>
      <span
        className={`inline-flex items-center gap-1.5 rounded-md px-2 py-1 font-mono text-[12.5px] font-semibold ${
          up ? "bg-bull/[0.12] text-bull" : "bg-bear/[0.12] text-bear"
        }`}
      >
        {up ? "▲" : "▼"} {signedMoney(r)} <span className="opacity-80">({pct(p?.realized_pnl_pct ?? 0)})</span>
        <span className="font-sans text-dim">realized</span>
      </span>
    </div>
  );
}

function StatList({ p }: { p: P | null }) {
  const rows: [string, string, string?][] = [
    ["Available", money(p?.available ?? 0)],
    ["Open exposure", money(p?.open_exposure ?? 0)],
    ["Max drawdown", money(p?.max_drawdown ?? 0), (p?.max_drawdown ?? 0) > 0 ? "text-bear" : "text-inkmono"],
    ["Fees paid", money(p?.fees_total ?? 0), "text-warn"],
    ["Trades", String(p?.trades.total_trades ?? 0)],
  ];
  return (
    <dl className="mt-5 space-y-2 border-t border-edge pt-4 text-[13px]">
      {rows.map(([k, v, cls]) => (
        <div key={k} className="flex justify-between">
          <dt className="text-dim">{k}</dt>
          <dd className={`font-mono tabular-nums ${cls ?? "text-inkmono"}`}>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function StatCard({ label, value, tone, accent }: { label: string; value: string; tone?: "bull" | "bear"; accent?: boolean }) {
  const color = tone === "bull" ? "text-bull" : tone === "bear" ? "text-bear" : accent ? "text-accent" : "text-ink";
  return (
    <div className="rounded-xl border border-edge bg-panel2 px-3 py-2.5">
      <div className="font-mono text-[9.5px] font-semibold uppercase tracking-[0.1em] text-dim">{label}</div>
      <div className={`mt-1 font-mono text-[17px] font-semibold tabular-nums ${color}`}>{value}</div>
    </div>
  );
}

function InlineStat({ label, value }: { label: string; value: string }) {
  return (
    <span>
      <span className="text-dim">{label} </span>
      <span className="font-mono text-inkmono tabular-nums">{value}</span>
    </span>
  );
}

/* ----------------------------------------------------------------- charts */
const tooltip = {
  contentStyle: { background: "#16131f", border: "1px solid #2c2640", borderRadius: 10, fontSize: 12 },
  labelStyle: { color: "#9d93b5" },
};

function EquityChart({ s, committed }: { s: Series | null; committed?: boolean }) {
  const data = (s?.equity ?? []).map((e, i) => ({ t: e.t, v: e.v, c: s?.committed?.[i]?.v }));
  return (
    <ResponsiveContainer width="100%" height="100%">
      <AreaChart data={data} margin={{ top: 6, right: 8, left: 0, bottom: 0 }}>
        <defs>
          <linearGradient id="eqFill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#a78bfa" stopOpacity={0.32} />
            <stop offset="55%" stopColor="#a855f7" stopOpacity={0.1} />
            <stop offset="100%" stopColor="#f472b6" stopOpacity={0} />
          </linearGradient>
          <linearGradient id="eqStroke" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0%" stopColor="#a78bfa" />
            <stop offset="100%" stopColor="#f472b6" />
          </linearGradient>
        </defs>
        <YAxis hide domain={["dataMin", "dataMax"]} />
        <XAxis dataKey="t" hide />
        <Tooltip {...tooltip} formatter={(v: number, n: string) => [money(v), n === "c" ? "committed" : "equity"]} />
        {committed && (
          <Area type="monotone" dataKey="c" stroke="#fbbf24" strokeWidth={1.7} strokeDasharray="4 4" strokeOpacity={0.72} fill="transparent" dot={false} />
        )}
        <Area
          type="monotone"
          dataKey="v"
          stroke="url(#eqStroke)"
          strokeWidth={2.4}
          fill="url(#eqFill)"
          dot={false}
          activeDot={{ r: 3.6, fill: "#f472b6", stroke: "#f472b6" }}
        />
      </AreaChart>
    </ResponsiveContainer>
  );
}

function CommittedChart({ s }: { s: Series | null }) {
  return (
    <ResponsiveContainer width="100%" height="100%">
      <AreaChart data={s?.committed ?? []} margin={{ top: 6, right: 8, left: 0, bottom: 0 }}>
        <defs>
          <linearGradient id="cmFill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#fbbf24" stopOpacity={0.22} />
            <stop offset="100%" stopColor="#fbbf24" stopOpacity={0} />
          </linearGradient>
        </defs>
        <YAxis hide domain={[0, "dataMax"]} />
        <XAxis dataKey="t" hide />
        <Tooltip {...tooltip} formatter={(v: number) => [money(v), "committed"]} />
        <Area type="monotone" dataKey="v" stroke="#fbbf24" strokeWidth={1.7} fill="url(#cmFill)" dot={false} />
      </AreaChart>
    </ResponsiveContainer>
  );
}

function ActivityBars({ s }: { s: Series | null }) {
  const a = s?.activity ?? [];
  const max = Math.max(1, ...a.map((x) => x.evaluated));
  const fired = a.reduce((n, x) => n + x.fired, 0);
  const evaluated = a.reduce((n, x) => n + x.evaluated, 0);
  return (
    <div>
      <div className="mb-1 flex items-center justify-between font-mono text-[9.5px] uppercase tracking-[0.13em] text-dim">
        <span>Activity</span>
        <span>
          <span className="text-accent">{fired} fired</span> / {evaluated} eval
        </span>
      </div>
      <div className="flex h-9 items-end gap-[2px]">
        {a.length === 0 && <span className="self-center font-mono text-[10px] text-dim2">awaiting cycles…</span>}
        {a.map((x, i) => (
          <div key={i} className="relative flex-1" title={`${x.fired}/${x.evaluated}`}>
            <div className="w-full rounded-sm bg-track" style={{ height: `${(x.evaluated / max) * 36}px` }} />
            {x.fired > 0 && (
              <div
                className="absolute bottom-0 w-full rounded-sm bg-accent"
                style={{ height: `${(x.fired / max) * 36}px` }}
              />
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
