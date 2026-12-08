"""商用 API 服务商档案加载/合并器。

data/api_providers.yaml 是所有外部商用 API 的唯一真源（多套 profile + active 指针）。
本模块把它「翻译」成 config.yaml 的原生结构并就地合并进运行时 config：
  - active.LLM=ark_plan_mini  →  selected_module.LLM="ark_plan_mini" 且 config["LLM"]["ark_plan_mini"]={...}
  - active.Embedding          →  config["RAG"]["embedding"] 增量合并
  - openviking / plugins      →  对应全局块增量合并
下游 modules_initialize 工厂因此零改动；websocket_server 轮询本文件变更后
按 diff 重建对应全局模块，实现不重启切换供应商。

线程/协程模型：patch_config 只做 dict 就地更新（GIL 下安全）；由调用方持有
config_lock 串行化「读文件→比对→打补丁→重建模块」整个事务。
"""
import os
import copy
import threading

import yaml

from config.logger import setup_logging

TAG = __name__
logger = setup_logging()

# data/api_providers.yaml 绝对路径（core/utils → 上溯两级 = 服务端根）
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROVIDERS_PATH = os.path.join(_PROJECT_ROOT, "data", "api_providers.yaml")

# 支持 profile 化的类别：yaml 小写节名 ↔ selected_module 大写键
_KINDS = ("LLM", "TTS", "ASR", "Memory")
_EMBEDDING_ACTIVE_KEY = "Embedding"

_yaml_lock = threading.Lock()


def load_doc() -> dict | None:
    """读取档案文件。缺失/损坏返回 None（调用方保持现状并告警）。"""
    if not os.path.exists(PROVIDERS_PATH):
        return None
    try:
        with _yaml_lock:
            with open(PROVIDERS_PATH, encoding="utf-8") as f:
                doc = yaml.safe_load(f) or {}
        return doc if isinstance(doc, dict) else None
    except Exception as e:
        logger.bind(tag=TAG).error(f"api_providers.yaml 解析失败(沿用现状): {e}")
        return None


def _deep_merge(dst: dict, src: dict) -> None:
    """递归合并 src → dst（dst 被修改；src 中的标量/None 直接覆盖）。"""
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _deep_merge(dst[k], v)
        else:
            dst[k] = v


def patch_config(config: dict, doc: dict) -> dict:
    """把档案按 active 指针注入运行时 config（就地修改）。

    Returns:
        {"applied": [KIND,...], "skipped": [(KIND, 原因), ...]} 供调用方记日志。
    """
    applied, skipped = [], []
    active = doc.get("active") or {}
    if not isinstance(active, dict):
        return {"applied": applied, "skipped": skipped}

    for kind in _KINDS:
        name = active.get(kind)
        pool = doc.get(kind.lower()) or {}
        prof = pool.get(name) if isinstance(pool, dict) else None
        if not name or not isinstance(prof, dict):
            if name:
                skipped.append((kind, f"档案 {name!r} 不存在或非对象"))
            continue
        params = copy.deepcopy({k: v for k, v in prof.items() if not str(k).startswith("_")})
        config.setdefault(kind, {})[name] = params
        config.setdefault("selected_module", {})[kind] = name
        applied.append(kind)

    # Embedding：只增量合并该档案的字段，保留 RAG.embedding 其它既有配置
    emb_name = active.get(_EMBEDDING_ACTIVE_KEY)
    emb_pool = doc.get("embedding") or {}
    emb_prof = emb_pool.get(emb_name) if isinstance(emb_pool, dict) else None
    if emb_name and isinstance(emb_prof, dict):
        _deep_merge(config.setdefault("RAG", {}).setdefault("embedding", {}),
                    copy.deepcopy(emb_prof))
        applied.append(_EMBEDDING_ACTIVE_KEY)

    # OpenViking / plugins 全局块
    ov = doc.get("openviking")
    if isinstance(ov, dict) and ov:
        _deep_merge(config.setdefault("OpenVikingContext", {}), copy.deepcopy(ov))
    plg = doc.get("plugins")
    if isinstance(plg, dict) and plg:
        _deep_merge(config.setdefault("plugins", {}), copy.deepcopy(plg))

    return {"applied": applied, "skipped": skipped}


def diff_kinds(old_active: dict, new_active: dict) -> set:
    """比对两次 active 指针，返回发生变化的 KIND 集合。"""
    changed = set()
    for k in set(list(old_active.keys()) + list(new_active.keys())):
        if old_active.get(k) != new_active.get(k):
            changed.add(k)
    return changed
