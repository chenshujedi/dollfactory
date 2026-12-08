#!/bin/bash
# 玩偶AI管理后台 启动脚本（FastAPI + SQLite，单页管理UI）
cd /Users/chenshu/doll-admin
export DOLL_ADMIN_PASSWORD="${DOLL_ADMIN_PASSWORD:-doll-admin-2026}"
export DOLL_ADMIN_HOST="${DOLL_ADMIN_HOST:-0.0.0.0}"
export DOLL_ADMIN_PORT="${DOLL_ADMIN_PORT:-8787}"
export DOLL_ADMIN_DEFAULT_RG="${DOLL_ADMIN_DEFAULT_RG:-小洛克精灵}"
exec /opt/anaconda3/bin/python3 main.py
