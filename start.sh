#!/usr/bin/env bash
# Super Image Kingdom . 启动器（macOS / Linux）
set -e
cd "$(dirname "$0")"

# 监听地址与端口（可用环境变量覆盖：SIK_HOST=0.0.0.0 SIK_PORT=9000 ./start.sh）
SIK_HOST="${SIK_HOST:-127.0.0.1}"
SIK_PORT="${SIK_PORT:-8765}"
OPEN_HOST="$SIK_HOST"
[ "$SIK_HOST" = "0.0.0.0" ] && OPEN_HOST="127.0.0.1"
APP_URL="http://$OPEN_HOST:$SIK_PORT"

echo "============================================"
echo "  Super Image Kingdom  .  启动器"
echo "============================================"
echo

PY=${PYTHON:-python3}
if ! command -v "$PY" >/dev/null 2>&1; then
  echo "[错误] 未找到 python3，请先安装 Python 3.11+"
  echo "  macOS : brew install python@3.11"
  echo "  Ubuntu: sudo apt install python3.11 python3.11-venv"
  exit 1
fi
echo "[1/5] $("$PY" -V 2>&1)"

if [ ! -x ".venv/bin/python" ]; then
  echo "[2/5] 首次运行，创建虚拟环境..."
  "$PY" -m venv .venv
else
  echo "[2/5] 虚拟环境已存在"
fi

if [ ! -f ".venv/.deps_ok" ]; then
  echo "[3/5] 安装依赖，请稍候（首次约 1-5 分钟）..."
  .venv/bin/python -m pip install --upgrade pip -q
  if ! .venv/bin/python -m pip install -r sik-backend/requirements.txt -q; then
    echo "[错误] 依赖安装失败。若为网络问题，可先设置镜像："
    echo "  export PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple"
    exit 1
  fi
  touch .venv/.deps_ok
else
  echo "[3/5] 依赖已就绪"
fi

echo "[4/5] 检查数据目录与数据库..."
.venv/bin/python sik-backend/scripts/bootstrap.py

echo
echo "[5/5] 启动服务：$APP_URL"
echo "      Ctrl+C 停止服务（存档不会丢）。"
echo

( sleep 3
  if command -v open >/dev/null 2>&1; then open "$APP_URL"
  elif command -v xdg-open >/dev/null 2>&1; then xdg-open "$APP_URL"
  fi ) &

cd sik-backend
exec ../.venv/bin/python -m uvicorn src.main:app --host "$SIK_HOST" --port "$SIK_PORT" --workers 1
