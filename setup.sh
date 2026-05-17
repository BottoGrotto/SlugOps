#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON_BIN:-python3}"

if [ ! -d .venv ]; then
  "$PYTHON_BIN" -m venv .venv
fi

. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev,mcp,google]"

if [ ! -f .env ]; then
  cp env.example .env
fi

python scripts/init_db.py

echo "SlugOps setup complete."
echo "Run the demo with: ./run.sh"
echo "Emergency offline fallback: SLUGOPS_DEMO_SAFE=1 ./run.sh"
