#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ -f "config.remote.env" ]; then
  set -a
  source config.remote.env
  set +a
fi

URL="${SYNC_STRATA_URL:-http://127.0.0.1:8080/v1}"
echo "Checking Sync-Strata endpoint: $URL"

if [ -n "${SYNC_STRATA_API_KEY:-}" ]; then
  curl -fsS -H "Authorization: Bearer ${SYNC_STRATA_API_KEY}" "${URL}/models"
else
  curl -fsS "${URL}/models"
fi
echo ""
echo "[OK] Sync-Strata is reachable from this Mac."
read -r -p "Press Enter to close..." _
