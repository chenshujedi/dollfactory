"""
玩偶 AI · 角色路由解析器（集成补丁，最小侵入）
在连接建立时由 core/connection.py 调用：按 device-id(MAC) 向管理后台
GET /api/resolve 查询所属角色组，返回其 system_prompt（及后期 RAG 配置）。

设计要点：
- 后台为唯一权威来源；本地 data/doll_roles.json 仅作后台不可达时的降级镜像。
- 优先级：后台精确 MAC > 本地精确 MAC > 本地 "*"（详见 resolve()）。
- 后台不可达 / 设备未绑定 / 任何异常 → 回退到本地镜像或默认 config["prompt"]。
- 带 30s 内存缓存，避免每轮对话都打后台（连接级已天然按次刷新）。
- 后台地址由 DOLL_ADMIN_URL 控制，默认 http://127.0.0.1:8787。
- 反向同步：doll-admin/sync_server.py 把后台默认角色组回写为本地镜像。
"""
import os
import time
import json
import urllib.request
import urllib.error
import urllib.parse
import re

ADMIN_URL = os.environ.get("DOLL_ADMIN_URL", "http://127.0.0.1:8787").rstrip("/")
CACHE_TTL = float(os.environ.get("DOLL_ROLE_CACHE_TTL", "30"))
_cache = {}
_cache_lock = None  # 简单场景单进程，无需锁

# 本地角色覆盖登记表（无需后台即可注册角色，便于本机/原型直接测试）。
# 位置：<server_root>/data/doll_roles.json，结构 {"<MAC或*>": {role_group}, ...}
# 注意：本文件现已降格为「后台不可达时的降级镜像」，不再驱动正常流量。
# 优先级（由 resolve() 实现）：后台精确 MAC > 本地精确 MAC > 本地 "*"。
_LOCAL_ROLES_PATH = None


def _server_root():
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _load_local_roles():
    global _LOCAL_ROLES_PATH
    if _LOCAL_ROLES_PATH is None:
        _LOCAL_ROLES_PATH = os.path.join(_server_root(), "data", "doll_roles.json")
    if not os.path.exists(_LOCAL_ROLES_PATH):
        return {}
    try:
        with open(_LOCAL_ROLES_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _resolve_local(mac: str):
    roles = _load_local_roles()
    if not roles:
        return None
    return roles.get(mac) or roles.get("*")


def _norm(mac: str) -> str:
    if not mac:
        return ""
    return re.sub(r"[\s:\-\.]", "", mac.strip().upper())


def _query_admin(device_id: str) -> dict | None:
    """查管理后台 /api/resolve，返回 role_group dict；未命中/异常返回 None。

    后台为权威来源：设备已登记返回其绑定角色组；陌生设备由后台自动登记并
    绑定默认角色组(auto_bound)。本地 doll_roles.json 仅作后台不可达时的降级镜像。
    """
    if not device_id:
        return None
    now = time.time()
    hit = _cache.get(device_id)
    if hit and now - hit[0] < CACHE_TTL:
        return hit[1]
    try:
        url = f"{ADMIN_URL}/api/resolve?device_id={urllib.parse.quote(device_id)}"
        req = urllib.request.Request(url, headers={"User-Agent": "doll-role-resolver"})
        with urllib.request.urlopen(req, timeout=2) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if data.get("resolved") and data.get("role_group"):
            role = dict(data["role_group"])
            role["auto_bound"] = bool(data.get("auto_bound"))
            _cache[device_id] = (now, role)
            return role
        _cache[device_id] = (now, None)
        return None
    except Exception:
        # 后台异常：返回缓存（可能 None）；不抛出，避免影响连接建立
        return _cache.get(device_id, (0, None))[1]


def resolve(device_id: str) -> dict | None:
    """返回角色组 dict（含 system_prompt 等），未命中/异常返回 None。

    优先级（高 → 低）—— 确保管理后台 UI 编辑能真正驱动运行时服务器：

      1) 后台精确 MAC   —— 后台为唯一权威来源（设备绑定 / 陌生设备自动绑定默认组）
      2) 本地精确 MAC   —— 后台不可达时的应急兜底（手动 pin 某设备到特定角色）
      3) 本地 "*"       —— 后台不可达时的通配兜底

    旧逻辑本地 "*" 永远先于后台，导致后台 UI 编辑不生效（影子配置）。现已反转：
    后台优先，本地 doll_roles.json 仅作后台故障时的降级镜像（由反向同步脚本生成）。
    """
    mac = _norm(device_id)
    # 1) 后台优先（含陌生设备自动绑定默认角色组）
    role = _query_admin(device_id)
    if role:
        return role
    # 2) 本地精确 MAC 兜底（后台不可达时仍可手动 pin 设备）
    local = _load_local_roles()
    if mac and mac in local:
        return local[mac]
    # 3) 本地 "*" 兜底
    if "*" in local:
        return local["*"]
    return None


def system_prompt_for(device_id: str) -> str | None:
    role = resolve(device_id)
    return role.get("system_prompt") if role else None
