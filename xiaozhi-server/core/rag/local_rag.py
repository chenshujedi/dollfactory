"""本地 RAG 检索与提示词注入（numpy 向量库，零依赖）。

- build_collection(role_name, knowledge_dir, config)：离线构建并持久化向量索引。
- query_collection(role_name, text, config, top_k)：返回 top-k 相关块（在线检索）。
- persona_prime(role_name, greeting, config)：连接初始化时调用，
  返回拼入系统提示词的 [角色知识库] 资料块（无知识库时返回空串，角色照常工作）。

embedding 后端由 config.RAG.embedding.provider 决定：
  - "local"（默认）：纯 numpy 中文 TF-IDF，无需任何外部密钥，原型可直接跑通。
  - "volc" ：火山方舟 doubao-embedding，需 ark key 具备 embedding 权限。
"""
import os
import json

import numpy as np

from core.rag.chunker import chunk_knowledge_dir
from core.rag.embedding import (
    get_embedder, get_provider, restore_query_embedder,
)

_CHUNK_SIZE = 500
_CHUNK_OVERLAP = 80
# 知识库总字符数 <= 该阈值时，连接初始化直接全文注入（保证「每问都能用上知识库」）；
# 超过则改为按 greeting 检索 top-k（Phase-2 逐问检索的兜底）。
# 小洛克精灵知识库含主设定 + 扩展问答，约 12.7K 字，仍走全文注入，阈值留扩展余量。
_FULL_INJECT_CHAR_THRESHOLD = 16000


def _rag_cfg(config):
    return (config or {}).get("RAG", {})


def _server_root():
    # core/rag/local_rag.py -> core/rag -> core -> server root
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _collection_dir(config, role_name):
    persist = _rag_cfg(config).get("vector_store", {}).get("persist_dir", "data/rag_index")
    if not os.path.isabs(persist):
        persist = os.path.join(_server_root(), persist)
    return os.path.join(persist, f"role_{role_name}")


def _cosine(a, b):
    a = np.asarray(a, dtype=np.float32)
    b = np.asarray(b, dtype=np.float32)
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    if na == 0 or nb == 0:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def build_collection(role_name, knowledge_dir, config, logger=None):
    """读取 knowledge_dir 下所有 .md -> 分块 -> embedding -> 持久化。返回 (块数, 维度)。"""
    cfg = _rag_cfg(config)
    provider = get_provider(cfg)
    embedder = get_embedder(cfg, config)
    items = chunk_knowledge_dir(knowledge_dir, chunk_size=_CHUNK_SIZE, overlap=_CHUNK_OVERLAP)
    texts = [c for (_, _, c) in items]

    # === Phase D：把对话沉淀的反馈事实纳入索引（逐问检索模式下也能召回）===
    try:
        from core.rag.local_kb_feedback import load_feedback_facts
        fb = load_feedback_facts(role_name)
        for f in fb:
            t = (f.get("text") or "").strip()
            if t:
                items.append(("<feedback>", len(items), t))
                texts.append(t)
    except Exception:
        pass

    if logger:
        logger.info(f"RAG 构建[{role_name}]：provider={provider}，分块 {len(texts)} 段，开始向量化")

    # 本地后端需先在本机语料上拟合（IDF/词表）；远端模型无需拟合。
    if provider == "local" and hasattr(embedder, "fit"):
        embedder.fit(texts)

    vectors = embedder.embed(texts)
    dim = len(vectors[0]) if vectors else 0

    coll_dir = _collection_dir(config, role_name)
    os.makedirs(coll_dir, exist_ok=True)
    meta = [{"source": s, "idx": i, "text": t} for (s, i, t) in items]
    np.save(os.path.join(coll_dir, "embeddings.npy"), np.asarray(vectors, dtype=np.float32))
    with open(os.path.join(coll_dir, "chunks.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    # 本地后端持久化词表/IDF，供在线查询复用
    if provider == "local" and hasattr(embedder, "state"):
        with open(os.path.join(coll_dir, "embedding_state.json"), "w", encoding="utf-8") as f:
            json.dump(embedder.state(), f, ensure_ascii=False)
    with open(os.path.join(coll_dir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump({
            "role": role_name, "provider": provider, "dim": dim,
            "count": len(meta), "model": getattr(embedder, "model", provider),
        }, f, ensure_ascii=False, indent=2)
    if logger:
        logger.info(f"RAG 构建[{role_name}]完成：{len(meta)} 段，维度 {dim}，存于 {coll_dir}")
    return len(meta), dim


def _load_collection(config, role_name):
    coll_dir = _collection_dir(config, role_name)
    emb_path = os.path.join(coll_dir, "embeddings.npy")
    ch_path = os.path.join(coll_dir, "chunks.json")
    if not os.path.exists(emb_path) or not os.path.exists(ch_path):
        return None, None, None
    vectors = np.load(emb_path)
    with open(ch_path, "r", encoding="utf-8") as f:
        meta = json.load(f)
    return vectors, meta, coll_dir


def query_collection(role_name, text, config, top_k=5, threshold=0.0):
    """返回 [{"score", "text"}, ...]，按相似度降序。"""
    vectors, meta, coll_dir = _load_collection(config, role_name)
    if vectors is None or len(meta) == 0:
        return []
    cfg = _rag_cfg(config)
    provider = get_provider(cfg)
    embedder = restore_query_embedder(provider, coll_dir, cfg, config)
    if embedder is None:
        return []
    try:
        q = embedder.embed([text])[0]
    except Exception:
        return []
    sims = np.asarray([_cosine(q, v) for v in vectors], dtype=np.float32)
    idx = np.argsort(-sims)[:top_k]
    out = []
    for i in idx:
        s = float(sims[i])
        if threshold and s < threshold:
            continue
        out.append({"score": round(s, 4), "text": meta[i]["text"]})
    return out


def _load_chunks_texts(config, role_name):
    _, meta, _ = _load_collection(config, role_name)
    if not meta:
        return []
    # 核心设定文件（文件名含"知识库"）优先，保证 kb_inject_budget 截断时保留人设核心，
    # 扩展问答等次要内容在后，超限时被裁掉。
    def _pri(m):
        return 0 if "知识库" in (m.get("source") or "") else 1
    return [m["text"] for m in sorted(meta, key=lambda m: (_pri(m), m.get("source", ""), m.get("idx", 0)))]


def persona_prime(role_name, greeting, config):
    """连接初始化时调用：返回拼入系统提示词的 [角色知识库] 块；未启用/无索引返回空串。"""
    cfg = _rag_cfg(config)
    if not cfg.get("enabled", False):
        return ""
    ret_cfg = cfg.get("retrieval", {})
    init_top_k = ret_cfg.get("init_top_k", 3)
    threshold = ret_cfg.get("score_threshold", 0.0)

    texts = _load_chunks_texts(config, role_name)
    if not texts:
        return ""

    # 小知识库：全文注入，保证模型每问都能用上设定
    total = sum(len(t) for t in texts)
    if total <= _FULL_INJECT_CHAR_THRESHOLD:
        chosen = texts
    else:
        query_text = greeting or f"关于{role_name}的基本介绍"
        try:
            hits = query_collection(role_name, query_text, config, top_k=init_top_k, threshold=threshold)
        except Exception:
            hits = []
        if not hits:
            return ""
        chosen = [h["text"] for h in hits]

    # === 降本 P1：全文注入字符预算上限（默认 6500，可在 config.RAG.kb_inject_budget 调整）===
    # 核心设定已前置（_load_chunks_texts 保证"知识库"文件优先），超限截断时保留人设核心，
    # 扩展问答等次要内容被裁；要恢复全量把阈值调大即可。无检索缓存时这是确定性的输入降本手段。
    kb_budget = int(cfg.get("kb_inject_budget", 6500))
    truncated = False
    if total > kb_budget:
        _kept, _used = [], 0
        for t in chosen:
            _need = len(t) + 4  # "- " + 换行
            if _used + _need > kb_budget:
                break
            _kept.append(t)
            _used += _need
        chosen = _kept
        truncated = True

    lines = "\n".join(f"- {t}" for t in chosen)

    # === Phase D：对话沉淀的本地知识库反馈（随用随厚，独立于云端）===
    # 全文注入模式下直接追加，使新事实立即可用；无需重建向量索引。
    try:
        from core.rag.local_kb_feedback import load_feedback_facts
        fb = load_feedback_facts(role_name)
        if fb:
            fb_lines = "\n".join(f"- {f['text']}" for f in fb if f.get("text"))
            lines += f"\n\n[来自对话积累·本地]\n{fb_lines}"
    except Exception:
        pass

    if truncated:
        lines += "\n\n[注] 知识库较长，已注入核心设定；更详细内容将在对话中按需补充。"

    return (
        "\n[角色知识库]\n"
        f"你是「{role_name}」，以下是关于你的设定与资料（来自本地知识库，请用你的口吻自然融入回答，不要逐字照抄）：\n"
        f"{lines}\n"
    )
