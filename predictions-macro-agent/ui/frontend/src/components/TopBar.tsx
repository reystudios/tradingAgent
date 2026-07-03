import { Config, RunState } from "../api";
import { money } from "../lib";
import { RunControl } from "./RunControl";

const LIVENESS: Record<RunState, { text: string; color: string }> = {
  running: { text: "live", color: "#a78bfa" },
  paused: { text: "feed paused", color: "#fbbf24" },
  stopped: { text: "agent stopped", color: "#f87171" },
};

export function TopBar({
  config,
  clock,
  runState,
  busy,
  onStart,
  onPause,
  onRequestClose,
  onLlm,
}: {
  config: Config | null;
  clock: string;
  runState: RunState;
  busy: boolean;
  onStart: () => void;
  onPause: () => void;
  onRequestClose: () => void;
  onLlm: (p: "claude" | "gemini") => void;
}) {
  const dry = config?.dry_run ?? true;
  const live = LIVENESS[runState];

  return (
    <header
      className="sticky top-0 z-30 flex flex-wrap items-center justify-between gap-y-3 border-b border-edge px-1 py-3.5"
      style={{ background: "rgba(12,10,20,0.86)", backdropFilter: "blur(10px)" }}
    >
      {/* Left — brand */}
      <div className="flex items-center gap-3">
        <span
          className="flex h-[30px] w-[30px] items-center justify-center rounded-lg text-[15px] text-[#0c0a14]"
          style={{ background: "linear-gradient(135deg,#a78bfa,#f472b6)" }}
        >
          ◈
        </span>
        <div>
          <div className="text-base font-semibold leading-tight text-ink">Macro Edge Agent</div>
          <div className="font-mono text-[10.5px] tracking-[0.04em] text-dim">KALSHI · MULTI-DAEMON COCKPIT</div>
        </div>
      </div>

      {/* Right cluster */}
      <div className="flex flex-wrap items-center gap-3">
        <RunControl state={runState} busy={busy} onStart={onStart} onPause={onPause} />

        {config && (
          <div className="hidden items-center gap-2.5 rounded-[10px] border border-edge bg-[#16131f] px-3 py-1.5 font-mono text-[11.5px] text-dim lg:flex">
            <Chip label="bankroll" value={money(config.bankroll_usd)} />
            <Chip label="max bet" value={money(config.max_bet_usd)} />
            <Chip label="edge ≥" value={config.edge_threshold.toFixed(2)} />
            <Chip label="conf ≥" value={config.confidence_floor.toFixed(2)} />
          </div>
        )}

        <LlmToggle config={config} onLlm={onLlm} />

        {dry ? (
          <span className="flex items-center gap-1.5 rounded-lg bg-warn/[0.14] px-2.5 py-1.5 font-mono text-[10.5px] font-semibold tracking-wide text-warn">
            <span className="h-1.5 w-1.5 rounded-full bg-warn animate-pulseDot" /> DRY RUN
          </span>
        ) : (
          <span className="flex items-center gap-1.5 rounded-lg bg-bear/[0.14] px-2.5 py-1.5 font-mono text-[10.5px] font-semibold tracking-wide text-bear">
            <span className="h-1.5 w-1.5 rounded-full bg-bear animate-pulseDot" /> LIVE
          </span>
        )}

        <div className="text-right">
          <div className="font-mono text-[15px] font-semibold leading-tight text-ink tabular-nums">{clock}</div>
          <div className="font-mono text-[10px] tracking-wide" style={{ color: live.color }}>
            <span
              className={`mr-1 inline-block h-1.5 w-1.5 rounded-full align-middle ${runState === "running" ? "animate-livePulse" : ""}`}
              style={{ background: live.color }}
            />
            {live.text}
          </div>
        </div>

        <button
          onClick={onRequestClose}
          title="Stop agent & close cockpit"
          aria-label="Stop agent & close cockpit"
          className="flex h-[34px] w-[34px] items-center justify-center rounded-[9px] border border-edge bg-[#16131f] text-[15px] text-dim transition-colors hover:border-bear/40 hover:bg-bear/[0.12] hover:text-bear"
        >
          ✕
        </button>
      </div>
    </header>
  );
}

function Chip({ label, value }: { label: string; value: string }) {
  return (
    <span className="whitespace-nowrap">
      {label} <span className="text-ink">{value}</span>
    </span>
  );
}

function LlmToggle({ config, onLlm }: { config: Config | null; onLlm: (p: "claude" | "gemini") => void }) {
  const current = config?.llm_provider ?? "claude";
  const opt = (p: "claude" | "gemini", label: string, has: boolean) => {
    const active = current === p;
    return (
      <button
        key={p}
        disabled={!has}
        onClick={() => onLlm(p)}
        title={has ? `${label} key active` : `${label} key missing`}
        className="relative flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-[11px] font-semibold transition-colors disabled:cursor-not-allowed"
        style={
          active
            ? { background: "linear-gradient(135deg,#a78bfa,#f472b6)", color: "#0c0a14" }
            : { color: has ? "#9d93b5" : "#574d70" }
        }
      >
        <span className={`h-1.5 w-1.5 rounded-full`} style={{ background: has ? "#34d399" : "#574d70" }} />
        {label}
      </button>
    );
  };
  return (
    <div className="flex items-center gap-0.5 rounded-lg border border-edge bg-[#16131f] p-0.5">
      {opt("claude", "Claude", !!config?.has_claude_key)}
      {opt("gemini", "Gemini", !!config?.has_gemini_key)}
    </div>
  );
}
