#!/usr/bin/env bash
# 前台快速启动（不安装任何守护），适合调试；正式运行请用 install.sh / serverpanel --install
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ ! -x "${APP_DIR}/.venv/bin/python" ]]; then
  echo "==> 首次运行，创建虚拟环境并安装依赖（约 1-2 分钟，取决于网络）"
  python3 -m venv "${APP_DIR}/.venv"
  "${APP_DIR}/.venv/bin/pip" install --quiet --upgrade pip
  PIP_ARGS=(install -r "${APP_DIR}/requirements.txt")
  [[ -f "${APP_DIR}/constraints.txt" ]] && PIP_ARGS+=(-c "${APP_DIR}/constraints.txt")
  # 不用 --quiet：下载几十 MB 时几分钟没有任何输出，看起来像卡死。
  if ! "${APP_DIR}/.venv/bin/pip" "${PIP_ARGS[@]}"; then
    echo "" >&2
    echo "依赖安装失败（多为网络问题）。可换国内镜像重试：" >&2
    echo "  ${APP_DIR}/.venv/bin/pip install -r requirements.txt \\" >&2
    echo "      -i https://pypi.tuna.tsinghua.edu.cn/simple" >&2
    exit 1
  fi
fi

cd "${APP_DIR}"
exec "${APP_DIR}/.venv/bin/python" -m app.main "$@"
