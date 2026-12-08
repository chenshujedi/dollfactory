"""云端 RAG 知识库 Provider（OpenViking Context · Resource）。

设计：混合后端，本地优先、云端增强。
- 默认 / 未配置云端：完全委托 local_rag.persona_prime（行为与原 MVP 一致）。
- 云端 enabled 且具备 api_key：尝试用 OpenViking Resource 做语义检索返回
  top-k 片段；任何异常（SDK 未装 / 网络 / 鉴权）一律回退本地，绝不破坏链路。

知识库"上云"由 sync_knowledge_base() 完成（把角色知识目录导入 Resource），
可由运维/启动脚本触发一次；per-turn 只做轻量检索。
"""
from config.logger import setup_logging

logger = setup_logging()

# 本地回退引擎（与 MVP 完全一致）
from core.rag.local_rag import persona_prime as _local_persona_prime  # noqa: E402
from core.utils.openviking_config import (  # noqa: E402
    get_openviking_config,
    is_cloud_enabled,
)
# 统一封装 SDK 事件循环怪癖与返回结构差异（见 openviking_client.py docstring）
from core.utils.openviking_client import (  # noqa: E402
    acquire_async_client,
    extract_search_texts,
    release_client,
    run_cloud_sync,
)


async def _cloud_persona_prime(role_name, greeting, cfg):
    """云端检索路径（异步）；返回 [角色知识库] 字符串或 None（无结果/异常）。

    通过 run_cloud_sync 在独立线程 loop 调用，故用 ephemeral=True 新建客户端。
    """
    client, created = await acquire_async_client(cfg, ephemeral=True)
    try:
        target = cfg.get("knowledge_resource_path", f"viking://resources/{role_name}/kb")
        query = greeting or f"关于{role_name}的基本介绍"
        hits = await client.search(
            query=query, target_uri=target, limit=cfg.get("init_top_k", 3)
        )
    except Exception:
        return None
    finally:
        await release_client(client, created)
    texts = extract_search_texts(hits)
    if not texts:
        return None
    lines = "\n".join(f"- {t}" for t in texts[: cfg.get("init_top_k", 3)])
    return (
        "\n[角色知识库]\n"
        f"你是「{role_name}」，以下是关于你的设定与资料（来自云端知识库，请用你的口吻自然融入回答，不要逐字照抄）：\n"
        f"{lines}\n"
    )


def persona_prime(role_name, greeting, config):
    """接口对齐 local_rag.persona_prime；云端优先、本地回退。

    注意：云配置统一走 get_openviking_config()（合并 config.yaml + data/.config.yaml
    + 环境变量），**不再**直接读 config["OpenVikingContext"] —— 否则环境变量
    OPENVIKING_API_KEY 对 RAG 路径不生效。
    """
    cfg = get_openviking_config()
    if is_cloud_enabled(cfg):
        try:
            kb = run_cloud_sync(lambda: _cloud_persona_prime(role_name, greeting, cfg))
            if kb:
                logger.bind(tag=__name__).info("RAG 知识块来自云端 OpenViking")
                return kb
            logger.bind(tag=__name__).warning("云端 RAG 无结果，回退本地")
        except Exception as e:
            logger.bind(tag=__name__).warning(f"云端 RAG 检索失败，回退本地: {e}")
    return _local_persona_prime(role_name, greeting, config)


async def _cloud_sync_kb(role_name, knowledge_dir, cfg):
    """把角色知识目录分块写入 OpenViking Resource（异步主体）。"""
    client, created = await acquire_async_client(cfg, ephemeral=True)
    try:
        from core.rag.chunker import chunk_knowledge_dir

        items = chunk_knowledge_dir(knowledge_dir, chunk_size=500, overlap=80)
        base = cfg.get("knowledge_resource_path", f"viking://resources/{role_name}/kb")
        n = 0
        for src, idx, text in items:
            to = f"{base}/{idx}"
            await client.write(uri=to, content=text, mode="replace")
            n += 1
    finally:
        await release_client(client, created)
    return n, base


def sync_knowledge_base(role_name, knowledge_dir, config, logger_=None):
    """把角色知识目录导入 OpenViking Resource（云端化）。可手动/启动触发一次。

    返回 (导入文件数, 错误信息或 None)。无 key / 未启用时返回 (0, 'disabled')。
    云配置统一走 get_openviking_config()（含环境变量覆盖）。
    """
    cfg = get_openviking_config()
    if not is_cloud_enabled(cfg):
        return (0, "disabled")
    try:
        n, base = run_cloud_sync(lambda: _cloud_sync_kb(role_name, knowledge_dir, cfg))
        if logger_:
            logger_.info(f"知识库上云完成[{role_name}]：{n} 段 → {base}")
        return (n, None)
    except Exception as e:
        if logger_:
            logger_.error(f"知识库上云失败[{role_name}]: {e}")
        return (0, str(e))
