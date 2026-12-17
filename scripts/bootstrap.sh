#!/usr/bin/env bash
# Native zero-Python / zero-Node bootstrap shared by start.sh and scripts/install_tts.sh.
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd -- "$ROOT_DIR"

export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
export GGYY_PORT="${GGYY_PORT:-8765}"
DATA_DIR="${GGYY_DATA_DIR:-$ROOT_DIR/data}"
BIN_DIR="${GGYY_BIN_DIR:-$ROOT_DIR/bin}"
MIRROR="${GGYY_MIRROR:-auto}"
PROXY_URL="${GGYY_INSTALL_PROXY:-}"

LOCK_FILE="$ROOT_DIR/backend/backend.lock"
EXPECTED_LOCK_SHA="8f4c559e6905aa2931dda4af021d45bf2d90e2e3435cd938486d8b0be586f543"

UV_WHL_CN="https://pypi.tuna.tsinghua.edu.cn/packages/7d/8e/9a205ae3201d5fcb6665900ed9b5ff0b02938787ce88668c40cf5b8800c4/uv-0.13.17-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl"
UV_WHL_GLOBAL="https://files.pythonhosted.org/packages/7d/8e/9a205ae3201d5fcb6665900ed9b5ff0b02938787ce88668c40cf5b8800c4/uv-0.13.17-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl"
UV_WHL_SHA="e7e1c02b0855c86a7c13c35eaf41392b81d94de407e325d34a3e1ab733edfc32"

UV_TGZ_GLOBAL="https://github.com/astral-sh/uv/releases/download/0.13.17/uv-x86_64-unknown-linux-gnu.tar.gz"
UV_TGZ_SHA="aed32e5d7f83da8d91dc5cd266791282eb2c4d0393ae825d26786d1cf72ac55c"

PY_MIRROR_CN="https://registry.npmmirror.com/-/binary/python-build-standalone"
PYPI_CN_1="https://pypi.tuna.tsinghua.edu.cn/simple"
PYPI_CN_2="https://mirrors.aliyun.com/pypi/simple"
PYPI_GLOBAL="https://pypi.org/simple"

log_err() { printf '%s\n' "$*" >&2; }

check_writable() {
  mkdir -p "$DATA_DIR/tmp" "$BIN_DIR" 2>/dev/null || {
    log_err "错误：当前目录不可写（$DATA_DIR）。请将交付包解压到有写入权限的用户目录后重试。"
    exit 1
  }
  local probe="$DATA_DIR/tmp/.write_test_$$"
  if ! (: >"$probe") 2>/dev/null; then
    log_err "错误：数据目录无法写入文件（$DATA_DIR）。请检查目录权限。"
    exit 1
  fi
  rm -f "$probe"
}

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  else
    log_err "错误：缺少 sha256sum / shasum 校验工具，无法验证安装包完整性。"
    exit 1
  fi
}

fetch_url() {
  local url="$1" dest="$2"
  local -a curl_opts=(-fL --connect-timeout 8 --max-time 180 -o "$dest")
  if [[ -n "$PROXY_URL" ]]; then
    curl_opts+=(-x "$PROXY_URL")
  fi
  if command -v curl >/dev/null 2>&1; then
    curl "${curl_opts[@]}" "$url" 2>/dev/null
    return $?
  elif command -v wget >/dev/null 2>&1; then
    if [[ -n "$PROXY_URL" ]]; then
      https_proxy="$PROXY_URL" http_proxy="$PROXY_URL" wget -q --timeout=20 -O "$dest" "$url"
    else
      wget -q --timeout=20 -O "$dest" "$url"
    fi
    return $?
  fi
  return 127
}

extract_whl_uv() {
  local archive="$1" out="$2"
  local member="uv-0.13.17.data/scripts/uv"
  if command -v unzip >/dev/null 2>&1; then
    unzip -p "$archive" "$member" >"$out"
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c 'import shutil, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as z, z.open(sys.argv[2]) as s, open(sys.argv[3], "wb") as d:
    shutil.copyfileobj(s, d)' "$archive" "$member" "$out"
  elif command -v bsdtar >/dev/null 2>&1; then
    bsdtar -xOf "$archive" "$member" >"$out"
  else
    return 1
  fi
  chmod +x "$out"
}

ensure_uv() {
  if [[ -x "$BIN_DIR/uv" ]]; then
    UV_EXE="$BIN_DIR/uv"
    return 0
  fi
  if command -v uv >/dev/null 2>&1; then
    UV_EXE="$(command -v uv)"
    return 0
  fi
  if [[ "$(uname -s)" != "Linux" || "$(uname -m)" != "x86_64" ]]; then
    log_err "错误：当前仅内置 Linux x86_64 的自动引导清单，请先自行安装 uv。"
    exit 1
  fi
  if ! command -v curl >/dev/null 2>&1 && ! command -v wget >/dev/null 2>&1; then
    log_err "错误：未检测到 uv，且系统缺少 curl / wget 下载工具，请获取含随包引导工具的完整发行包。"
    exit 1
  fi

  while true; do
    log_err "首次启动：正在准备并校验独立包管理工具 uv 0.13.17…"
    local tmp_pkg="$DATA_DIR/tmp/uv-download.$$"
    local tmp_bin="$DATA_DIR/tmp/uv-bin.$$"
    rm -f "$tmp_pkg" "$tmp_bin"

    local can_zip=0
    if command -v unzip >/dev/null 2>&1 || command -v python3 >/dev/null 2>&1 || command -v bsdtar >/dev/null 2>&1; then
      can_zip=1
    fi

    local -a candidates=()
    if [[ "$MIRROR" == "cn" ]]; then
      [[ "$can_zip" -eq 1 ]] && candidates+=("whl|$UV_WHL_CN|$UV_WHL_SHA")
    elif [[ "$MIRROR" == "global" ]]; then
      [[ "$can_zip" -eq 1 ]] && candidates+=("whl|$UV_WHL_GLOBAL|$UV_WHL_SHA")
      candidates+=("tgz|$UV_TGZ_GLOBAL|$UV_TGZ_SHA")
    else
      [[ "$can_zip" -eq 1 ]] && candidates+=("whl|$UV_WHL_CN|$UV_WHL_SHA" "whl|$UV_WHL_GLOBAL|$UV_WHL_SHA")
      candidates+=("tgz|$UV_TGZ_GLOBAL|$UV_TGZ_SHA")
    fi

    for entry in "${candidates[@]}"; do
      IFS='|' read -r kind url digest <<<"$entry"
      rm -f "$tmp_pkg" "$tmp_bin"
      if fetch_url "$url" "$tmp_pkg"; then
        local actual
        actual="$(sha256_of "$tmp_pkg")"
        if [[ "$actual" != "$digest" ]]; then
          log_err "警告：下载文件 SHA-256 校验不匹配，已丢弃并尝试下一来源。"
          rm -f "$tmp_pkg"
          continue
        fi
        if [[ "$kind" == "whl" ]]; then
          if extract_whl_uv "$tmp_pkg" "$tmp_bin"; then
            mv -f "$tmp_bin" "$BIN_DIR/uv"
            rm -f "$tmp_pkg"
            UV_EXE="$BIN_DIR/uv"
            return 0
          fi
        else
          local extract_dir="$DATA_DIR/tmp/uv-tgz.$$"
          rm -rf "$extract_dir"
          mkdir -p "$extract_dir"
          if tar -xzf "$tmp_pkg" -C "$extract_dir" && [[ -f "$extract_dir/uv-x86_64-unknown-linux-gnu/uv" ]]; then
            chmod +x "$extract_dir/uv-x86_64-unknown-linux-gnu/uv"
            mv -f "$extract_dir/uv-x86_64-unknown-linux-gnu/uv" "$BIN_DIR/uv"
            rm -rf "$extract_dir" "$tmp_pkg"
            UV_EXE="$BIN_DIR/uv"
            return 0
          fi
          rm -rf "$extract_dir"
        fi
      fi
    done
    rm -f "$tmp_pkg" "$tmp_bin"

    if [[ ! -t 0 ]]; then
      log_err "错误：下载 uv 失败。请检查网络连接，或设置 GGYY_MIRROR=cn|global / GGYY_INSTALL_PROXY 后重试。"
      exit 1
    fi
    log_err "联网获取 uv 失败。请选择：[1] 切换国内镜像重试  [2] 切换官方源重试  [3] 输入 HTTP 代理重试  [q] 退出"
    read -r -p "请输入选项: " ans
    case "$ans" in
      1) MIRROR="cn" ;;
      2) MIRROR="global" ;;
      3) read -r -p "请输入代理地址 (如 http://127.0.0.1:7890): " PROXY_URL ;;
      q|Q) exit 1 ;;
    esac
  done
}

run_uv_clean() {
  local -a env_cmd=(env -u UV_INDEX -u UV_DEFAULT_INDEX -u PIP_INDEX_URL -u PIP_EXTRA_INDEX_URL)
  if [[ -n "$PROXY_URL" ]]; then
    env_cmd+=(HTTP_PROXY="$PROXY_URL" HTTPS_PROXY="$PROXY_URL")
  else
    env_cmd+=(-u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy -u ALL_PROXY -u all_proxy)
  fi
  "${env_cmd[@]}" "$@"
}

prepare_backend_python() {
  check_writable
  export PATH="$BIN_DIR:$PATH"

  if [[ -n "${GGYY_PYTHON:-}" ]]; then
    if [[ ! -x "$GGYY_PYTHON" ]]; then
      log_err "错误：指定的解释器不可用（GGYY_PYTHON=$GGYY_PYTHON）。"
      exit 1
    fi
    STUDIO_PYTHON="$GGYY_PYTHON"
    return 0
  fi

  if [[ ! -f "$LOCK_FILE" ]]; then
    log_err "错误：缺少后端依赖锁文件 $LOCK_FILE。"
    exit 1
  fi
  local lock_sha
  lock_sha="$(sha256_of "$LOCK_FILE")"
  if [[ "$lock_sha" != "$EXPECTED_LOCK_SHA" ]]; then
    log_err "错误：后端依赖锁摘要与引导清单不符（$LOCK_FILE），请重新解压完整发行包。"
    exit 1
  fi

  local venv_dir="${GGYY_VENV_DIR:-$ROOT_DIR/.venv}"
  local venv_py="$venv_dir/bin/python"
  local stamp="$venv_dir/.studio-backend.stamp"

  # Offline fast path: zero network requests when already prepared!
  if [[ -x "$venv_py" && -f "$stamp" && "$(cat "$stamp" 2>/dev/null)" == "$lock_sha" ]]; then
    STUDIO_PYTHON="$venv_py"
    return 0
  fi

  # Optional developer fallback inside for-agents container when .venv is absent and GGYY_STANDALONE!=1
  if [[ "${GGYY_STANDALONE:-0}" != "1" && -x "/root/workspace/gpt-sovits-v5/.venv/bin/python" ]]; then
    if /root/workspace/gpt-sovits-v5/.venv/bin/python -c "import fastapi, uvicorn, soundfile, scipy, websockets, httpx, filelock" >/dev/null 2>&1; then
      STUDIO_PYTHON="/root/workspace/gpt-sovits-v5/.venv/bin/python"
      return 0
    fi
  fi

  ensure_uv

  while true; do
    log_err "正在准备独立 Python 3.12 与后端运行环境（仅首次需要）…"
    local py_ok=0
    if [[ -x "$venv_py" ]]; then
      py_ok=1
    elif run_uv_clean "$UV_EXE" --no-config --no-python-downloads venv --python 3.12 --no-project "$venv_dir" >/dev/null 2>&1; then
      py_ok=1
    else
      local -a py_modes=()
      [[ "$MIRROR" != "global" ]] && py_modes+=("cn")
      [[ "$MIRROR" != "cn" ]] && py_modes+=("global")
      for m in "${py_modes[@]}"; do
        if [[ "$m" == "cn" ]]; then
          if run_uv_clean env UV_PYTHON_INSTALL_MIRROR="$PY_MIRROR_CN" "$UV_EXE" --no-config python install 3.12 && \
             run_uv_clean "$UV_EXE" --no-config --no-python-downloads venv --python 3.12 --no-project "$venv_dir"; then
            py_ok=1
            break
          fi
        else
          if run_uv_clean "$UV_EXE" --no-config python install 3.12 && \
             run_uv_clean "$UV_EXE" --no-config --no-python-downloads venv --python 3.12 --no-project "$venv_dir"; then
            py_ok=1
            break
          fi
        fi
      done
    fi

    local deps_ok=0
    if [[ "$py_ok" -eq 1 ]]; then
      local -a indexes=()
      if [[ "$MIRROR" == "cn" ]]; then
        indexes=("$PYPI_CN_1" "$PYPI_CN_2")
      elif [[ "$MIRROR" == "global" ]]; then
        indexes=("$PYPI_GLOBAL")
      else
        indexes=("$PYPI_CN_1" "$PYPI_CN_2" "$PYPI_GLOBAL")
      fi

      if run_uv_clean "$UV_EXE" --no-config --no-python-downloads pip install --offline --no-deps --require-hashes --link-mode copy --python "$venv_py" -r "$LOCK_FILE" >/dev/null 2>&1; then
        deps_ok=1
      else
        for idx in "${indexes[@]}"; do
          if run_uv_clean "$UV_EXE" --no-config --no-python-downloads pip install --no-deps --require-hashes --link-mode copy --python "$venv_py" --default-index "$idx" -r "$LOCK_FILE"; then
            deps_ok=1
            break
          fi
        done
      fi
    fi

    if [[ "$py_ok" -eq 1 && "$deps_ok" -eq 1 ]]; then
      printf '%s' "$lock_sha" >"$stamp"
      STUDIO_PYTHON="$venv_py"
      return 0
    fi

    if [[ ! -t 0 ]]; then
      log_err "错误：准备 Python 3.12 或安装锁定后端依赖失败（日志检查网络、镜像或磁盘空间）。"
      exit 1
    fi
    log_err "后端环境安装失败。请选择：[1] 国内镜像重试  [2] 官方源重试  [3] 设置 HTTP 代理重试  [q] 退出"
    read -r -p "请输入选项: " ans
    case "$ans" in
      1) MIRROR="cn" ;;
      2) MIRROR="global" ;;
      3) read -r -p "请输入代理地址 (如 http://127.0.0.1:7890): " PROXY_URL ;;
      q|Q) exit 1 ;;
    esac
  done
}

check_port_or_existing() {
  local py="$1" port="$2"
  "$py" - "$port" <<'PY'
import json, socket, sys, urllib.request

port = int(sys.argv[1])
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
    with opener.open(f"http://127.0.0.1:{port}/api/system/health", timeout=1.5) as resp:
        data = json.loads(resp.read().decode("utf-8", "ignore"))
        if data.get("service") == "ggyy-studio" and data.get("ready"):
            sys.exit(10)
except Exception:
    pass

with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
    s.settimeout(0.5)
    if s.connect_ex(("127.0.0.1", port)) == 0:
        sys.exit(20)
sys.exit(0)
PY
}

open_browser() {
  local url="$1"
  if [[ "${GGYY_NO_BROWSER:-0}" == "1" ]]; then
    return 0
  fi
  if [[ -n "${DISPLAY:-}" || -n "${WAYLAND_DISPLAY:-}" ]]; then
    if command -v xdg-open >/dev/null 2>&1; then
      xdg-open "$url" >/dev/null 2>&1 &
    fi
  fi
}

if [[ "${1:-}" == "--prepare-only" ]]; then
  prepare_backend_python
  printf '%s\n' "$STUDIO_PYTHON"
fi
