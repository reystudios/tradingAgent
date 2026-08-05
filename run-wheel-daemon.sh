#!/bin/bash
# run-wheel-daemon.sh
# Watchdog loop to run Strategy 2 (Synthetic Wheel / Options Income) in Paper Mode.

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_DIR"

echo "=== STARTING SYNTHETIC WHEEL OPTIONS INCOME DAEMON WATCHDOG ==="
echo "Press Ctrl+C to stop the daemon and watchdog."

while true; do
    echo "[$(date)] Launching Synthetic Wheel Options Income Daemon (PAPER MODE)..."
    python3 -u swing-trade-signal-engine/src/morning_scalp_daemon.py \
        --strategy synthetic_wheel \
        --tickers "SOXL,NVDA,AAPL,TSLA,MSFT,META,AMD,PLTR,GOOGL" \
        --max-trades-per-day 50 \
        --allocation-fraction 0.85 \
        --max-alloc-per-ticker 1000.0 \
        --ignore-time-restriction
        
    STATUS=$?
    echo "[$(date)] Wheel daemon process exited with status $STATUS. Auto-recovering and restarting in 15 seconds..."
    sleep 15
done
