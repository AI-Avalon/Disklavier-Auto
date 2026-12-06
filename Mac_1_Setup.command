#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ -f "config.remote.env" ]; then
  set -a
  source config.remote.env
  set +a
elif [ -f "config.remote.env.example" ]; then
  cp config.remote.env.example config.remote.env
  echo "[INFO] Created config.remote.env from template. Edit Tailscale IP and token before stage use."
fi

PY_BIN="$(command -v python3 || true)"
if [ -z "$PY_BIN" ]; then
  echo "[ERROR] python3 not found. Install Python 3.11+ via Homebrew (brew install python@3.12)."
  exit 1
fi

if [ ! -d ".venv" ]; then
  "$PY_BIN" -m venv .venv
fi
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[live,dev]"
echo "[PASS] M1 Mac environment ready."
