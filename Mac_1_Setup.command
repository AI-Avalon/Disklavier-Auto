#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

echo "=== Sync-Strata Piano Studio: Mac M1 Setup ==="
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[live]"
if [ ! -f "config.remote.env" ]; then
  cp config.remote.env.example config.remote.env
  echo "[INFO] Created config.remote.env from template. Edit SYNC_STRATA_URL with your Windows Tailscale IP."
fi
echo "[OK] Mac setup finished."
