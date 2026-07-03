import { useEffect, useRef, useState } from "react";

// Poll `fn` every `ms`, re-running when `deps` change. The whole dashboard is built on this.
export function usePoll<T>(
  fn: () => Promise<T>,
  ms = 3000,
  deps: unknown[] = []
): { data: T | null; error: unknown } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const fnRef = useRef(fn);
  fnRef.current = fn;

  useEffect(() => {
    let alive = true;
    const run = async () => {
      try {
        const d = await fnRef.current();
        if (alive) setData(d);
      } catch (e) {
        if (alive) setError(e);
      }
    };
    run();
    const id = setInterval(run, ms);
    return () => {
      alive = false;
      clearInterval(id);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ms, ...deps]);

  return { data, error };
}

// Animate a number toward `target` — used for the big money readouts so they roll on change.
export function useCountUp(target: number, ms = 500): number {
  const [v, setV] = useState(target);
  const from = useRef(target);
  useEffect(() => {
    const start = performance.now();
    const a = from.current;
    let raf = 0;
    const step = (t: number) => {
      const k = Math.min(1, (t - start) / ms);
      setV(a + (target - a) * k);
      if (k < 1) raf = requestAnimationFrame(step);
      else from.current = target;
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [target, ms]);
  return v;
}

export const money = (n: number) =>
  n.toLocaleString("en-US", { style: "currency", currency: "USD" });
export const signedMoney = (n: number) => (n >= 0 ? "+" : "") + money(n);
export const pct = (n: number) => `${n >= 0 ? "+" : ""}${n.toFixed(2)}%`;
export const localTime = (utc: string) =>
  new Date((utc || "").replace(" ", "T") + (utc?.endsWith("Z") ? "" : "Z")).toLocaleTimeString();
export const fmtAge = (s: number) =>
  s < 60 ? `${s}s` : s < 3600 ? `${Math.round(s / 60)}m` : `${Math.round(s / 3600)}h`;

export const dirColor = (d: string | null) =>
  d === "bullish" ? "text-bull" : d === "bearish" ? "text-bear" : "text-dim";
