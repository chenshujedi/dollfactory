import os
import json
import uuid
import asyncio
import traceback
import hashlib
import shutil
import struct
import tempfile
import fcntl
import time
import websockets

from config.logger import setup_logging
from core.providers.tts.base import TTSProviderBase
from core.providers.tts.dto.dto import InterfaceType
from core.utils.tts import MarkdownCleaner, convert_percentage_to_range
from core.utils import textUtils

TAG = __name__
logger = setup_logging()

# ===== 火山方舟 Agent Plan TTS Gateway 协议常量 =====
PROTOCOL_VERSION = 0b0001
HEADER_SIZE = 0b0001
FULL_CLIENT_REQUEST = 0b0001
AUDIO_ONLY_RESPONSE = 0b1011
FULL_SERVER_RESPONSE = 0b1001
ERROR_INFORMATION = 0b1111

MsgTypeFlagWithEvent = 0b100
JSON = 0b0001
COMPRESSION_NO = 0b0000

EVENT_Start_Connection = 1
EVENT_FinishConnection = 2
EVENT_ConnectionStarted = 50
EVENT_ConnectionFailed = 51
EVENT_ConnectionFinished = 52
EVENT_StartSession = 100
EVENT_FinishSession = 102
EVENT_SessionStarted = 150
EVENT_SessionFinished = 152
EVENT_SessionFailed = 153
EVENT_TaskRequest = 200
EVENT_TTSSentenceStart = 350
EVENT_TTSSentenceEnd = 351
EVENT_TTSResponse = 352


def header_bytes(message_type, flags, serial=JSON, compression=COMPRESSION_NO):
    return bytes([
        (PROTOCOL_VERSION << 4) | HEADER_SIZE,
        (message_type << 4) | flags,
        (serial << 4) | compression,
        0,
    ])


def optional_bytes(event=None, sessionId=None):
    b = bytearray()
    if event is not None:
        b.extend(event.to_bytes(4, "big", signed=True))
    if sessionId is not None:
        sid = str(sessionId).encode()
        b.extend(len(sid).to_bytes(4, "big", signed=True))
        b.extend(sid)
    return bytes(b)


def build_frame(header, optional=None, payload=None):
    out = bytearray(header)
    if optional:
        out.extend(optional)
    if payload:
        out.extend(len(payload).to_bytes(4, "big", signed=True))
        out.extend(payload)
    return bytes(out)


def read_res_content(res, offset):
    size = int.from_bytes(res[offset:offset + 4], "big", signed=True)
    offset += 4
    content = res[offset:offset + size].decode("utf-8", "ignore")
    offset += size
    return content, offset


def read_res_payload(res, offset):
    size = int.from_bytes(res[offset:offset + 4], "big", signed=True)
    offset += 4
    payload = res[offset:offset + size]
    offset += size
    return payload, offset


def parse_response(res):
    """解析火山方舟 TTS Gateway 下行帧。"""
    if isinstance(res, str):
        raise RuntimeError(res)
    mt = (res[1] >> 4) & 0x0F
    flags = res[1] & 0x0F
    offset = 4
    event = None
    session_id = None
    payload = None
    error_code = None
    if mt in (FULL_SERVER_RESPONSE, AUDIO_ONLY_RESPONSE):
        if flags & MsgTypeFlagWithEvent:
            event = int.from_bytes(res[offset:offset + 4], "big", signed=True)
            offset += 4
            if event == EVENT_ConnectionStarted:
                session_id, offset = read_res_content(res, offset)
            elif event == EVENT_ConnectionFailed:
                payload, offset = read_res_content(res, offset)
            elif event in (EVENT_SessionStarted, EVENT_SessionFailed, EVENT_SessionFinished):
                session_id, offset = read_res_content(res, offset)
                payload, offset = read_res_content(res, offset)
            else:
                session_id, offset = read_res_content(res, offset)
                payload, offset = read_res_payload(res, offset)
    elif mt == ERROR_INFORMATION:
        error_code = int.from_bytes(res[offset:offset + 4], "big", signed=True)
        offset += 4
        payload, offset = read_res_payload(res, offset)
    return mt, event, session_id, payload, error_code


class TTSProvider(TTSProviderBase):
    """火山方舟 Agent Plan TTS（seed-tts-2.0 / 克隆音色 ICL_uranus_*）。

    端点（二选一，按 config.ws_url 自动判定）：
      - 双流：wss://openspeech.bytedance.com/api/v3/plan/tts/bidirection
      - 单向：wss://openspeech.bytedance.com/api/v3/plan/tts/unidirectional/stream
    鉴权：X-Api-Key（即方舟 API Key）。
    音频返回格式固定为 mp3，由基类 audio_bytes_to_data_stream 用 pydub 解码并重采样为 opus。
    """

    def __init__(self, config, delete_audio_file):
        super().__init__(config, delete_audio_file)
        self.interface_type = InterfaceType.NON_STREAM

        self.api_key = config.get("api_key")
        self.ws_url = config.get(
            "ws_url",
            "wss://openspeech.bytedance.com/api/v3/plan/tts/bidirection",
        )
        self.resource_id = config.get("resource_id", "seed-tts-2.0")
        self.voice = config.get("private_voice") or config.get("speaker") or config.get("voice")

        # 双流 / 单向自动判定
        self.bidirectional = "bidirection" in self.ws_url

        self.audio_file_type = "mp3"

        default_audio_params = {
            "format": "mp3",
            "sample_rate": 24000,
            "speech_rate": 0,
            "loudness_rate": 0,
        }
        self.audio_params = {**default_audio_params, **config.get("audio_params", {})}

        # ===== TTS 音频缓存（按 text+voice+audio_params 哈希；命中则跳过云端合成）=====
        # 默认开启：TTS 为确定性合成，相同文本+音色结果稳定，缓存为纯收益。
        # dev 环境可借此把开场白/常用套话的云端字符计费降到 0。
        self.cache_enabled = bool(config.get("enable_cache", True))
        self.cache_dir = config.get("cache_dir") or os.path.join(
            config.get("output_dir", "tmp"), "tts_cache"
        )
        if self.cache_enabled:
            os.makedirs(self.cache_dir, exist_ok=True)

        # 应用百分比调整（与 huoshan 双流式保持一致）
        if "ttsVolume" in config:
            self.audio_params["loudness_rate"] = int(convert_percentage_to_range(
                config["ttsVolume"], min_val=-50, max_val=100, base_val=0
            ))
        if "ttsRate" in config:
            self.audio_params["speech_rate"] = int(convert_percentage_to_range(
                config["ttsRate"], min_val=-50, max_val=100, base_val=0
            ))
        if "ttsPitch" in config:
            self.audio_params["pitch"] = int(convert_percentage_to_range(
                config["ttsPitch"], min_val=-12, max_val=12, base_val=0
            ))
        self.cache_all_text = bool(config.get("cache_all_text", False))
        self._cache_texts = set()
        try:
            with open(config.get("cache_phrases_file", "data/tts_phrases.json"),
                      encoding="utf-8") as source:
                phrases = json.load(source).get("phrases", [])
            for phrase in phrases:
                if isinstance(phrase, str):
                    for segment in [phrase] + self.split_like_tts(phrase):
                        self._cache_texts.add(
                            textUtils.get_string_no_punctuation_or_emoji(segment)
                        )
        except (OSError, ValueError) as exc:
            logger.bind(tag=TAG).warning(f"缓存话术清单不可用: {exc}")

    # ---------- 单向流式（unidirectional/stream）----------
    def _build_uni_request(self, text):
        payload = {
            "user": {"uid": "xiaozhi-" + uuid.uuid4().hex[:8]},
            "req_params": {
                "text": text,
                "speaker": self.voice,
                "audio_params": {
                    k: v for k, v in self.audio_params.items()
                    if k in ("format", "sample_rate", "speech_rate", "loudness_rate", "pitch")
                },
            },
        }
        body = json.dumps(payload).encode("utf-8")
        return bytes([0x11, 0x10, 0x10, 0x00]) + struct.pack(">I", len(body)) + body

    # ---------- 双流（bidirection）----------
    def _build_req_params(self, text):
        return {
            "user": {"uid": "xiaozhi-" + uuid.uuid4().hex[:8]},
            "event": EVENT_TaskRequest,
            "namespace": "BidirectionalTTS",
            "req_params": {
                "text": text,
                "speaker": self.voice,
                "audio_params": {
                    k: v for k, v in self.audio_params.items()
                    if k in ("format", "sample_rate", "speech_rate", "loudness_rate", "pitch")
                },
            },
        }

    async def _tts_bidirection(self, text, ws):
        session_id = uuid.uuid4().hex
        audio = bytearray()
        completed = False

        def send(event, payload=b"{}", sid=None):
            return ws.send(build_frame(
                header_bytes(FULL_CLIENT_REQUEST, MsgTypeFlagWithEvent),
                optional_bytes(event=event, sessionId=sid),
                json.dumps(payload).encode("utf-8") if isinstance(payload, dict) else payload,
            ))

        # 1) StartConnection
        await send(EVENT_Start_Connection)
        # 2) StartSession（仅开会话，文本置空）
        await send(EVENT_StartSession, self._build_req_params(""), session_id)
        # 3) TaskRequest（实际文本）
        await send(EVENT_TaskRequest, self._build_req_params(text), session_id)
        # 4) 文本发完，立即 FinishSession 触发服务端收尾
        await send(EVENT_FinishSession, b"{}", session_id)

        while True:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=self.tts_timeout + 10)
            except asyncio.TimeoutError:
                logger.bind(tag=TAG).warning("TTS 双流接收超时")
                break
            try:
                mt, ev, _sid, pl, ec = parse_response(raw)
            except RuntimeError as e:
                logger.bind(tag=TAG).error(f"TTS 服务返回文本错误: {e}")
                break
            if mt == ERROR_INFORMATION:
                err = pl.decode("utf-8", "ignore") if pl else f"ec={ec}"
                logger.bind(tag=TAG).error(f"TTS 服务返回错误: {err}")
                break
            if ev == EVENT_ConnectionStarted or ev == EVENT_SessionStarted:
                continue
            if mt == AUDIO_ONLY_RESPONSE and ev == EVENT_TTSResponse and pl:
                audio.extend(pl)
                continue
            if ev == EVENT_SessionFinished or ev == EVENT_ConnectionFinished:
                completed = ev == EVENT_SessionFinished
                break
        if not completed:
            raise RuntimeError("TTS session did not finish; partial audio discarded")
        return bytes(audio)

    async def _tts_unidirectional(self, text, ws):
        audio = bytearray()
        completed = False
        await ws.send(self._build_uni_request(text))
        while True:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=self.tts_timeout + 10)
            except asyncio.TimeoutError:
                logger.bind(tag=TAG).warning("TTS 单向接收超时")
                break
            if isinstance(raw, str):
                continue
            mt, fl, ev, pl = self._parse_uni(raw)
            if mt == ERROR_INFORMATION:
                err = pl.decode("utf-8", "ignore") if pl else "未知错误"
                logger.bind(tag=TAG).error(f"TTS 服务返回错误: {err}")
                break
            if mt == AUDIO_ONLY_RESPONSE and ev == EVENT_TTSResponse and pl:
                audio.extend(pl)
            if ev in (EVENT_SessionFinished, EVENT_SessionFailed):
                completed = ev == EVENT_SessionFinished
                break
        if not completed:
            raise RuntimeError("TTS session did not finish; partial audio discarded")
        return bytes(audio)

    @staticmethod
    def _parse_uni(res):
        message_type = (res[1] >> 4) & 0x0F
        flags = res[1] & 0x0F
        offset = 4
        event = None
        payload = None
        if flags & MsgTypeFlagWithEvent:
            event = int.from_bytes(res[offset:offset + 4], "big", signed=True)
            offset += 4
            if event == 50:
                _, offset = read_res_content(res, offset)
            elif event == 51:
                _, offset = read_res_content(res, offset)
            elif event in (150, EVENT_SessionFailed, EVENT_SessionFinished):
                _, offset = read_res_content(res, offset)
                _, offset = read_res_content(res, offset)
            else:
                _, offset = read_res_content(res, offset)
                payload, offset = read_res_payload(res, offset)
        elif message_type == ERROR_INFORMATION:
            offset += 4
            payload, offset = read_res_payload(res, offset)
        return message_type, flags, event, payload

    def _tts_cache_path(self, text):
        # 音色可能被角色路由在运行时覆盖（connection.py 直接改 self.voice），
        # 因此缓存键必须实时读取，不能使用 __init__ 时的快照。
        # 运行时切句会去掉首尾标点，而 to_tts() 等直调路径会保留标点；
        # 只对缓存键做首尾标点归一化，合成文本不变，从而共享同一份音频。
        key_text = textUtils.get_string_no_punctuation_or_emoji(text or "")
        identity = {
            "version": 2, "text": key_text, "voice": self.voice,
            "endpoint": self.ws_url, "resource": self.resource_id,
            "audio": self.audio_params,
        }
        key = hashlib.sha256(
            json.dumps(identity, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        return os.path.join(self.cache_dir, key + ".mp3")

    @staticmethod
    def split_like_tts(text):
        """按 TTS 播放时的切句规则拆分文本，保证预热缓存键与运行时一致。"""
        first_puncts = ("，", "~", "、", ",", "。", "？", "?", "！", "!", "；", ";", "：")
        puncts = ("。", "？", "?", "！", "!", "；", ";", "：")
        result = []
        remaining = text or ""
        first = True
        while remaining:
            use = first_puncts if first else puncts
            positions = [remaining.find(p) for p in use if remaining.find(p) != -1]
            if not positions:
                break
            idx = min(positions)
            raw = remaining[: idx + 1]
            segment = textUtils.get_string_no_punctuation_or_emoji(raw)
            if segment:
                result.append(segment)
            remaining = remaining[idx + 1 :]
            first = False
        tail = textUtils.get_string_no_punctuation_or_emoji(remaining)
        if tail:
            result.append(tail)
        return result

    async def prewarm(self, texts):
        """把常见话术预合成到本地缓存，返回统计信息。"""
        stats = {"hit": 0, "synth": 0, "failed": 0}
        if not self.cache_enabled:
            return stats
        for raw in texts or []:
            for segment in dict.fromkeys([raw] + self.split_like_tts(raw)):
                cache_path = self._tts_cache_path(segment)
                if os.path.isfile(cache_path) and os.path.getsize(cache_path) > 0:
                    stats["hit"] += 1
                    continue
                try:
                    data = await self.text_to_speak(segment, None)
                    if data:
                        stats["synth"] += 1
                    else:
                        stats["failed"] += 1
                except Exception as exc:
                    stats["failed"] += 1
                    logger.bind(tag=TAG).warning(f"[TTS预热失败] {segment}: {exc}")
        return stats

    async def text_to_speak(self, text, output_file):
        filtered = MarkdownCleaner.clean_markdown(text)
        eligible = self.cache_enabled and (
            self.cache_all_text
            or textUtils.get_string_no_punctuation_or_emoji(filtered) in self._cache_texts
        )
        if not eligible:
            return await self._text_to_speak_locked(text, output_file, False)
        # flock works across provider instances, threads, and asyncio event loops.
        with open(self._tts_cache_path(filtered) + ".lock", "a") as lock:
            deadline = time.monotonic() + self.tts_timeout + 10
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("TTS cache lock timeout")
                    await asyncio.sleep(0.05)
            try:
                return await self._text_to_speak_locked(text, output_file, True)
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    async def _text_to_speak_locked(self, text, output_file, use_cache):
        try:
            filtered_text = MarkdownCleaner.clean_markdown(text)
            if not filtered_text:
                return b"" if not output_file else None

            # ===== TTS 音频缓存命中：跳过云端合成 =====
            cache_path = None
            if use_cache:
                cache_path = self._tts_cache_path(filtered_text)
                if os.path.isfile(cache_path) and os.path.getsize(cache_path) > 0:
                    logger.bind(tag=TAG).info(
                        f"[TTS缓存命中] 跳过云端合成，省 {len(filtered_text)} 字符"
                    )
                    if output_file:
                        os.makedirs(os.path.dirname(output_file) or ".", exist_ok=True)
                        shutil.copyfile(cache_path, output_file)
                        return None
                    with open(cache_path, "rb") as f:
                        return f.read()

            headers = {
                "X-Api-Key": self.api_key,
                "X-Api-Resource-Id": self.resource_id,
                "X-Api-Request-Id": str(uuid.uuid4()),
                "X-Api-Connect-Id": str(uuid.uuid4()),
            }

            async with websockets.connect(
                self.ws_url, additional_headers=headers, max_size=100_000_000
            ) as ws:
                if self.bidirectional:
                    data = await self._tts_bidirection(filtered_text, ws)
                else:
                    data = await self._tts_unidirectional(filtered_text, ws)

            # 首次合成成功 → 落缓存（相同文本+音色下次直接命中）
            if use_cache and data and cache_path:
                temporary = None
                try:
                    with tempfile.NamedTemporaryFile(
                        dir=self.cache_dir, prefix=".tts-", delete=False
                    ) as f:
                        temporary = f.name
                        f.write(data)
                        f.flush()
                        os.fsync(f.fileno())
                    os.replace(temporary, cache_path)
                except Exception as e:
                    logger.bind(tag=TAG).warning(f"[TTS缓存写入失败] {e}")
                finally:
                    if temporary and os.path.exists(temporary):
                        os.unlink(temporary)

            if output_file:
                os.makedirs(os.path.dirname(output_file) or ".", exist_ok=True)
                with open(output_file, "wb") as f:
                    f.write(data)
                return None
            return data
        except Exception as e:
            logger.bind(tag=TAG).error(
                f"火山方舟 TTS 合成失败: {e}\n{traceback.format_exc()}"
            )
            raise
