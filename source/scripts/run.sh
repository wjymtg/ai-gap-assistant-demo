#!/usr/bin/env bash
# 启动服务：默认 127.0.0.1:8777；APP_MODE=test 时启用「导入测试集」
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
cd "$HERE"
export MVP_HOST="${MVP_HOST:-127.0.0.1}"
export MVP_PORT="${MVP_PORT:-8777}"
if [ -z "${ANTHROPIC_AUTH_TOKEN:-}" ]; then
  echo "[警告] 未设置 ANTHROPIC_AUTH_TOKEN：上传/解析可用，主题/证据/缺口/选题会失败（llm_not_configured）" >&2
fi
echo "服务地址：http://${MVP_HOST}:${MVP_PORT}/"
exec .venv/bin/python -m uvicorn app.main:app --host "$MVP_HOST" --port "$MVP_PORT" --log-level info
