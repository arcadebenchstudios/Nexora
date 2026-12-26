#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
exec /usr/bin/python3 "$ROOT/linux_app/nexora_desktop.py" "$@"
