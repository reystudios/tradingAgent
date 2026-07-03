#!/usr/bin/env bash
# Setup for the Kalshi Macro Edge Agent.
set -e
cd "$(dirname "$0")"

echo "==> Python venv"
python -m venv .venv || python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate 2>/dev/null || source .venv/Scripts/activate

echo "==> Installing dependencies"
python.exe -m pip install --upgrade pip
pip install -r requirements.txt

echo "==> .env"
if [ ! -f .env ]; then
  cp .env.example .env
  echo "    created .env from .env.example — add your keys (all optional for dry-run)."
fi

echo "==> Verify"
python cli.py verify

cat <<'EOF'

Next:
  python cli.py probe                 # one live reading per agent
  python cli.py start                 # all 4 sub-agents + master (dry-run)
  python cli.py ui                    # dashboard at http://127.0.0.1:8787

Live trading stays OFF until you set DRY_RUN=false AND pass --live.
EOF
