#!/bin/bash
# run-options-daemon.sh
# Watchdog loop to run the Morning Options Trading Daemon and auto-recover from socket/API crashes.

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_DIR"

echo "=== STARTING MORNING OPTIONS DAEMON WATCHDOG ==="
echo "Press Ctrl+C to stop the daemon and watchdog."

while true; do
    echo "[$(date)] Launching Morning Options Daemon (PAPER MODE)..."
    # Run the options morning daemon — PAPER TRADING, simulated orders.
    # This is the source of truth; deploy-skills.sh copies this same file to
    # ~/.claude/skills/options-morning-agent/scripts/ for the scheduled task
    # to run. Edit here, then re-run deploy-skills.sh to sync the scheduled copy.
    python3 -u swing-trade-signal-engine/src/options_morning_daemon.py \
        --tickers AAPL,NVDA,TSLA,MSFT,SPY \
        --max-allocation 300.0 \
        --allocation-fraction 0.20 \
        --min-dte 2 \
        --max-dte 14 \
        --min-premium 0.30 \
        --max-premium 3.00 \
        --tp 0.40 \
        --sl 0.15 \
        --max-active-positions 10 \
        --max-trades 50 \
        --ignore-time-restriction \
        --disable-drawdown-limit \
        --disable-spy-gate
        
        
    STATUS=$?
    echo "[$(date)] Options daemon process exited with status $STATUS. Auto-recovering and restarting in 15 seconds..."
    sleep 15
done
