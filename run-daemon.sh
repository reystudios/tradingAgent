#!/bin/bash
# run-daemon.sh
# Infinite loop watchdog to keep the Morning Scalp Daemon alive and auto-recover from network/socket crashes.

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_DIR"

echo "=== STARTING MORNING SCALP DAEMON WATCHDOG ==="
echo "Press Ctrl+C to stop the daemon and watchdog."

while true; do
    echo "[$(date)] Launching Morning Scalp Daemon..."
    # Run the daemon. You can add or remove arguments here.
    python3 -u swing-trade-signal-engine/src/morning_scalp_daemon.py \
        --strategy bb_scalper \
        --tickers "SOXL,NVDA,AAPL,TSLA,MSFT,META,PLTR,AMD,GOOGL,COIN,NFLX" \
        --max-trades-per-day 50 \
        --allocation-fraction 0.85 \
        --ignore-time-restriction
        
    STATUS=$?
    echo "[$(date)] Daemon process exited with status $STATUS. Auto-recovering and restarting in 15 seconds..."
    sleep 15
done
