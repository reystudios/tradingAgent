#!/bin/bash
# run-afternoon-scalp.sh
# Watchdog loop that runs the Bollinger Band Mean-Reversion Scalper between 10:30 AM and 4:00 PM ET.

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_DIR"

echo "=== STARTING AFTERNOON STOCK SCALP WATCHDOG ==="
echo "Press Ctrl+C to stop the daemon and watchdog."

while true; do
    CURRENT_HOUR=$(date +%H)
    CURRENT_MIN=$(date +%M)
    TIME_VAL=$((10#$CURRENT_HOUR * 100 + 10#$CURRENT_MIN))
    
    # Only run entries/scans in the afternoon block: 10:30 AM to 4:00 PM ET
    if [ $TIME_VAL -ge 1030 ] && [ $TIME_VAL -lt 1600 ]; then
        echo "[$(date)] Launching Afternoon Bollinger Band Scalper..."
        python3 -u swing-trade-signal-engine/src/morning_scalp_daemon.py \
            --tickers "TQQQ,SOXL" \
            --strategy bb_scalper \
            --ignore-time-restriction \
            --max-trades-per-day 5 \
            --profit-target 0.8 \
            --stop-loss 0.5 \
            --allocation-fraction 0.3 \
            --live
    else
        echo "[$(date)] Outside afternoon window (10:30 AM - 4:00 PM ET). Watchdog sleeping 60 seconds..."
        sleep 30
    fi
    
    sleep 30
done
