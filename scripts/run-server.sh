#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
HOST="${NEXORA_HOST:-0.0.0.0}"
PORT="${NEXORA_PORT:-8420}"
if [[ "${1:-}" == "--demo" ]]; then
  export NEXORA_DEMO=1
fi
exec "$ROOT/.venv/bin/python" -m uvicorn backend.main:app --host "$HOST" --port "$PORT"
