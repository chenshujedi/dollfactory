"""
玩偶 AI 管理后台 · 商用 API 档案存储层
====================================

读写 xiaozhi-server 的 data/api_providers.yaml（唯一真源）。
xiaozhi-server 每 3 秒轮询该文件 mtime 实现热切换，本层只负责安全落盘：

- 原子写：tmp 文件 + os.replace，避免半写被服务端读到
- 备份：每次覆盖前留 .bak（可手动回滚）
- 密钥打码：GET 时 api_key 显示为 "•••last4"；PUT 提交空值或打码值时保留原值

路径约定：环境变量 DOLL_PROVIDERS_YAML > XIAOZHI_DATA_DIR/api_providers.yaml
（与 sync_server.py 的 XIAOZHI_DATA_DIR 约定一致，便于跨机部署）。
"""
import os
import copy
import threading

import yaml

XIAOZHI_DATA_DIR = os.environ.get(
    "XIAOZHI_DATA_DIR",
    "/Users/chenshu/xiaozhi-esp32-server/main/xiaozhi-server/data",
)
PROVIDERS_YAML = os.environ.get(
    "DOLL_PROVIDERS_YAML",
    os.path.join(XIAOZHI_DATA_DIR, "api_providers.yaml"),
)

# 可重入锁：上层操作(如 upsert)持锁调用 save_raw，需允许嵌套获取
_lock = threading.RLock()

# 类别：url 路径小写节名 ↔ active 指针大写键
PROFILE_KINDS = {
    "llm": "LLM",
    "tts": "TTS",
    "asr": "ASR",
    "memory": "Memory",
    "embedding": "Embedding",
}
# 打码范围：键名含这些子串的视为敏感值
_SENSITIVE_KEYS = ("api_key", "secret", "password",
                   "access_key", "app_key", "authorization")

def _sensitive_key(key) -> bool:
    name = str(key).lower()
    # Generation settings such as max_tokens are not authentication tokens.
    return any(part in name for part in _SENSITIVE_KEYS) or name == "token" or name.endswith("_token")


def _now_stamp() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def load_raw() -> dict:
    with _lock:
        if not os.path.exists(PROVIDERS_YAML):
            return {"version": 1, "updated_at": _now_stamp(), "active": {}}
        with open(PROVIDERS_YAML, encoding="utf-8") as f:
            doc = yaml.safe_load(f) or {}
    return doc if isinstance(doc, dict) else {}


def save_raw(doc: dict) -> None:
    doc["updated_at"] = _now_stamp()
    data = yaml.safe_dump(doc, allow_unicode=True, sort_keys=False)
    with _lock:
        os.makedirs(os.path.dirname(PROVIDERS_YAML), exist_ok=True)
        if os.path.exists(PROVIDERS_YAML):
            import shutil
            shutil.copyfile(PROVIDERS_YAML, PROVIDERS_YAML + ".bak")
        tmp = PROVIDERS_YAML + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(data)
        os.replace(tmp, PROVIDERS_YAML)  # 原子替换：服务端轮询永远读到完整文件


def _mask_value(v: str) -> str:
    v = str(v or "")
    if len(v) <= 8:
        return "••••"
    return f"••••{v[-4:]}"


def _is_masked(v: str) -> bool:
    return isinstance(v, str) and v.startswith("•••")


def mask_doc(doc: dict) -> dict:
    """深拷贝并把敏感字段打码（用于返回前端展示）。"""
    def walk(obj):
        if isinstance(obj, dict):
            out = {}
            for k, v in obj.items():
                if _sensitive_key(k) and isinstance(v, (str, int)):
                    out[k] = _mask_value(v)
                else:
                    out[k] = walk(v)
            return out
        if isinstance(obj, list):
            return [walk(x) for x in obj]
        return obj
    return walk(copy.deepcopy(doc))


def _section(doc: dict, kind_url: str) -> dict:
    sec = doc.get(kind_url)
    if not isinstance(sec, dict):
        sec = {}
        doc[kind_url] = sec
    return sec


def list_profiles(kind_url: str) -> dict:
    doc = load_raw()
    return mask_doc(_section(doc, kind_url))


def upsert_profile(kind_url: str, name: str, params: dict) -> dict:
    """新增/更新档案。params 中敏感字段为空或打码值 → 保留旧值。"""
    if not name or not name.replace("_", "").replace("-", "").isalnum():
        raise ValueError("档案名只允许字母/数字/下划线/中划线")
    with _lock:
        doc = load_raw()
        sec = _section(doc, kind_url)
        old = sec.get(name) if isinstance(sec.get(name), dict) else {}
        merged = copy.deepcopy(old)
        _merge_preserving(merged, params or {})
        # 显式布尔 false 必须能覆盖 true（上面 v is not None 已覆盖；bool False 不是 None）
        sec[name] = merged
        save_raw(doc)
    return {"name": name, "profile": mask_doc(merged)}


def delete_profile(kind_url: str, name: str) -> None:
    with _lock:
        doc = load_raw()
        sec = _section(doc, kind_url)
        if name not in sec:
            raise KeyError(f"档案 {name} 不存在")
        active_name = (doc.get("active") or {}).get(PROFILE_KINDS.get(kind_url, ""))
        if active_name == name:
            raise ValueError(f"{name} 是当前生效档案，请先切换到其它档案")
        del sec[name]
        save_raw(doc)


def activate_profile(kind_url: str, name: str) -> dict:
    """把 active 指针切到指定档案并 bump updated_at（触发服务端轮询生效）。"""
    kind_upper = PROFILE_KINDS.get(kind_url)
    if not kind_upper:
        raise ValueError(f"未知类别 {kind_url}")
    with _lock:
        doc = load_raw()
        sec = _section(doc, kind_url)
        if name not in sec:
            raise KeyError(f"档案 {name} 不存在")
        doc.setdefault("active", {})[kind_upper] = name
        save_raw(doc)
    return {"active": doc["active"]}


def _merge_preserving(dst: dict, src: dict) -> None:
    """递归合并 src → dst：敏感字段空值/打码值跳过（保留旧值），None 显式删键。"""
    for k, v in (src or {}).items():
        k_s = str(k)
        if _sensitive_key(k_s):
            sv = "" if v is None else str(v).strip()
            if not sv or _is_masked(sv):
                continue
            dst[k] = sv
        elif v is None:
            dst.pop(k, None)
        elif isinstance(v, dict):
            child = copy.deepcopy(dst.get(k)) if isinstance(dst.get(k), dict) else {}
            _merge_preserving(child, v)
            dst[k] = child
        elif isinstance(v, list):
            old = dst.get(k) if isinstance(dst.get(k), list) else []
            items = []
            for index, item in enumerate(v):
                if isinstance(item, dict):
                    child = copy.deepcopy(old[index]) if index < len(old) and isinstance(old[index], dict) else {}
                    _merge_preserving(child, item)
                    items.append(child)
                else:
                    items.append(copy.deepcopy(item))
            dst[k] = items
        else:
            dst[k] = v


def get_misc() -> dict:
    doc = load_raw()
    return mask_doc({"openviking": doc.get("openviking") or {},
                     "plugins": doc.get("plugins") or {}})


def set_misc(openviking: dict | None, plugins: dict | None) -> dict:
    with _lock:
        doc = load_raw()
        # 深合并而非整节替换：防止前端回传打码值把真实密钥冲掉
        if openviking is not None:
            cur = doc.get("openviking") or {}
            _merge_preserving(cur, openviking)
            doc["openviking"] = cur
        if plugins is not None:
            cur = doc.get("plugins") or {}
            _merge_preserving(cur, plugins)
            doc["plugins"] = cur
        save_raw(doc)
    return get_misc()
