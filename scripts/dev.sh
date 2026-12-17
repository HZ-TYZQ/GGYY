#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd -- "$(dirname -- "$0")/.." && pwd)"
cd -- "$ROOT_DIR"
export GGYY_PORT="${GGYY_PORT:-8765}"

# shellcheck source=scripts/bootstrap.sh
source "$ROOT_DIR/scripts/bootstrap.sh"
prepare_backend_python

"$STUDIO_PYTHON" -m uvicorn backend.app.main:app --reload --host 127.0.0.1 --port "$GGYY_PORT" &
BACK_PID=$!
cleanup() {
  if kill -0 "$BACK_PID" 2>/dev/null; then
    kill "$BACK_PID" 2>/dev/null || true
    wait "$BACK_PID" 2>/dev/null || true
  fi
}
trap cleanup INT TERM EXIT

cd "$ROOT_DIR/frontend"
pnpm dev --host 127.0.0.1 --port 5173
