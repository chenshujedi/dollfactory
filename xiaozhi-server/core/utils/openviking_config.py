"""OpenViking Context 配置读取（混合后端用）。

读取顺序（与服务器运行时一致）：
  1. config.yaml 顶层 OpenVikingContext 块（默认）
  2. data/.config.yaml 覆盖层（运行时覆盖，优先级更高）
  3. 环境变量（最高优先级，推荐用于 api_key，避免硬编码）

无论 RAG/Memory provider 以何种方式被构造，都通过本模块拿到统一的
OpenVikingContext 配置，避免在多个 provider 间重复传参。
"""
import os
import yaml

from config.config_loader import get_project_dir


def _load_merged():
    base = get_project_dir() + "config.yaml"
    custom = get_project_dir() + "data/.config.yaml"

    def _rd(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
        except Exception:
            return {}

    merged = _rd(base)
    custom_cfg = _rd(custom)
    # 顶层浅合并（OpenVikingContext 是顶层块）
    for k, v in custom_cfg.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = {**merged[k], **v}
        else:
            merged[k] = v
    return merged


def get_openviking_config():
    """返回合并后的 OpenVikingContext 配置字典（含环境变量覆盖）。"""
    merged = _load_merged()
    cfg = dict(merged.get("OpenVikingContext", {}) or {})

    # 环境变量覆盖（推荐：密钥走环境变量）
    if os.environ.get("OPENVIKING_API_KEY"):
        cfg["api_key"] = os.environ["OPENVIKING_API_KEY"]
    if os.environ.get("OPENVIKING_BASE_URL"):
        cfg["base_url"] = os.environ["OPENVIKING_BASE_URL"]
    if os.environ.get("OPENVIKING_AGENT_PREFIX"):
        cfg["agent_id_prefix"] = os.environ["OPENVIKING_AGENT_PREFIX"]
    return cfg


def is_cloud_enabled(cfg=None):
    """云端是否真正可用：enabled 且具备 api_key。否则应走本地回退。"""
    if cfg is None:
        cfg = get_openviking_config()
    if not cfg.get("enabled", False):
        return False
    if not cfg.get("api_key"):
        return False
    return True
