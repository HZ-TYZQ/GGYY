#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
if command -v podman >/dev/null && podman container exists for-agents; then
  if [[ "$(podman inspect -f '{{.State.Running}}' for-agents)" != true ]]; then
    podman start for-agents >/dev/null
  fi
  opts=(-i)
  if [[ -t 0 && -t 1 ]]; then opts+=(-t); fi
  for name in GGYY_DATA_DIR GGYY_INSTALL_PROXY GGYY_SOVITS_DIR GGYY_INDEXTTS_DIR GGYY_VOXCPM_DIR; do
    if [[ -v "$name" ]]; then opts+=(-e "$name"); fi
  done
  exec podman exec "${opts[@]}" -w /root/Projects/GGYY_LLMLive2D for-agents /root/workspace/gpt-sovits-v5/.venv/bin/python -m backend.app.install_tts "$@"
fi
exec "${GGYY_PYTHON:-.venv/bin/python}" -m backend.app.install_tts "$@"
