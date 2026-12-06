#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

[ -d ".venv" ] && source .venv/bin/activate
if [ -f "config.remote.env" ]; then
  set -a
  source config.remote.env
  set +a
fi

export MIDI_PORT_HINT="${MIDI_PORT_HINT:-Disklavier}"
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8000}"
echo "Starting Strata Disklavier Live Stage (CoreMIDI hint: ${MIDI_PORT_HINT})..."
(sleep 2 && open "http://${HOST}:${PORT}") &
PYTHONPATH=src:. python3 -m strata.server --host "$HOST" --port "$PORT" --live-midi
