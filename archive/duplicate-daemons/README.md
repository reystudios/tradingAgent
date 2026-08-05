# Archived: duplicate options_morning_daemon.py

Moved here 2026-07-22. This repo previously had two divergent copies of the options
morning daemon writing to the same state directory
(`~/.claude/skills/options-morning-agent/state`):

- `~/.claude/skills/options-morning-agent/scripts/options_morning_daemon.py` — the copy
  actually invoked by the scheduled task (`scheduled-tasks/options-morning-run/SKILL.md`)
  and by `run-options-daemon.sh`. **This is now the single canonical copy.**
- `swing-trade-signal-engine/src/options_morning_daemon.py` (this file) — a second copy
  with an added VWAP-distance gate, tighter RSI thresholds, an AraAI ML prediction layer,
  and different strike-selection logic, none of which had ever run against real fills.
  Built during the same "add more refinement logic" period that preceded the 07-07→07-09
  losing streak.

Kept here for reference in case any of its specific improvements (VWAP gate, RSI
thresholds) are worth shadow-testing and porting into the canonical copy later — do not
run it directly, since it's no longer wired to `run-options-daemon.sh` and will drift out
of sync with the canonical copy's bugfixes (e.g. the consecutive-loss-breaker fix applied
2026-07-22).
