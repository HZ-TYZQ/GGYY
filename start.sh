#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
export GGYY_PORT="${GGYY_PORT:-8765}"
if command -v podman >/dev/null && podman container exists for-agents; then
  if [[ "$(podman inspect -f '{{.State.Running}}' for-agents)" != true ]]; then
    podman start for-agents
  fi
  if [[ ! -s frontend/dist/index.html || ! -f frontend/dist/live2dcubismcore.min.js ]]; then
    podman exec -w /root/Projects/GGYY_LLMLive2D for-agents bash scripts/build_frontend.sh
  fi
  exec python3 scripts/podman_studio.py
fi
if [[ ! -s frontend/dist/index.html ]]; then bash scripts/build_frontend.sh; fi
exec "${GGYY_PYTHON:-.venv/bin/python}" -m uvicorn backend.app.main:app --host 127.0.0.1 --port "$GGYY_PORT"
