#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd -- "$(dirname -- "$0")" && pwd)"
cd -- "$ROOT_DIR"
export GGYY_PORT="${GGYY_PORT:-8765}"

# Host-to-container developer shortcut when running outside podman container
if [[ "${GGYY_STANDALONE:-0}" != "1" ]] && command -v podman >/dev/null 2>&1 && podman container exists for-agents; then
  if [[ "$(podman inspect -f '{{.State.Running}}' for-agents)" != true ]]; then
    podman start for-agents
  fi
  if [[ ! -s frontend/dist/index.html || ! -f frontend/dist/live2dcubismcore.min.js ]]; then
    podman exec -w /root/Projects/GGYY_LLMLive2D for-agents bash scripts/build_frontend.sh
  fi
  exec python3 scripts/podman_studio.py
fi

# Verify frontend three entries + Cubism Core
if [[ ! -s frontend/dist/index.html || ! -s frontend/dist/render-stage.html || ! -s frontend/dist/slot.html || ! -f frontend/dist/live2dcubismcore.min.js ]]; then
  if [[ -f scripts/build_frontend.sh ]] && command -v pnpm >/dev/null 2>&1; then
    bash scripts/build_frontend.sh
  else
    printf '错误：缺少前端静态构建产物（frontend/dist/），请确认已完整解压发行包。\n' >&2
    exit 1
  fi
fi

# shellcheck source=scripts/bootstrap.sh
source "$ROOT_DIR/scripts/bootstrap.sh"
prepare_backend_python

set +e
check_port_or_existing "$STUDIO_PYTHON" "$GGYY_PORT"
PORT_STATE=$?
set -e
URL="http://127.0.0.1:$GGYY_PORT"
if [[ "$PORT_STATE" -eq 10 ]]; then
  printf 'GGYY Studio 已在运行：%s\n' "$URL"
  open_browser "$URL"
  exit 0
elif [[ "$PORT_STATE" -eq 20 ]]; then
  printf '错误：端口 %s 已被其他程序占用（未终止既有程序）。请通过 GGYY_PORT=8766 ./start.sh 更换端口。\n' "$GGYY_PORT" >&2
  exit 1
fi

"$STUDIO_PYTHON" -m uvicorn backend.app.main:app --host 127.0.0.1 --port "$GGYY_PORT" &
SERVER_PID=$!
cleanup() {
  if kill -0 "$SERVER_PID" 2>/dev/null; then
    kill "$SERVER_PID" 2>/dev/null || true
    wait "$SERVER_PID" 2>/dev/null || true
  fi
}
trap cleanup INT TERM EXIT

READY=0
for _ in $(seq 1 60); do
  if ! kill -0 "$SERVER_PID" 2>/dev/null; then
    break
  fi
  set +e
  check_port_or_existing "$STUDIO_PYTHON" "$GGYY_PORT"
  st=$?
  set -e
  if [[ "$st" -eq 10 ]]; then
    READY=1
    break
  fi
  sleep 0.25
done

if [[ "$READY" -ne 1 ]]; then
  printf '错误：后端服务启动失败或未通过健康检查。\n' >&2
  exit 1
fi

printf 'GGYY Studio 已就绪：%s （按 Ctrl+C 停止服务）\n' "$URL"
open_browser "$URL"
wait "$SERVER_PID"
