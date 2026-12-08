#!/bin/bash
# 玩偶AI管理后台 —— 手动后台启动（无守护进程，杀掉即真的停）
# 用法: bash ~/doll-admin/start-bg.sh
set -u

DIR="/Users/chenshu/doll-admin"
PORT="${DOLL_ADMIN_PORT:-8787}"
# ⚠️ 日志必须写在 doll-admin 目录之外：该服务若开启 uvicorn reload，
# 向监控目录内写日志会触发「写日志→重载→再写日志」死循环（PID 疯变）。
LOG="${DOLL_ADMIN_LOG:-$HOME/.doll-admin/logs/admin.log}"

mkdir -p "$(dirname "$LOG")"

# 端口已占用则直接退出，不重复拉起
if lsof -iTCP:"$PORT" -sTCP:LISTEN -n -P >/dev/null 2>&1; then
  echo "⚠️  端口 $PORT 已被占用，未重复启动。"
  echo "   查看: lsof -iTCP:$PORT -sTCP:LISTEN -n -P"
  echo "   停止: bash $DIR/stop.sh"
  exit 1
fi

export DOLL_ADMIN_PASSWORD="${DOLL_ADMIN_PASSWORD:-doll-admin-2026}"
export DOLL_ADMIN_HOST="${DOLL_ADMIN_HOST:-0.0.0.0}"
export DOLL_ADMIN_PORT="$PORT"
export DOLL_ADMIN_DEFAULT_RG="${DOLL_ADMIN_DEFAULT_RG:-小洛克精灵}"
export PYTHONUNBUFFERED=1

cd "$DIR" || exit 1
nohup /opt/anaconda3/bin/python3 main.py >> "$LOG" 2>&1 &
PID=$!

# 等待端口就绪（最多 15 秒）
for _ in $(seq 1 30); do
  if lsof -iTCP:"$PORT" -sTCP:LISTEN -n -P >/dev/null 2>&1; then
    echo "✅ 已启动  PID=$PID  端口=$PORT"
    echo "   地址: http://127.0.0.1:$PORT"
    echo "   日志: $LOG"
    echo "   停止: bash $DIR/stop.sh"
    exit 0
  fi
  sleep 0.5
done

echo "❌ 启动超时（PID=$PID 可能已退出），查看日志:"
tail -20 "$LOG"
exit 1
