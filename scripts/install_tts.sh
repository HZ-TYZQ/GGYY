#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd -- "$(dirname -- "$0")/.." && pwd)"
cd -- "$ROOT_DIR"

# shellcheck source=scripts/bootstrap.sh
source "$ROOT_DIR/scripts/bootstrap.sh"
prepare_backend_python
exec "$STUDIO_PYTHON" -m backend.app.install_tts "$@"
