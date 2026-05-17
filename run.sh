#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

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

if [ "${SLUGOPS_DEMO_SAFE:-0}" = "1" ]; then
  export SLUGOPS_LLM_PROVIDER=mock
  export SLUGOPS_WEATHER_PROVIDER=mock
  export SLUGOPS_DINING_PROVIDER=mock
  export SLUGOPS_TRANSIT_PROVIDER=mock
  export SLUGOPS_SURF_PROVIDER=mock
  export SLUGOPS_CALENDAR_PROVIDER=mock
fi

python scripts/demo_autonomous.py --scripted "$@"
