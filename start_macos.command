#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")"

PYTHON_BIN=""
if command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="python3"
elif command -v python >/dev/null 2>&1; then
  PYTHON_BIN="python"
else
  echo "未找到 Python，请先安装 Python 3。"
  exit 1
fi

if [ ! -d ".venv" ]; then
  echo "[1/4] 创建虚拟环境 .venv"
  "$PYTHON_BIN" -m venv .venv
fi

echo "[2/4] 激活虚拟环境"
source .venv/bin/activate

echo "[3/4] 安装依赖"
pip install -r requirements.txt

echo "[4/4] 启动网页服务 http://127.0.0.1:8000"
echo "按 Ctrl+C 可停止服务"
python app.py
