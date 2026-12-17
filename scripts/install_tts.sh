#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd -- "$(dirname -- "$0")/.." && pwd)"
cd -- "$ROOT_DIR"

if [[ "${GGYY_STANDALONE:-0}" != "1" ]] && command -v podman >/dev/null 2>&1 && podman container exists for-agents; then
  if [[ "$(podman inspect -f '{{.State.Running}}' for-agents)" != true ]]; then
    podman start for-agents >/dev/null
  fi
  opts=(-i)
  if [[ -t 0 && -t 1 ]]; then opts+=(-t); fi
  for name in GGYY_DATA_DIR GGYY_BIN_DIR GGYY_MIRROR GGYY_INSTALL_PROXY GGYY_SOVITS_DIR GGYY_INDEXTTS_DIR GGYY_VOXCPM_DIR; do
    if [[ -v "$name" ]]; then opts+=(-e "$name"); fi
  done
  exec podman exec "${opts[@]}" -w /root/Projects/GGYY_LLMLive2D for-agents /root/workspace/gpt-sovits-v5/.venv/bin/python -m backend.app.install_tts "$@"
fi

# shellcheck source=scripts/bootstrap.sh
source "$ROOT_DIR/scripts/bootstrap.sh"
prepare_backend_python
exec "$STUDIO_PYTHON" -m backend.app.install_tts "$@"
