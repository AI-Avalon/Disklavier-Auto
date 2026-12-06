#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

[ -d ".venv" ] && source .venv/bin/activate
if [ -f "config.remote.env" ]; then
  set -a
  source config.remote.env
  set +a
fi

echo "Checking M1 Mac <-> Home RTX 3070 via Tailscale / Cloudflare..."
PYTHONPATH=src:. python3 scripts/check_remote_connection.py
