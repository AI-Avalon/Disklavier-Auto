#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

[ -d ".venv" ] && source .venv/bin/activate
if [ -f "config.remote.env" ]; then
  set -a
  source config.remote.env
  set +a
fi

echo "Starting Sync-Strata Piano Demo Studio (no Disklavier needed)..."
(sleep 2 && open "http://127.0.0.1:${PORT:-8000}") &
PYTHONPATH=src:. python3 -m strata_piano.server
