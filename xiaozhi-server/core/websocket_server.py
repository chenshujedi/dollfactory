import asyncio
import logging

import websockets
from config.logger import setup_logging


class SuppressInvalidHandshakeFilter(logging.Filter):
    """过滤掉无效握手错误日志（如HTTPS访问WS端口）"""

    def filter(self, record):
        msg = record.getMessage()
        suppress_keywords = [
            "opening handshake failed",
            "did not receive a valid HTTP request",
            "connection closed while reading HTTP request",
            "line without CRLF",
        ]
        return not any(keyword in msg for keyword in suppress_keywords)


def _setup_websockets_logger():
    """配置 websockets 相关的所有 logger，过滤无效握手错误"""
    filter_instance = SuppressInvalidHandshakeFilter()
    for logger_name in ["websockets", "websockets.server", "websockets.client"]:
        logger = logging.getLogger(logger_name)
        logger.addFilter(filter_instance)


_setup_websockets_logger()


from core.connection import ConnectionHandler
from config.config_loader import get_config_from_api_async
from core.auth import AuthManager, AuthenticationError
from core.utils.modules_initialize import initialize_modules
from core.utils.util import check_vad_update, check_asr_update
from core.utils import api_providers

TAG = __name__

# 商用 API 档案文件轮询间隔（秒）
PROVIDERS_POLL_INTERVAL = 3.0


class WebSocketServer:
    def __init__(self, config: dict):
        self.config = config
        self.logger = setup_logging(config)
        self.config_lock = asyncio.Lock()

        # 启动前先把 data/api_providers.yaml 的 active 档案合并进 config，
        # 使首次 initialize_modules 就使用网页选定的商用 API 档案
        self._active_profiles = {}
        _doc = api_providers.load_doc()
        if _doc:
            _r = api_providers.patch_config(self.config, _doc)
            self._active_profiles = dict(_doc.get("active") or {})
            self.logger.bind(tag=TAG).info(
                f"已应用商用API档案: {_r['applied']} (skipped={_r['skipped']})"
            )

        modules = initialize_modules(
            self.logger,
            self.config,
            "VAD" in self.config["selected_module"],
            "ASR" in self.config["selected_module"],
            "LLM" in self.config["selected_module"],
            False,
            "Memory" in self.config["selected_module"],
            "Intent" in self.config["selected_module"],
        )
        self._vad = modules["vad"] if "vad" in modules else None
        self._asr = modules["asr"] if "asr" in modules else None
        self._llm = modules["llm"] if "llm" in modules else None
        self._intent = modules["intent"] if "intent" in modules else None
        self._memory = modules["memory"] if "memory" in modules else None

        auth_config = self.config["server"].get("auth", {})
        self.auth_enable = auth_config.get("enabled", False)
        # 设备白名单
        self.allowed_devices = set(auth_config.get("allowed_devices", []))
        secret_key = self.config["server"]["auth_key"]
        expire_seconds = auth_config.get("expire_seconds", None)
        self.auth = AuthManager(secret_key=secret_key, expire_seconds=expire_seconds)

    async def start(self):
        server_config = self.config["server"]
        host = server_config.get("ip", "0.0.0.0")
        port = int(server_config.get("port", 8000))

        # 关键：显式设置 WebSocket ping 心跳参数，避免库默认 20s 误杀长连接。
        # websockets 库默认 ping_interval=20s / ping_timeout=20s：服务器每 20s 向设备发
        # ping，若设备经花生壳/内网穿透隧道后 pong 响应延迟或丢失，服务器 20s 后即主动断开
        # （表现为"客户端断开连接(异常): 无close帧"，且所有连接恰好 ~20s 断开）。
        # 这里调大到 300s，并放宽超时，让隧道延迟不影响连接；同时保留心跳保活能力。
        ping_interval = float(
            server_config.get("ping_interval", 300)
        )  # 心跳间隔（秒），0/None 可禁用
        ping_timeout = float(server_config.get("ping_timeout", 60))
        close_timeout = float(server_config.get("close_timeout", 10))

        # 商用 API 档案热切换 watcher：后台每 3s 检测 api_providers.yaml 变更
        self._providers_task = asyncio.create_task(self._watch_providers())

        async with websockets.serve(
            self._handle_connection,
            host,
            port,
            process_request=self._http_response,
            ping_interval=ping_interval,
            ping_timeout=ping_timeout,
            close_timeout=close_timeout,
        ):
            await asyncio.Future()

    async def _handle_connection(self, websocket: websockets.ServerConnection):
        headers = dict(websocket.request.headers)
        if headers.get("device-id", None) is None:
            # 尝试从 URL 的查询参数中获取 device-id
            from urllib.parse import parse_qs, urlparse

            # 从 WebSocket 请求中获取路径
            request_path = websocket.request.path
            if not request_path:
                self.logger.bind(tag=TAG).error("无法获取请求路径")
                await websocket.close()
                return
            parsed_url = urlparse(request_path)
            query_params = parse_qs(parsed_url.query)
            if "device-id" not in query_params:
                await websocket.send("端口正常，如需测试连接，请启动digital-human测试")
                await websocket.close()
                return
            else:
                websocket.request.headers["device-id"] = query_params["device-id"][0]
            if "client-id" in query_params:
                websocket.request.headers["client-id"] = query_params["client-id"][0]
            if "authorization" in query_params:
                websocket.request.headers["authorization"] = query_params[
                    "authorization"
                ][0]

        """处理新连接，每次创建独立的ConnectionHandler"""
        # 先认证，后建立连接
        try:
            await self._handle_auth(websocket)
        except AuthenticationError:
            await websocket.send("认证失败")
            await websocket.close()
            return
        # 创建ConnectionHandler时传入当前server实例
        handler = ConnectionHandler(
            self.config,
            self._vad,
            self._asr,
            self._llm,
            self._memory,
            self._intent,
            self,  # 传入server实例
        )
        try:
            await handler.handle_connection(websocket)
        except Exception as e:
            self.logger.bind(tag=TAG).error(f"处理连接时出错: {e}")
        finally:
            # 强制关闭连接（如果还没有关闭的话）
            try:
                # 安全地检查WebSocket状态并关闭
                if hasattr(websocket, "closed") and not websocket.closed:
                    await websocket.close()
                elif hasattr(websocket, "state") and websocket.state.name != "CLOSED":
                    await websocket.close()
                else:
                    # 如果没有closed属性，直接尝试关闭
                    await websocket.close()
            except Exception as close_error:
                self.logger.bind(tag=TAG).error(
                    f"服务器端强制关闭连接时出错: {close_error}"
                )

    async def _http_response(self, websocket, request_headers):
        # 检查是否为 WebSocket 升级请求
        if request_headers.headers.get("connection", "").lower() == "upgrade":
            # 如果是 WebSocket 请求，返回 None 允许握手继续
            return None
        else:
            # 如果是普通 HTTP 请求，返回 "server is running"
            return websocket.respond(200, "Server is running\n")

    async def _watch_providers(self):
        """轮询 data/api_providers.yaml，active 指针变化时热切换商用 API。

        语义：只重建全局共享模块（LLM/Memory/Intent/ASR/VAD），已在线连接
        保持旧实例直到自然断开；TTS 为连接级组件，新连接自动用新档案。
        """
        try:
            while True:
                await asyncio.sleep(PROVIDERS_POLL_INTERVAL)
                doc = api_providers.load_doc()
                if not doc:
                    continue
                new_active = doc.get("active") or {}
                if new_active == self._active_profiles:
                    continue
                try:
                    await self._switch_providers(doc, new_active)
                except Exception as e:
                    self.logger.bind(tag=TAG).error(f"商用API档案热切换失败(保持现状): {e}")
        except asyncio.CancelledError:
            pass
        except Exception as e:
            self.logger.bind(tag=TAG).error(f"商用API档案watcher异常退出: {e}")

    async def _switch_providers(self, doc: dict, new_active: dict):
        async with self.config_lock:
            changed = api_providers.diff_kinds(self._active_profiles, new_active)
            if not changed:
                self._active_profiles = dict(new_active)
                return
            _r = api_providers.patch_config(self.config, doc)
            self.logger.bind(tag=TAG).info(
                f"检测到商用API档案切换 {sorted(changed)}，applied={_r['applied']} "
                f"skipped={_r['skipped']}，开始重建对应模块"
            )

            def _need(kind: str) -> bool:
                return kind in changed and kind in self.config.get("selected_module", {})

            modules = initialize_modules(
                self.logger,
                self.config,
                _need("VAD"),
                _need("ASR"),
                _need("LLM"),
                False,
                _need("Memory"),
                _need("Intent"),
            )
            mapping = {
                "vad": "_vad", "asr": "_asr", "llm": "_llm",
                "intent": "_intent", "memory": "_memory",
            }
            for key, attr in mapping.items():
                if key in modules:
                    setattr(self, attr, modules[key])
                    # Memory 含持久化状态，仅在新连接取用时替换引用；此处直接换
            if "LLM" in changed:
                self.logger.bind(tag=TAG).info(
                    f"LLM 已切换为 {new_active.get('LLM')} (prompt_cache="
                    f"{(self.config.get('LLM', {}).get(new_active.get('LLM'), {}) or {}).get('prompt_cache', False)})"
                )
            if "TTS" in changed:
                self.logger.bind(tag=TAG).info(
                    f"TTS 已切换为 {new_active.get('TTS')} (对新建连接生效)"
                )
            self._active_profiles = dict(new_active)

    async def update_config(self) -> bool:
        """更新服务器配置并重新初始化组件

        Returns:
            bool: 更新是否成功
        """
        try:
            async with self.config_lock:
                # 重新获取配置（使用异步版本）
                new_config = await get_config_from_api_async(self.config)
                if new_config is None:
                    self.logger.bind(tag=TAG).error("获取新配置失败")
                    return False
                self.logger.bind(tag=TAG).info(f"获取新配置成功")
                # 检查 VAD 和 ASR 类型是否需要更新
                update_vad = check_vad_update(self.config, new_config)
                update_asr = check_asr_update(self.config, new_config)
                self.logger.bind(tag=TAG).info(
                    f"检查VAD和ASR类型是否需要更新: {update_vad} {update_asr}"
                )
                # 更新配置
                self.config = new_config
                # 重新初始化组件
                modules = initialize_modules(
                    self.logger,
                    new_config,
                    update_vad,
                    update_asr,
                    "LLM" in new_config["selected_module"],
                    False,
                    "Memory" in new_config["selected_module"],
                    "Intent" in new_config["selected_module"],
                )

                # 更新组件实例
                if "vad" in modules:
                    self._vad = modules["vad"]
                if "asr" in modules:
                    self._asr = modules["asr"]
                if "llm" in modules:
                    self._llm = modules["llm"]
                if "intent" in modules:
                    self._intent = modules["intent"]
                if "memory" in modules:
                    self._memory = modules["memory"]
                self.logger.bind(tag=TAG).info(f"更新配置任务执行完毕")
                return True
        except Exception as e:
            self.logger.bind(tag=TAG).error(f"更新服务器配置失败: {str(e)}")
            return False

    async def _handle_auth(self, websocket: websockets.ServerConnection):
        # 先认证，后建立连接
        if self.auth_enable:
            headers = dict(websocket.request.headers)
            device_id = headers.get("device-id", None)
            client_id = headers.get("client-id", None)
            if self.allowed_devices and device_id in self.allowed_devices:
                # 如果属于白名单内的设备，不校验token，直接放行
                return
            else:
                # 否则校验token
                token = headers.get("authorization", "")
                if token.startswith("Bearer "):
                    token = token[7:]  # 移除'Bearer '前缀
                else:
                    raise AuthenticationError("Missing or invalid Authorization header")
                # 进行认证
                auth_success = self.auth.verify_token(
                    token, client_id=client_id, username=device_id
                )
                if not auth_success:
                    raise AuthenticationError("Invalid token")
