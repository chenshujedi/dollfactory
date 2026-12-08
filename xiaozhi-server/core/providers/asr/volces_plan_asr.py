import json
import gzip
import uuid
import asyncio
import websockets
import struct
import logging
import time
from core.providers.asr.base import ASRProviderBase
from config.logger import setup_logging
from core.providers.asr.dto.dto import InterfaceType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.connection import ConnectionHandler

TAG = __name__
logger = setup_logging()

# 协议常量（火山方舟 Agent Plan 流式语音识别 2.0：sauc 协议 + plan 端点 + X-Api-Key 鉴权）
V1 = 0b0001
CLIENT_FULL_REQUEST = 0b0001
CLIENT_AUDIO_ONLY_REQUEST = 0b0010
SERVER_FULL_RESPONSE = 0b1001
SERVER_ERROR_RESPONSE = 0b1111
POS_SEQUENCE = 0b0001
NEG_WITH_SEQUENCE = 0b0011
JSON_SER = 0b0001
NO_SERIALIZATION = 0b0000
GZIP = 0b0001


def _header_bytes(msg_type, flags, ser=JSON_SER, comp=GZIP):
    return bytes([(V1 << 4) | 1, (msg_type << 4) | flags, (ser << 4) | comp, 0x00])


class ASRProvider(ASRProviderBase):
    def __init__(self, config, delete_audio_file):
        super().__init__()
        self.interface_type = InterfaceType.STREAM
        self.config = config
        self.text = ""
        self.partial_text = ""
        self.last_definite = ""
        # 流式 ASR 具备实时文本，可参与语义判停
        self.supports_partial = True
        self.asr_ws = None
        self.forward_task = None
        self.endpoint_task = None
        self._last_voice_monotonic = 0.0
        self.is_processing = False
        self._is_stopping = False
        self.seq = 1

        # 空闲看门狗：火山 plan/sauc 服务端在超过 ~8s 未收到音频包时会以
        # 45000081 (waiting next packet timeout) 断开会话。为避免被动被杀，
        # 当本地超过 idle_timeout 秒未发送音频包（静音/TTS 播放期）时，
        # 主动发送结束帧并优雅关闭会话，下次有语音再重建。
        self.idle_timeout = float(config.get("idle_timeout", 7.0))
        self._last_audio_time = 0.0

        # 方舟 ark key（X-Api-Key 鉴权）
        self.api_key = config.get("api_key")
        # 资源ID：豆包流式语音识别模型2.0
        self.resource_id = config.get("resource_id", "volc.seedasr.sauc.duration")

        self.output_dir = config.get("output_dir", "tmp/")
        self.delete_audio_file = delete_audio_file

        # plan/sauc 双流端点（带 plan 前缀，ark key 才能鉴权通过）
        self.ws_url = config.get(
            "ws_url",
            "wss://openspeech.bytedance.com/api/v3/plan/sauc/bigmodel_async",
        )
        self.uid = config.get("uid", "streaming_asr_service")
        self.format = config.get("format", "pcm")
        self.codec = config.get("codec", "raw")
        self.rate = config.get("sample_rate", 16000)
        self.bits = config.get("bits", 16)
        self.channel = config.get("channel", 1)
        self.enable_itn = config.get("enable_itn", True)
        self.enable_punc = config.get("enable_punc", True)
        self.enable_ddc = config.get("enable_ddc", True)
        self.show_utterances = config.get("show_utterances", True)
        self.enable_nonstream = config.get("enable_nonstream", False)
        self.end_window_size = int(config.get("end_window_size", 800))

    async def open_audio_channels(self, conn):
        await super().open_audio_channels(conn)

    def ark_auth(self):
        reqid = str(uuid.uuid4())
        return {
            "X-Api-Key": self.api_key,
            "X-Api-Resource-Id": self.resource_id,
            "X-Api-Request-Id": reqid,
            "X-Api-Connect-Id": reqid,
            "X-Api-Sequence": "-1",
        }

    def construct_request(self, reqid):
        return {
            "user": {"uid": self.uid},
            "audio": {
                "format": self.format,
                "codec": self.codec,
                "rate": self.rate,
                "bits": self.bits,
                "channel": self.channel,
                "sample_rate": self.rate,
            },
            "request": {
                "model_name": "bigmodel",
                "enable_itn": self.enable_itn,
                "enable_punc": self.enable_punc,
                "enable_ddc": self.enable_ddc,
                "show_utterances": self.show_utterances,
                "result_type": "full",
                "enable_nonstream": self.enable_nonstream,
                "end_window_size": self.end_window_size,
            },
        }

    def build_full_request(self, seq):
        payload_bytes = gzip.compress(
            json.dumps(self.construct_request(str(uuid.uuid4()))).encode("utf-8")
        )
        req = bytearray()
        req.extend(_header_bytes(CLIENT_FULL_REQUEST, POS_SEQUENCE))
        req.extend(struct.pack(">i", seq))
        req.extend(struct.pack(">I", len(payload_bytes)))
        req.extend(payload_bytes)
        return bytes(req)

    def build_audio_request(self, seq, segment, is_last=False):
        if is_last:
            flags = NEG_WITH_SEQUENCE
            s = -seq
        else:
            flags = POS_SEQUENCE
            s = seq
        compressed = gzip.compress(segment)
        req = bytearray()
        req.extend(_header_bytes(CLIENT_AUDIO_ONLY_REQUEST, flags, ser=NO_SERIALIZATION, comp=GZIP))
        req.extend(struct.pack(">i", s))
        req.extend(struct.pack(">I", len(compressed)))
        req.extend(compressed)
        return bytes(req)

    def parse_response(self, res: bytes) -> dict:
        try:
            if len(res) < 4:
                return {"error": "响应数据长度不足"}
            header_size = res[0] & 0x0F
            message_type = res[1] >> 4
            flags = res[1] & 0x0F
            ser = res[2] >> 4
            comp = res[2] & 0x0F
            payload = res[header_size * 4:]

            if flags & 0x01:  # seq 字段
                payload = payload[4:]
            if flags & 0x02:  # last 标志
                pass
            if flags & 0x04:  # event 字段
                payload = payload[4:]

            if message_type == SERVER_ERROR_RESPONSE:
                code = struct.unpack(">i", payload[:4])[0]
                psize = struct.unpack(">I", payload[4:8])[0]
                body = payload[8:8 + psize] if psize else payload[8:]
                try:
                    obj = json.loads(body.decode("utf-8"))
                except Exception:
                    obj = {"error": body.decode("utf-8", "ignore")}
                return {"code": code, "payload_msg": obj}

            if message_type == SERVER_FULL_RESPONSE:
                psize = struct.unpack(">I", payload[:4])[0]
                payload = payload[4:4 + psize] if psize else payload[4:]

            if comp == GZIP and payload:
                try:
                    payload = gzip.decompress(payload)
                except Exception:
                    pass
            if ser == JSON_SER and payload:
                try:
                    obj = json.loads(payload.decode("utf-8"))
                    return {"payload_msg": obj, "is_last_package": bool(flags & 0x02)}
                except Exception as e:
                    logger.bind(tag=TAG).error(f"JSON解析失败: {e}")
                    return {"error": "JSON解析失败"}
            return {"payload_msg": {}}
        except Exception as e:
            logger.bind(tag=TAG).error(f"解析响应失败: {e} raw={res.hex()}")
            return {"error": str(e)}

    async def receive_audio(self, conn: "ConnectionHandler", pcm_frame, audio_have_voice):
        await super().receive_audio(conn, pcm_frame, audio_have_voice)

        # 记录最近一次发送音频的时间，供空闲看门狗判断会话是否仍处于活跃语音中
        if audio_have_voice:
            self._last_audio_time = time.time()
            self._last_voice_monotonic = time.monotonic()

        # 会话已死（is_processing=False）但 ws 引用还在（看门狗 close 进行中）：
        # 立即丢弃旧引用，允许新语音触发重建，避免语音被吞。
        if audio_have_voice and self.asr_ws is not None and not self.is_processing:
            stale_ws = self.asr_ws
            self.asr_ws = None
            self._is_stopping = False
            if stale_ws is not None:
                try:
                    asyncio.create_task(self._async_close_ws(stale_ws))
                except Exception:
                    pass
            logger.bind(tag=TAG).debug("检测到陈旧 ASR 会话，已丢弃并准备重建")

        if audio_have_voice and self.asr_ws is None and not self.is_processing:
            try:
                self.is_processing = True
                headers = self.ark_auth()
                logger.bind(tag=TAG).info(f"正在连接ASR服务(plan/sauc): {self.ws_url}")

                self.asr_ws = await websockets.connect(
                    self.ws_url,
                    additional_headers=headers,
                    max_size=1000000000,
                    ping_interval=None,
                    ping_timeout=None,
                    close_timeout=10,
                )

                # 发送初始化请求（带 seq=1）
                self.seq = 1
                full_client_request = self.build_full_request(self.seq)
                self.seq += 1
                logger.bind(tag=TAG).info("发送初始化请求")
                await self.asr_ws.send(full_client_request)

                init_res = await self.asr_ws.recv()
                result = self.parse_response(init_res)
                logger.bind(tag=TAG).info(f"收到初始化响应: {result}")
                if "code" in result and result["code"] != 1000:
                    error_msg = f"ASR服务初始化失败: {result.get('payload_msg', {}).get('error', '未知错误')}"
                    logger.bind(tag=TAG).error(error_msg)
                    raise Exception(error_msg)

                self.forward_task = asyncio.create_task(self._forward_asr_results(conn))
                self._last_voice_monotonic = time.monotonic()
                self.endpoint_task = asyncio.create_task(
                    self._watch_endpoint(conn, self.asr_ws)
                )

                # 发送缓存的音频数据。
                # 注意：必须发送全部缓存帧，而不是仅最后 10 帧。
                # 场景：会话被空闲看门狗关闭后，用户开口到重建连接之间的
                # 语音全部缓存在 conn.asr_audio 中（可能是数秒、数十帧）；
                # 若只发最后 10 帧（约 600ms），用户的整句开头会被丢弃，
                # ASR 识别不出内容 → 设备等不到回复超时断开。
                if conn.asr_audio and len(conn.asr_audio) > 0:
                    for cached_pcm in conn.asr_audio:
                        try:
                            await self.asr_ws.send(self.build_audio_request(self.seq, cached_pcm, is_last=False))
                            self.seq += 1
                        except Exception as e:
                            logger.bind(tag=TAG).info(f"发送缓存音频数据时发生错误: {e}")

            except Exception as e:
                logger.bind(tag=TAG).error(f"建立ASR连接失败: {str(e)}")
                if self.asr_ws:
                    await self.asr_ws.close()
                    self.asr_ws = None
                self.is_processing = False
                return

        # 发送当前音频数据（带递增正 seq）
        if self.asr_ws and self.is_processing and not self._is_stopping:
            try:
                await self.asr_ws.send(self.build_audio_request(self.seq, pcm_frame, is_last=False))
                self.seq += 1
            except Exception as e:
                logger.bind(tag=TAG).info(f"发送音频数据时发生错误: {e}")

        # 语义判停确认本轮结束后立即发送结束帧，不必等下一次 recv 才收尾
        if (
            conn.client_voice_stop
            and self.asr_ws
            and self.is_processing
            and not self._is_stopping
        ):
            await self._send_stop_request()

    def _update_transcript(self, result, final=False):
        """Full-mode responses replace the snapshot, preserving repeated utterances."""
        utterances = result.get("utterances") or []
        if utterances:
            self.text = "".join(
                (u.get("text") or "").strip()
                for u in utterances if u.get("definite")
            )
            self.partial_text = "".join(
                (u.get("text") or "").strip()
                for u in utterances if not u.get("definite")
            )
        elif result.get("text"):
            self.partial_text = result["text"].strip()
            self.text = ""
        if final:
            self.text = (result.get("text") or self.text + self.partial_text).strip()
            self.partial_text = ""

    async def _watch_endpoint(self, conn, ws):
        """End an inactive turn even when the device stops sending silence."""
        try:
            while self.asr_ws is ws and not conn.stop_event.is_set():
                await asyncio.sleep(0.05)
                if conn.client_listen_mode == "manual" or self._is_stopping:
                    continue
                vad = conn.vad
                if not getattr(vad, "semantic_endpoint", False):
                    continue
                fallback = getattr(vad, "semantic_fallback_ms", 3000)
                silence_ms = (time.monotonic() - self._last_voice_monotonic) * 1000
                if conn.client_have_voice and silence_ms >= fallback:
                    conn.client_voice_stop = True
                    logger.bind(tag=TAG).info(
                        f"语义判停[fallback-watchdog] 静音{int(silence_ms)}ms"
                    )
                    await self._send_stop_request()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.bind(tag=TAG).warning(f"判停看门狗退出: {exc}")

    async def _forward_asr_results(self, conn: "ConnectionHandler"):
        ws = self.asr_ws
        try:
            while self.asr_ws is ws and not conn.stop_event.is_set():
                audio_data = conn.asr_audio
                # === 关键：auto 模式下设备不发 listen stop，VAD 检测到用户说完
                # (client_voice_stop=True) 时立即主动发送结束帧(负 seq)。
                # 否则火山一直等音频、永不返回 definite 结果，设备等不到回复超时断开。
                if conn.client_voice_stop and not self._is_stopping:
                    logger.bind(tag=TAG).info(
                        "VAD 检测到语音结束(auto)，立即发送结束帧"
                    )
                    await self._send_stop_request()
                    # 发送结束帧后不 break：火山会返回最终 definite 结果，继续接收
                try:
                    # 空闲看门狗：以「距上次发送音频包的时间」计算剩余超时，
                    # 仅在真正静音（无音频包）超过 idle_timeout 时才触发，
                    # 避免在正常长语音尚未返回中间结果时被误杀。
                    idle = time.time() - self._last_audio_time
                    if self._is_stopping:
                        # 结束帧已发：给火山足够时间返回最终 definite 结果。
                        # 此前按 idle_timeout-idle 计算只剩 0.5s，最终结果稍慢即被丢弃，
                        # 导致「识别到文本但无回复」。
                        remaining = 5.0
                    else:
                        remaining = max(0.5, self.idle_timeout - idle)
                    response = await asyncio.wait_for(
                        ws.recv(), timeout=remaining
                    )
                    result = self.parse_response(response)
                    logger.bind(tag=TAG).debug(f"收到ASR结果: {result}")

                    if "code" in result:
                        logger.bind(tag=TAG).error(f"ASR服务返回错误码: {result['code']} {result.get('payload_msg')}")
                        break

                    if "payload_msg" in result:
                        payload = result["payload_msg"]
                        if "error" in payload:
                            logger.bind(tag=TAG).error(f"ASR服务返回错误: {payload.get('error')}")
                            break

                        if "result" in payload:
                            final = result.get("is_last_package", False)
                            self._update_transcript(payload["result"], final=final)
                            if final:
                                # 设备静音期不传音频帧时，服务端 VAD 无法测静音，
                                # client_voice_stop 可能一直为 False（由空闲看门狗收尾）。
                                # 只要本侧已主动发过结束帧（_is_stopping），最终文本就必须触发回复。
                                if self.text and audio_data and (
                                    conn.client_voice_stop or self._is_stopping
                                ):
                                    await self.handle_voice_stop(conn, audio_data.copy())
                                elif not self.text and getattr(conn, "_demo_mode", False):
                                    # 奕念 Demo：空识别必落到固定兜底台词，不能沉默
                                    demo_key = (conn.config.get("demo") or {}).get(
                                        "asr_empty_fallback_key"
                                    )
                                    if demo_key:
                                        from core.utils.demo_mode import play_demo_line
                                        await play_demo_line(conn, demo_key)
                                        logger.bind(tag=TAG).info(
                                            f"空识别，已播放 Demo 兜底台词: {demo_key}"
                                        )
                                break
                            utterances = payload["result"].get("utterances", [])
                            if not utterances and not payload["result"].get("text"):
                                # 静默/空结果，继续等待
                                if self.enable_multilingual if hasattr(self, "enable_multilingual") else False:
                                    continue
                                # auto 模式下设备不发 listen stop，VAD 检测到说完
                                # (client_voice_stop=True) 时主动发送结束帧，
                                # 否则火山一直等不到负 seq 结束帧，永不返回 definite 结果
                                if conn.client_voice_stop and len(audio_data) > 15:
                                    if not self._is_stopping:
                                        logger.bind(tag=TAG).info(
                                            "VAD 检测到语音结束(auto)，主动发送结束帧"
                                        )
                                        await self._send_stop_request()
                                if conn.client_listen_mode == "manual" and conn.client_voice_stop and len(audio_data) > 15:
                                    await self.handle_voice_stop(conn, audio_data)
                                continue

                except asyncio.TimeoutError:
                    # 空闲超时：主动发送结束帧并优雅关闭会话，
                    # 避免被火山服务端以 45000081 (waiting next packet timeout) 杀掉
                    if not self._is_stopping:
                        logger.bind(tag=TAG).debug(
                            f"ASR 会话空闲超过 {self.idle_timeout:.1f}s，发送结束帧"
                        )
                        # 空闲看门狗收尾也必须置位，否则 final 分支会丢弃最终文本
                        # （设备静音期不传帧，服务端 VAD 永远等不到 8 秒静音）。
                        conn.client_voice_stop = True
                        await self._send_stop_request()
                        # 不立即 break：发送结束帧后火山会返回最终 definite 结果，
                        # 继续循环接收（已放宽等待窗口，若仍无结果再关闭）
                        continue
                    logger.bind(tag=TAG).debug(
                        f"ASR 结束帧已发送但仍无结果，关闭会话"
                    )
                    self.is_processing = False
                    break
                except websockets.ConnectionClosed as e:
                    logger.bind(tag=TAG).info(
                        f"ASR服务连接已关闭 code={getattr(e, 'code', None)} reason={getattr(e, 'reason', None)!r}"
                    )
                    self.is_processing = False
                    break
                except Exception as e:
                    logger.bind(tag=TAG).error(f"处理ASR结果时发生错误: {str(e)}")
                    self.is_processing = False
                    break

        except Exception as e:
            logger.bind(tag=TAG).error(f"ASR结果转发任务发生错误: {str(e)}")
        finally:
            # 关键：先立即置 None 并复位标志，再在后台异步关闭 websocket。
            # 若在此同步 await close()，close 完成前 self.asr_ws 仍非 None，
            # 用户新语音既无法触发重连(asr_ws is None 不满足)也无法发送(not _is_stopping 不满足)，
            # 语音全部丢失 → 设备等不到响应超时断开。
            # 与 stop_ws_connection() 的「create_task 关闭 + 立即置 None」保持一致。
            if self.asr_ws is ws:
                self.asr_ws = None
                self.is_processing = False
                self._is_stopping = False
            asyncio.create_task(self._async_close_ws(ws))
            if self.asr_ws is None:
                conn.reset_audio_states()

    async def _async_close_ws(self, ws):
        """后台异步关闭 websocket，带超时保护，绝不阻塞主流程"""
        try:
            await asyncio.wait_for(ws.close(), timeout=2)
        except Exception:
            try:
                await ws.close()
            except Exception:
                pass

    def stop_ws_connection(self):
        if self.asr_ws:
            asyncio.create_task(self.asr_ws.close())
            self.asr_ws = None
        self.is_processing = False
        self._is_stopping = False

    async def _send_stop_request(self):
        """发送最后一个音频帧（负 seq + NEG 标志）通知服务器结束"""
        self._is_stopping = True
        if self.asr_ws:
            try:
                # 末帧：负 seq + NEG_WITH_SEQUENCE，payload 可为空
                last_audio_request = self.build_audio_request(self.seq, b"", is_last=True)
                await self.asr_ws.send(last_audio_request)
                logger.bind(tag=TAG).debug("已发送结束音频帧(负seq)")
            except Exception as e:
                logger.bind(tag=TAG).debug(f"发送结束音频帧时出错: {e}")

    async def speech_to_text(self, opus_data, session_id, artifacts=None):
        result = self.text
        self.text = ""
        self.partial_text = ""
        self.last_definite = ""
        return result, None

    async def close(self):
        if self.endpoint_task:
            self.endpoint_task.cancel()
            await asyncio.gather(self.endpoint_task, return_exceptions=True)
            self.endpoint_task = None
        if self.asr_ws:
            await self.asr_ws.close()
            self.asr_ws = None
        if self.forward_task:
            self.forward_task.cancel()
            try:
                await self.forward_task
            except asyncio.CancelledError:
                pass
            self.forward_task = None
        self.is_processing = False
