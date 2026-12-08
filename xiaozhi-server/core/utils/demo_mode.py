"""奕念 Demo 连接级配置（仅对命中角色的设备生效，不影响栾念等其它角色）。

设计要点：
- 只修改当前连接自己的 config 副本（ConnectionHandler.__init__ 已 deepcopy）；
- 必须在 _initialize_components 最前面调用，早于 TTS/ASR/Memory/Intent 初始化；
- 固定台词走独立通道：不调用 LLM、不写 STT 字幕、不进对话历史。
"""
import asyncio
import json
import os
import time
import uuid

from core.providers.tts.dto.dto import ContentType, SentenceType, TTSMessageDTO

TAG = __name__

_lines_cache = {"mtime": 0.0, "lines": {}}


def _norm_mac(value: str) -> str:
    return "".join(ch for ch in (value or "").upper() if ch.isalnum())


def _match_demo_role(conn, demo: dict) -> bool:
    from core.utils.doll_role_resolver import resolve

    devices = {_norm_mac(x) for x in (demo.get("device_ids") or []) if x}
    mac = _norm_mac(getattr(conn, "device_id", "") or "")
    if devices and mac in devices:
        return True

    roles = set(demo.get("role_names") or [])
    if not roles:
        return False
    role = resolve(getattr(conn, "device_id", None)) or {}
    name = role.get("name")
    if name in roles:
        conn._demo_role_name = name
        return True
    return False


def apply_demo_profile(conn) -> bool:
    demo = conn.config.get("demo") or {}
    if not demo.get("enabled"):
        return False
    try:
        if not _match_demo_role(conn, demo):
            return False
    except Exception:
        return False

    conn._demo_mode = True

    # 会话生命周期：长停顿不断连；超时任务同步重算
    idle = int(demo.get("close_connection_no_voice_time", 600))
    conn.config["close_connection_no_voice_time"] = idle
    conn.timeout_seconds = idle + 60

    # 退出词：演员说「关闭」也不掐断
    conn.config["exit_commands"] = []
    conn.cmd_exit = []

    # 唤醒/问候：固定台词与即兴回答都不走唤醒词应答
    conn.config["wakeup_words"] = []
    conn.config["enable_wakeup_words_response_cache"] = False
    conn.config["enable_greeting"] = False

    # 错误兜底话术
    conn.config["system_error_response"] = demo.get(
        "system_error_response", "……等一下，我再说一遍。"
    )

    # 回复长度：关闭提示词硬约束与 60 字/2 句流式截断
    conn.config["reply_len_constraint"] = ""
    conn.config["reply_limit"] = {"enabled": False}

    # 提示词模板：PromptManager 在 __init__ 已加载，需重载
    conn.config["prompt_template"] = demo.get(
        "prompt_template", "data/demo-yinian-prompt.txt"
    )
    try:
        conn.prompt_manager.config = conn.config
        conn.prompt_manager._load_base_template()
    except Exception:
        pass

    # 意图/工具：全部关闭（不触发音乐、天气、退出、角色切换）
    conn.config.setdefault("selected_module", {})["Intent"] = "nointent"
    conn.intent = None
    conn.intent_type = "nointent"
    conn.load_function_plugin = False

    # 记忆：连接级禁用（不召回、不保存，避免人设被拍摄台词污染）
    conn.memory = None

    # TTS：按当前生效档案覆盖语速/音量（档案名由 api_providers 热加载决定）
    tts_name = (conn.config.get("selected_module") or {}).get("TTS")
    if tts_name:
        conn.config.setdefault("TTS", {}).setdefault(tts_name, {})["audio_params"] = dict(
            demo.get("tts_audio_params") or {}
        )

    # ASR：放宽空闲超时，避免 4G 抖动触发 45000081
    asr_name = (conn.config.get("selected_module") or {}).get("ASR")
    if asr_name:
        conn.config.setdefault("ASR", {}).setdefault(asr_name, {})[
            "idle_timeout"
        ] = float(demo.get("asr_idle_timeout", 10.0))

    return True


def _load_lines(conn) -> dict:
    demo = conn.config.get("demo") or {}
    path = demo.get("lines_file", "data/demo_yinian_lines.json")
    try:
        mtime = os.path.getmtime(path)
        if _lines_cache["mtime"] != mtime:
            with open(path, encoding="utf-8") as f:
                _lines_cache["lines"] = (json.load(f) or {}).get("lines", {})
            _lines_cache["mtime"] = mtime
    except Exception:
        return {}
    return _lines_cache["lines"]


async def play_demo_line(conn, key: str) -> bool:
    """按 key 播放固定台词；不调用 LLM、不写字幕、不进对话历史。"""
    if not key:
        return False

    # 设备可能在建连后立刻上报 [demo_say]，此时 Demo Profile/TTS 仍在初始化：
    # 最多等 3 秒，等 _demo_mode 与 tts 都就绪（与 [device_call] 分支一致）。
    start = time.time()
    while time.time() - start < 3:
        if getattr(conn, "_demo_mode", False) and conn.tts:
            break
        await asyncio.sleep(0.1)

    if not getattr(conn, "_demo_mode", False):
        return False
    if not conn.tts:
        conn.logger.bind(tag=TAG).warning("TTS 未就绪，Demo 台词播放失败")
        return False

    item = _load_lines(conn).get(key)
    if not item:
        conn.logger.bind(tag=TAG).warning(f"未找到 Demo 台词: {key}")
        return False

    text = item.get("text") or ""
    delay = float(item.get("delay_ms", 0)) / 1000.0
    if delay:
        await asyncio.sleep(delay)

    sentence_id = uuid.uuid4().hex
    conn.sentence_id = sentence_id
    conn.tts.store_tts_text(sentence_id, text)
    conn.tts.tts_text_queue.put(
        TTSMessageDTO(
            sentence_id=sentence_id,
            sentence_type=SentenceType.FIRST,
            content_type=ContentType.ACTION,
        )
    )
    conn.tts.tts_one_sentence(
        conn, ContentType.TEXT, content_detail=text, sentence_id=sentence_id
    )
    conn.tts.tts_text_queue.put(
        TTSMessageDTO(
            sentence_id=sentence_id,
            sentence_type=SentenceType.LAST,
            content_type=ContentType.ACTION,
        )
    )
    conn.logger.bind(tag=TAG).info(f"播放 Demo 台词: {key} -> {text}")
    return True
