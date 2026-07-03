// Confirm dialog for the ✕ corner action. Stop closes the whole cockpit, so it's gated
// behind this modal rather than firing on the first click.
export function ShutdownModal({ onCancel, onConfirm }: { onCancel: () => void; onConfirm: () => void }) {
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      style={{ background: "rgba(6,5,12,0.72)", backdropFilter: "blur(4px)" }}
      onClick={onCancel}
    >
      <div
        className="w-[380px] max-w-full rounded-2xl border border-edge bg-[#16131f] p-[22px] shadow-modal"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-3">
          <span
            className="flex h-[34px] w-[34px] items-center justify-center rounded-lg text-bear"
            style={{ background: "rgba(248,113,113,0.12)" }}
          >
            ■
          </span>
          <h3 className="text-[15px] font-semibold text-ink">Stop agent &amp; close?</h3>
        </div>
        <p className="mt-3 text-[12.5px] leading-[1.55] text-dim">
          This shuts down every daemon, halts the edge feed, and closes the cockpit. Open
          positions are unaffected.
        </p>
        <div className="mt-5 flex justify-end gap-2.5">
          <button
            onClick={onCancel}
            className="rounded-lg border border-edge px-3.5 py-2 text-[12.5px] text-dim transition-colors hover:text-ink"
          >
            Cancel
          </button>
          <button
            onClick={onConfirm}
            className="rounded-lg px-3.5 py-2 text-[12.5px] font-semibold text-bear transition-colors"
            style={{ background: "rgba(248,113,113,0.14)", border: "1px solid rgba(248,113,113,0.32)" }}
          >
            Stop &amp; close
          </button>
        </div>
      </div>
    </div>
  );
}
