#!/usr/bin/env bash
# 创建项目内虚拟环境并安装依赖（Python 3.13）
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
cd "$HERE"
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
echo "依赖安装完成：$HERE/.venv"
echo "下一步：export ANTHROPIC_AUTH_TOKEN=<密钥> ANTHROPIC_BASE_URL=https://api.siliconflow.cn 后运行 scripts/run.sh"
