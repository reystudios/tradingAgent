import { RunState } from "../api";

const META: Record<RunState, { label: string; color: string; bg: string; border: string }> = {
  running: { label: "RUNNING", color: "#34d399", bg: "rgba(52,211,153,0.13)", border: "rgba(52,211,153,0.30)" },
  paused: { label: "PAUSED", color: "#fbbf24", bg: "rgba(251,191,36,0.13)", border: "rgba(251,191,36,0.30)" },
  stopped: { label: "STOPPED", color: "#f87171", bg: "rgba(248,113,113,0.13)", border: "rgba(248,113,113,0.30)" },
};

// Status pill + Start/Pause. Stop is intentionally NOT here — it closes the app, so it lives
// as the separate ✕ corner action (see TopBar).
export function RunControl({
  state,
  busy,
  onStart,
  onPause,
}: {
  state: RunState;
  busy: boolean;
  onStart: () => void;
  onPause: () => void;
}) {
  const m = META[state];
  const running = state === "running";
  const disabled = busy || state === "stopped";
  return (
    <div className="flex items-center gap-2 rounded-[11px] border border-edge bg-[#16131f] py-[5px] pl-2.5 pr-1.5">
      <span
        className="flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 font-mono text-[10.5px] font-semibold tracking-[0.08em]"
        style={{ color: m.color, background: m.bg, border: `1px solid ${m.border}` }}
      >
        <span
          className={`h-1.5 w-1.5 rounded-full ${running ? "animate-pulseDot" : ""}`}
          style={{ background: m.color }}
        />
        {m.label}
      </span>
      <span className="h-4 w-px bg-edge" />
      <Btn active={running} disabled={disabled} color="#34d399" glyph="▶" label="Start" onClick={onStart} />
      <Btn active={state === "paused"} disabled={disabled} color="#fbbf24" glyph="❚❚" label="Pause" onClick={onPause} />
    </div>
  );
}

function Btn({
  active,
  disabled,
  color,
  glyph,
  label,
  onClick,
}: {
  active: boolean;
  disabled: boolean;
  color: string;
  glyph: string;
  label: string;
  onClick: () => void;
}) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      className="flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-[11px] font-semibold transition-all disabled:opacity-50"
      style={active ? { background: color, color: "#0c0a14" } : { color: "#9d93b5", background: "transparent" }}
    >
      <span style={{ color: active ? "#0c0a14" : color }}>{glyph}</span>
      {label}
    </button>
  );
}
