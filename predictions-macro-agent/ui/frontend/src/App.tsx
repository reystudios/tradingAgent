import { useEffect, useState } from "react";
import { getConfig, getRunState, RunState, setLlmProvider, setRunState } from "./api";
import { usePoll } from "./lib";
import { TopBar } from "./components/TopBar";
import { Portfolio } from "./components/Portfolio";
import { Risk } from "./components/Risk";
import { Health } from "./components/Health";
import { Items } from "./components/Items";
import { FiredFeed, RejectedFeed } from "./components/EdgeFeed";
import { Trades } from "./components/Trades";
import { Calibration } from "./components/Calibration";
import { Performance } from "./components/Performance";
import { ShutdownModal } from "./components/ShutdownModal";

export default function App() {
  const [cfgTick, setCfgTick] = useState(0);
  const { data: config } = usePoll(getConfig, 5000, [cfgTick]);
  const { data: rs } = usePoll(getRunState, 3000);

  const [runState, setRun] = useState<RunState>("running");
  const [busy, setBusy] = useState(false);
  const [confirmClose, setConfirmClose] = useState(false);
  const [clock, setClock] = useState("");

  // Reflect the polled run state unless we're mid-action (optimistic).
  useEffect(() => {
    if (!busy && rs?.state) setRun(rs.state);
  }, [rs?.state, busy]);

  useEffect(() => {
    const t = setInterval(() => setClock(new Date().toLocaleTimeString()), 1000);
    setClock(new Date().toLocaleTimeString());
    return () => clearInterval(t);
  }, []);

  const applyRun = async (state: RunState) => {
    setRun(state);
    setBusy(true);
    try {
      await setRunState(state);
    } catch (e) {
      console.error("setRunState failed", e);
    } finally {
      setTimeout(() => setBusy(false), 600);
    }
  };

  const onLlm = async (p: "claude" | "gemini") => {
    try {
      await setLlmProvider(p);
      setCfgTick((n) => n + 1);
    } catch (e) {
      console.error("setLlmProvider failed", e);
    }
  };

  const onConfirmClose = async () => {
    setConfirmClose(false);
    await applyRun("stopped");
    setTimeout(() => {
      try {
        window.close();
      } catch {
        /* browsers usually block scripted close — the stopped overlay covers it */
      }
    }, 400);
  };

  return (
    <div className="mx-auto max-w-[1480px] px-[22px] pb-[60px]">
      <TopBar
        config={config}
        clock={clock}
        runState={runState}
        busy={busy}
        onStart={() => applyRun("running")}
        onPause={() => applyRun("paused")}
        onRequestClose={() => setConfirmClose(true)}
        onLlm={onLlm}
      />

      <main className="mt-4 flex flex-col gap-4">
        <Portfolio />
        <Risk />
        <Health />
        <Items />
        <FiredFeed runState={runState} />
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          <RejectedFeed />
          <Trades />
        </div>
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          <Calibration />
          <Performance />
        </div>
      </main>

      {confirmClose && <ShutdownModal onCancel={() => setConfirmClose(false)} onConfirm={onConfirmClose} />}
      {runState === "stopped" && <StoppedOverlay />}
    </div>
  );
}

function StoppedOverlay() {
  return (
    <div
      className="fixed inset-0 z-40 flex items-center justify-center p-4"
      style={{ background: "rgba(6,5,12,0.82)", backdropFilter: "blur(6px)" }}
    >
      <div className="max-w-sm rounded-2xl border border-edge bg-panel p-6 text-center shadow-modal">
        <div className="mx-auto mb-3 flex h-9 w-9 items-center justify-center rounded-lg bg-bear/[0.12] text-bear">■</div>
        <div className="text-[15px] font-semibold text-ink">Cockpit stopped</div>
        <div className="mt-1.5 text-[12.5px] leading-relaxed text-dim">
          The daemons and dashboard server have been shut down. Open positions are unaffected. You can
          close this tab, or run <span className="font-mono text-inkmono">python cli.py start</span> and{" "}
          <span className="font-mono text-inkmono">cli.py ui</span> to relaunch.
        </div>
      </div>
    </div>
  );
}
