#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/../frontend"
mkdir -p public
if [[ ! -s public/live2dcubismcore.min.js ]]; then
  cp "${GGYY_CUBISM_CORE:-../LLM_Live2D/public/live2dcubismcore.min.js}" public/live2dcubismcore.min.js
fi
pnpm install --frozen-lockfile
pnpm run build
