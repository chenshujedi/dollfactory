"""OpenViking 客户端接入层 —— 统一封装 SDK 的事件循环怪癖与返回结构差异。

为什么需要这一层（实测结论，openviking 0.4.16）
--------------------------------------------------
1) **不要用 `ov.SyncHTTPClient`**。它是 `openviking_cli.client._http_compat` 的
   兼容包装类：`__init__` 里除了父类客户端，又额外建了一个 `AsyncHTTPClient`，
   并把 `add_message`/`commit_session`/`update_session_config` 三个方法改成
   `run_async(self._async_client.xxx())`（跑在**共享后台线程 loop**上），
   而 `create_session`/`search`/`health` 仍走父类客户端（**另一个 loop**）。
   同一实例上混用两个 loop，会抛：
       RuntimeError: <asyncio.locks.Event ...> is bound to a different event loop
   实测：`initialize/health/create_session/commit_session` 通过，
        而 `add_message/search` 报上述错误。

2) **改用 `ov.AsyncHTTPClient`，在单一 loop 内 await**，全链路
   `initialize → create_session → add_message → commit_session → search` 5/5 通过。
   服务器本身就是 async，这也是开销最低的姿势。

3) 服务器有三条调用路径，各自 loop 不同，因此客户端必须 **按 loop 管理**：
   - `save_memory`  ：守护线程 + 每次 `new_event_loop()`（临时 loop）→ ephemeral
   - `query_memory` ：`run_coroutine_threadsafe` 投到主 loop（长期）→ 缓存复用
   - `persona_prime`：同步函数 → 用 `run_cloud_sync()` 起独立线程/独立 loop

4) `search` 真实返回结构为
       {"memories": [...], "resources": [...], "skills": [...], "total": N}
   正文在每条的 `abstract` 字段（`overview` 常为 None）。必须**合并**三个容器，
   只取第一个非空容器会漏召回。

本模块不在 import 阶段导入 openviking（惰性），未安装 SDK 时不影响服务启动。
"""

import asyncio
import threading
import weakref

# 按 event loop 缓存客户端：loop 被 GC 时条目自动失效，不会随临时 loop 无限增长。
_CLIENT_CACHE: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()
_CACHE_LOCK = threading.Lock()

DEFAULT_BASE_URL = "https://api.vikingdb.cn-beijing.volces.com/openviking"
DEFAULT_TIMEOUT = 30.0


async def acquire_async_client(cfg, ephemeral: bool = False):
    """取得当前 loop 可用的 AsyncHTTPClient。

    Args:
        cfg: OpenVikingContext 配置字典（须含 api_key）。
        ephemeral: True 表示调用方跑在**用完即弃的临时 loop** 上
            （如 save_memory 的守护线程），不进缓存，调用方负责 close()。

    Returns:
        (client, created_new)。created_new 为 True 时调用方应在 finally 里
        调用 `release_client(client, created_new)`。
    """
    loop = asyncio.get_running_loop()
    if not ephemeral:
        with _CACHE_LOCK:
            cached = _CLIENT_CACHE.get(loop)
        if cached is not None:
            return cached, False

    import openviking as ov  # 惰性导入：未装 SDK 时由调用方 except 回退本地

    client = ov.AsyncHTTPClient(
        url=cfg.get("base_url") or DEFAULT_BASE_URL,
        api_key=cfg["api_key"],
        agent_id=cfg.get("agent_id_prefix", "xiaoluoke"),
        timeout=float(cfg.get("timeout", DEFAULT_TIMEOUT)),
    )
    await client.initialize()  # 幂等（实测二次调用无异常）
    if not ephemeral:
        with _CACHE_LOCK:
            _CLIENT_CACHE[loop] = client
    return client, True


async def release_client(client, created_new: bool):
    """仅关闭本次新建且未入缓存的客户端；缓存实例交由 loop 生命周期管理。

    AsyncHTTPClient.close() 是协程，必须 await，否则连接不释放（RuntimeWarning）。
    """
    if not created_new or client is None:
        return
    try:
        loop = asyncio.get_running_loop()
        with _CACHE_LOCK:
            if _CLIENT_CACHE.get(loop) is client:
                return  # 已入缓存，交给缓存管理，不能关
    except Exception:
        pass
    try:
        await client.close()
    except Exception:
        pass


def run_cloud_sync(coro_factory, timeout: float = 30.0):
    """在**独立线程 + 独立 event loop** 内执行云端协程，供同步调用点使用。

    这样既不占用（也不依赖）调用方所在的 loop，也彻底避开 SDK
    SyncHTTPClient 的跨 loop Event 冲突。

    Args:
        coro_factory: 无参可调用，返回待执行的协程（必须在目标 loop 内创建，
            所以传工厂而非协程对象）。
        timeout: 线程等待上限（秒），超时抛 TimeoutError。
    """
    box = {}

    def _runner():
        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            box["result"] = loop.run_until_complete(coro_factory())
        except BaseException as e:  # noqa: BLE001 —— 原样回传给调用方决定回退
            box["error"] = e
        finally:
            try:
                loop.close()
            except Exception:
                pass

    t = threading.Thread(target=_runner, daemon=True, name="openviking-sync-bridge")
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise TimeoutError(f"OpenViking 云端调用超时（>{timeout}s）")
    if "error" in box:
        raise box["error"]
    return box.get("result")


# ---------------------------------------------------------------------------
# 返回结构抽取
# ---------------------------------------------------------------------------
# 容器键：真实 search 返回 memories/resources/skills 三类，需全部合并
_CONTAINER_KEYS = (
    "memories", "resources", "skills",
    "texts", "results", "nodes", "messages", "chunks", "hits", "items", "data",
)
# 文本键：abstract 是 OpenViking 记忆/资源的正文（Markdown 摘要），优先级最高
_TEXT_KEYS = (
    "abstract", "overview", "content", "text", "chunk", "snippet",
    "message", "answer", "summary",
)


def extract_search_texts(payload):
    """从 OpenViking search 返回中抽取文本片段列表（对结构变化做容错）。

    真实结构（0.4.16）::

        {"memories": [{"uri": ..., "score": 0.67,
                       "abstract": "# 小洛克精灵\\n一只喜欢去森林探险的精灵...",
                       "overview": null}],
         "resources": [], "skills": [], "total": 3}
    """
    if payload is None:
        return []
    if isinstance(payload, str):
        return [payload] if payload.strip() else []
    if isinstance(payload, list):
        out = []
        for item in payload:
            if isinstance(item, str):
                if item.strip():
                    out.append(item)
            elif isinstance(item, dict):
                for k in _TEXT_KEYS:
                    v = item.get(k)
                    if v:
                        out.append(str(v))
                        break
                else:
                    nested = [
                        t for key in _CONTAINER_KEYS if item.get(key)
                        for t in extract_search_texts(item[key])
                    ]
                    out.extend(nested or [])
            else:
                out.append(str(item))
        return out
    if isinstance(payload, dict):
        merged = []
        for k in _CONTAINER_KEYS:
            v = payload.get(k)
            if v:
                merged.extend(extract_search_texts(v))
        if merged:
            return merged
        for k in _TEXT_KEYS:
            if payload.get(k):
                return [str(payload[k])]
    return []
