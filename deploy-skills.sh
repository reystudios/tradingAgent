#!/bin/bash
# deploy-skills.sh
# Installation and deployment utility for Project Genesis + Exodus & Options Morning Agent Claude Code Skills.
# Copies files from the Git repository to the Claude Code configuration folders.

set -e

# Target Directories
CLAUDE_DIR="$HOME/.claude"
SKILLS_DEST="$CLAUDE_DIR/skills/genesis-exodus-scanner"
SCAN_DEST="$CLAUDE_DIR/scheduled-tasks/genesis-exodus-scan"
CHECK_DEST="$CLAUDE_DIR/scheduled-tasks/genesis-quick-check"

OPTIONS_DEST="$CLAUDE_DIR/skills/options-morning-agent"
OPTIONS_RUN_DEST="$CLAUDE_DIR/scheduled-tasks/options-morning-run"

# Source Directories (Local Repo)
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILLS_SRC="$REPO_DIR/skills/genesis-exodus-scanner"
SCAN_SRC="$REPO_DIR/scheduled-tasks/genesis-exodus-scan"
CHECK_SRC="$REPO_DIR/scheduled-tasks/genesis-quick-check"

OPTIONS_SRC="$REPO_DIR/skills/options-morning-agent"
OPTIONS_RUN_SRC="$REPO_DIR/scheduled-tasks/options-morning-run"

echo "=== DEPLOYING CLAUDE CODE SKILLS ==="

# 1. Create target directories for Genesis + Exodus
mkdir -p "$SKILLS_DEST/scripts"
mkdir -p "$SKILLS_DEST/references"
mkdir -p "$SKILLS_DEST/state/cache"
mkdir -p "$SCAN_DEST"
mkdir -p "$CHECK_DEST"

# 2. Create target directories for Options Morning Agent
mkdir -p "$OPTIONS_DEST/scripts/data"
mkdir -p "$OPTIONS_DEST/scripts/agents"
mkdir -p "$OPTIONS_DEST/state"
mkdir -p "$OPTIONS_RUN_DEST"

# 3. Backup existing fmp.env if present
ENV_BACKUP="/tmp/fmp.env.bak"
if [ -f "$SKILLS_DEST/state/fmp.env" ]; then
    echo "Backing up FMP API Key..."
    cp "$SKILLS_DEST/state/fmp.env" "$ENV_BACKUP"
fi

# 4. Copy Skill contents
echo "Deploying Genesis skills config and scripts..."
cp -R "$SKILLS_SRC/" "$SKILLS_DEST/"

# Restore fmp.env if it was backed up
if [ -f "$ENV_BACKUP" ]; then
    echo "Restoring FMP API Key..."
    cp "$ENV_BACKUP" "$SKILLS_DEST/state/fmp.env"
    rm "$ENV_BACKUP"
fi

# 5. Copy Options Skill contents & copy dependencies from local workspace
echo "Deploying Options skills config and scripts..."
cp "$OPTIONS_SRC/SKILL.md" "$OPTIONS_DEST/SKILL.md"
cp "$REPO_DIR/swing-trade-signal-engine/src/options_morning_daemon.py" "$OPTIONS_DEST/scripts/options_morning_daemon.py"
cp "$REPO_DIR/swing-trade-signal-engine/src/data/robinhood_mcp_client.py" "$OPTIONS_DEST/scripts/data/robinhood_mcp_client.py"
cp "$REPO_DIR/swing-trade-signal-engine/src/agents/head_agent.py" "$OPTIONS_DEST/scripts/agents/head_agent.py"

# 6. Copy Scheduled Tasks
echo "Deploying scheduled tasks..."
cp -R "$SCAN_SRC/" "$SCAN_DEST/"
cp -R "$CHECK_SRC/" "$CHECK_DEST/"
cp "$OPTIONS_RUN_SRC/SKILL.md" "$OPTIONS_RUN_DEST/SKILL.md"

# 7. Make script files executable
chmod +x "$SKILLS_DEST/scripts/"*.py
chmod +x "$OPTIONS_DEST/scripts/"options_morning_daemon.py

echo "=== DEPLOYMENT COMPLETED SUCCESSFULY ==="
