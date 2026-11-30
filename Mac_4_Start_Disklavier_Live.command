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
echo "Starting Sync-Strata Live Stage Studio (USB-MIDI hint: $MIDI_PORT_HINT)..."
(sleep 2 && open "http://127.0.0.1:${PORT:-8000}") &
PYTHONPATH=src:. python3 -m strata_piano.server
