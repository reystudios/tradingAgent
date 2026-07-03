"""
Generates one launchd plist per trigger slot from a single template, so all six
stay consistent. Writes them to <repo>/launchd_plists/ for review — does NOT
touch ~/Library/LaunchAgents or call launchctl itself. Prints the exact copy +
launchctl commands to run manually once you've reviewed the generated files.

Usage: python -m scheduler.generate_launchd_plists
"""

from __future__ import annotations

import os
import shutil
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC_DIR = os.path.join(REPO_ROOT, "src")
VENV_PYTHON = os.path.join(REPO_ROOT, ".venv", "bin", "python")
OUTPUT_DIR = os.path.join(REPO_ROOT, "output")
PLIST_OUTPUT_DIR = os.path.join(REPO_ROOT, "launchd_plists")
LABEL_PREFIX = "com.tradingagent"

# (slot name, hour, minute) — America/New_York, Mon-Fri (Weekday 1-5 in launchd's
# StartCalendarInterval, where 0=Sunday).
SLOT_SCHEDULE = [
    ("pre_market", 7, 0),
    ("market_open", 9, 30),
    ("mid_morning", 9, 45),
    ("midday", 12, 0),
    ("power_hour", 15, 0),
    ("market_close", 16, 5),
]

PLIST_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>{label}</string>
    <key>ProgramArguments</key>
    <array>
        <string>{python}</string>
        <string>-m</string><string>scheduler.dispatch</string>
        <string>--slot</string><string>{slot}</string>
    </array>
    <key>WorkingDirectory</key><string>{src_dir}</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>TRADING_MODE</key><string>dry_run</string>
        <key>PATH</key><string>{node_bin_dir}:/usr/bin:/bin:/usr/local/bin</string>
    </dict>
    <key>StartCalendarInterval</key>
    <dict>
        <key>Hour</key><integer>{hour}</integer>
        <key>Minute</key><integer>{minute}</integer>
    </dict>
    <key>StandardOutPath</key><string>{log_path}</string>
    <key>StandardErrorPath</key><string>{log_path}</string>
</dict>
</plist>
"""


def _find_node_bin_dir() -> str:
    node_path = shutil.which("node")
    if node_path:
        return os.path.dirname(node_path)
    print(
        "[generate_launchd_plists] WARNING: could not locate `node` on PATH. "
        "Live strategies that connect via MCP (npx mcp-remote) will fail under launchd "
        "unless you manually fix the PATH in the generated plists.",
        file=sys.stderr,
    )
    return "/usr/local/bin"


def generate() -> None:
    node_bin_dir = _find_node_bin_dir()
    os.makedirs(PLIST_OUTPUT_DIR, exist_ok=True)

    generated = []
    for slot, hour, minute in SLOT_SCHEDULE:
        label = f"{LABEL_PREFIX}.{slot}"
        plist_content = PLIST_TEMPLATE.format(
            label=label,
            python=VENV_PYTHON,
            slot=slot,
            src_dir=SRC_DIR,
            node_bin_dir=node_bin_dir,
            hour=hour,
            minute=minute,
            log_path=os.path.join(OUTPUT_DIR, f"launchd_{slot}.log"),
        )
        plist_path = os.path.join(PLIST_OUTPUT_DIR, f"{label}.plist")
        with open(plist_path, "w") as f:
            f.write(plist_content)
        generated.append((label, plist_path))
        print(f"[generate_launchd_plists] Wrote {plist_path}")

    print("\nReview the generated plists, then install each with:\n")
    for label, plist_path in generated:
        dest = f"~/Library/LaunchAgents/{label}.plist"
        print(f"  cp {plist_path} {dest}")
        print(f"  launchctl load -w {dest}")
        print()
    print("To disable a slot later: launchctl unload ~/Library/LaunchAgents/<label>.plist")
    print("(or delete/move the file out of ~/Library/LaunchAgents).")


if __name__ == "__main__":
    generate()
