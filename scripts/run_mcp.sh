#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

if [ -d .venv ]; then
  . .venv/bin/activate
fi

if [ -f .env ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      ""|\#*) continue ;;
      *=*)
        key="${line%%=*}"
        if [ -z "${!key+x}" ]; then
          export "$line"
        fi
        ;;
    esac
  done < .env
fi

export PYTHONPATH="${PYTHONPATH:-src}"

python -m slugops.mcp_server
