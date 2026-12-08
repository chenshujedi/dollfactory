#!/bin/bash
# 玩偶AI管理后台 —— 手动停止（守护进程已移除，此脚本会真的停掉服务）
# 用法: bash ~/doll-admin/stop.sh
set -u

PORT="${DOLL_ADMIN_PORT:-8787}"
DIR="/Users/chenshu/doll-admin"

PIDS=$(lsof -iTCP:"$PORT" -sTCP:LISTEN -n -P -t 2>/dev/null)

if [ -z "$PIDS" ]; then
  echo "端口 $PORT 当前无服务在运行。"
  exit 0
fi

for PID in $PIDS; do
  # 只杀 doll-admin 自己的进程，避免误伤占用同端口的其他程序
  CMD=$(ps -o command= -p "$PID" 2>/dev/null)
  case "$CMD" in
    *doll-admin*|*main.py*)
      echo "停止 PID=$PID  ($CMD)"
      kill "$PID" 2>/dev/null
      ;;
    *)
      echo "⚠️  跳过 PID=$PID —— 不是 doll-admin 进程: $CMD"
      ;;
  esac
done

# 等待退出， Graceful 超时后强杀
for _ in $(seq 1 20); do
  if ! lsof -iTCP:"$PORT" -sTCP:LISTEN -n -P >/dev/null 2>&1; then
    echo "✅ 已停止，端口 $PORT 已释放"
    exit 0
  fi
  sleep 0.5
done

echo "⚠️  优雅退出超时，强制结束..."
for PID in $PIDS; do
  CMD=$(ps -o command= -p "$PID" 2>/dev/null)
  case "$CMD" in
    *doll-admin*|*main.py*) kill -9 "$PID" 2>/dev/null && echo "  强杀 PID=$PID" ;;
  esac
done
sleep 1
if lsof -iTCP:"$PORT" -sTCP:LISTEN -n -P >/dev/null 2>&1; then
  echo "❌ 仍无法释放端口 $PORT"
  exit 1
fi
echo "✅ 已强制停止"
