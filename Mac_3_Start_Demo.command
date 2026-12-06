#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

[ -d ".venv" ] && source .venv/bin/activate
if [ -f "config.remote.env" ]; then
  set -a
  source config.remote.env
  set +a
fi

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8000}"
echo "Starting Strata Stage Studio (Demo mode) on http://${HOST}:${PORT} ..."
(sleep 2 && open "http://${HOST}:${PORT}") &
PYTHONPATH=src:. python3 -m strata.server --host "$HOST" --port "$PORT"
