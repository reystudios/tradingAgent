import { ReactNode } from "react";

// Elevated card surface — the unit of section separation in the cockpit. Dark panel on the
// near-black base with a subtle edge border and drop shadow.
export function Panel({
  title,
  right,
  children,
  className = "",
  bodyClass = "p-4",
}: {
  title?: ReactNode;
  right?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClass?: string;
}) {
  return (
    <section className={`rounded-2xl border border-edge bg-panel shadow-panel ${className}`}>
      {title && (
        <header className="flex items-center justify-between gap-3 border-b border-edge px-4 py-3">
          <h2 className="font-mono text-[10.5px] font-semibold uppercase tracking-[0.13em] text-dim">
            {title}
          </h2>
          {right}
        </header>
      )}
      <div className={bodyClass}>{children}</div>
    </section>
  );
}

// Small segmented toggle used across the top bar and portfolio hero.
export function Segmented<T extends string>({
  options,
  value,
  onChange,
  size = "sm",
}: {
  options: readonly T[];
  value: T;
  onChange: (v: T) => void;
  size?: "sm" | "xs";
}) {
  const pad = size === "xs" ? "px-2 py-[3px] text-[10.5px]" : "px-2.5 py-1 text-[11px]";
  return (
    <div className="flex items-center gap-0.5 rounded-lg border border-edge bg-[#16131f] p-0.5">
      {options.map((o) => (
        <button
          key={o}
          onClick={() => onChange(o)}
          className={`rounded-md font-mono font-semibold uppercase tracking-wide transition-colors ${pad} ${
            value === o ? "bg-accent/[0.16] text-accent" : "text-dim hover:text-ink"
          }`}
        >
          {o}
        </button>
      ))}
    </div>
  );
}
