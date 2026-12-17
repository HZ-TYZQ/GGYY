#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd -- "$(dirname -- "$0")/.." && pwd)"
cd -- "$ROOT_DIR"
export GGYY_PORT="${GGYY_PORT:-8765}"

export GGYY_SOVITS_DIR="${GGYY_SOVITS_DIR:-/root/workspace/gpt-sovits-v5}"
export GGYY_VOXCPM_DIR="${GGYY_VOXCPM_DIR:-/root/workspace/voxcpm2}"

# Explicit developer-only bridge for the mounted for-agents checkout.
if [[ "$(podman inspect -f '{{.State.Running}}' for-agents)" != true ]]; then
  podman start for-agents
fi
if [[ "${1:-}" == "install-tts" ]]; then
  shift
  opts=(-i)
  if [[ -t 0 && -t 1 ]]; then opts+=(-t); fi
  for name in GGYY_DATA_DIR GGYY_BIN_DIR GGYY_MIRROR GGYY_INSTALL_PROXY GGYY_SOVITS_DIR GGYY_INDEXTTS_DIR GGYY_VOXCPM_DIR; do
    if [[ -v "$name" ]]; then opts+=(-e "$name"); fi
  done
  exec podman exec "${opts[@]}" -w /root/Projects/GGYY_LLMLive2D for-agents /root/workspace/gpt-sovits-v5/.venv/bin/python -m backend.app.install_tts "$@"
fi

if [[ ! -s frontend/dist/index.html || ! -f frontend/dist/live2dcubismcore.min.js ]]; then
  podman exec -w /root/Projects/GGYY_LLMLive2D for-agents bash scripts/build_frontend.sh
fi
exec python3 scripts/podman_studio.py
