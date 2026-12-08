"""把常见话术预合成到本地 TTS 缓存（tmp/tts_cache）。

用法（容器内）：
    python scripts/prewarm_tts_cache.py

也可由 app.py 在启动后自动在后台执行，开关：config.yaml -> tts_cache_prewarm。
"""
import asyncio
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.logger import setup_logging
from config.config_loader import load_config

TAG = "tts_prewarm"
logger = setup_logging()

def _load_phrase_file(config):
    configured = (config or {}).get("tts_cache_phrases_file") or "data/tts_phrases.json"
    path = Path(configured)
    if not path.is_absolute():
        path = ROOT / path
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        return [
            item.strip()
            for item in (doc.get("phrases") or [])
            if isinstance(item, str) and item.strip()
        ]
    except FileNotFoundError:
        return []
    except Exception as exc:
        logger.bind(tag=TAG).warning(f"读取话术清单失败 {path}: {exc}")
        return []


def _load_role_voices():
    """本地角色镜像里出现过的音色（缓存键按音色隔离，必须逐个预热）。"""
    path = ROOT / "data" / "doll_roles.json"
    try:
        roles = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    return sorted(
        {
            (role.get("tts_voice") or "").strip()
            for role in roles.values()
            if (role.get("tts_voice") or "").strip()
        }
    )


def _merge(total, stats):
    for key in total:
        total[key] += stats.get(key, 0)


async def prewarm(config, log=None):
    log = log or logger
    cfg = copy.deepcopy(config or {})
    try:
        from core.utils import api_providers

        doc = api_providers.load_doc()
        if doc:
            api_providers.patch_config(cfg, doc)
    except Exception as exc:
        log.bind(tag=TAG).warning(f"应用商用API档案失败，使用当前配置: {exc}")

    try:
        from core.utils.modules_initialize import initialize_tts

        provider = initialize_tts(cfg)
    except Exception as exc:
        log.bind(tag=TAG).warning(f"TTS 初始化失败，跳过预热: {exc}")
        return None
    if provider is None or not getattr(provider, "cache_enabled", False):
        log.bind(tag=TAG).info("TTS 缓存未启用，跳过预热")
        return None

    phrases = _load_phrase_file(cfg)
    error_text = cfg.get("system_error_response") or "主人，小智现在有点忙，我们稍后再试吧。"
    if error_text not in phrases:
        phrases.append(error_text)

    total = {"hit": 0, "synth": 0, "failed": 0}
    default_voice = getattr(provider, "voice", None)
    voices = [default_voice] + [
        voice for voice in _load_role_voices() if voice != default_voice
    ]
    try:
        for voice in voices:
            provider.voice = voice
            stats = await provider.prewarm(phrases)
            _merge(total, stats)
            log.bind(tag=TAG).info(
                f"音色 {voice}: 命中 {stats['hit']}，新合成 {stats['synth']}，失败 {stats['failed']}"
            )
    finally:
        provider.voice = default_voice

    log.bind(tag=TAG).info(
        f"TTS 常见话术预热完成：命中 {total['hit']}，新合成 {total['synth']}，失败 {total['failed']}"
    )
    return total


async def prewarm_in_background(config, log=None):
    if not (config or {}).get("tts_cache_prewarm", True):
        return
    await asyncio.sleep(2)
    try:
        await prewarm(config, log)
    except Exception as exc:
        (log or logger).bind(tag=TAG).warning(f"后台预热失败: {exc}")


async def _main():
    config = await load_config()
    await prewarm(config)


if __name__ == "__main__":
    asyncio.run(_main())
