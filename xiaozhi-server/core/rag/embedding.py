"""Embedding 抽象与多后端工厂。

后端（config.RAG.embedding.provider 切换）：
  - "volc"  : 火山方舟 doubao-embedding（需 ark key 具备 embedding 权限）。
  - "local" : 零依赖中文向量化（字 uni-gram + 相邻 bi-gram 的 TF-IDF，L2 归一化）。
              适合中小规模（数百段以内）知识库原型，不依赖任何外部服务/密钥。

api_key 解析优先级（仅 volc 用得到）：
  1. RAG.embedding.api_key（非空且非 ${ENV} 占位）
  2. 环境变量 ARK_API_KEY
  3. 全局 LLM 配置里方舟 provider 的 api_key（与 LLM 共用一把 ark key）
"""
import os
import json
import math
import re
import time

import numpy as np
import requests

DEFAULT_MODEL = "doubao-embedding-text-240515"
DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3/embeddings"
DEFAULT_BATCH = 4
DEFAULT_TIMEOUT = 30


# --------------------------------------------------------------------------- #
# 通用工具
# --------------------------------------------------------------------------- #
def _resolve_api_key(emb_cfg: dict, global_cfg: dict):
    emb_cfg = emb_cfg or {}
    ak = emb_cfg.get("api_key") or ""
    if ak and not ak.startswith("${"):
        return ak
    env = os.environ.get("ARK_API_KEY")
    if env:
        return env
    llm = (global_cfg or {}).get("LLM", {})
    sel = (global_cfg or {}).get("selected_module", {}).get("LLM")
    if sel and sel in llm and llm[sel].get("api_key"):
        return llm[sel]["api_key"]
    return ""


# --------------------------------------------------------------------------- #
# 火山方舟 embedding
# --------------------------------------------------------------------------- #
class VolcEmbedding:
    def __init__(self, model=DEFAULT_MODEL, base_url=DEFAULT_BASE_URL,
                 api_key="", batch_size=DEFAULT_BATCH, timeout=DEFAULT_TIMEOUT):
        self.model = model
        self.base_url = base_url
        self.api_key = api_key
        self.batch_size = batch_size
        self.timeout = timeout

    def fit(self, texts):
        # 远端模型无需本地拟合，提供无操作方法以兼容统一接口
        return self

    def embed(self, texts):
        if not texts:
            return []
        out = []
        for i in range(0, len(texts), self.batch_size):
            batch = texts[i:i + self.batch_size]
            out.extend(self._embed_batch(batch))
            time.sleep(0.2)  # 避免方舟限流
        return out

    def _embed_batch(self, batch):
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        body = {"model": self.model, "input": batch, "encoding_format": "float"}
        resp = requests.post(self.base_url, headers=headers, json=body, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json().get("data", [])
        data.sort(key=lambda x: x.get("index", 0))
        return [d["embedding"] for d in data]


# --------------------------------------------------------------------------- #
# 本地零依赖 embedding（中文 TF-IDF）
# --------------------------------------------------------------------------- #
class LocalEmbedding:
    """零依赖中文向量化：字 uni-gram + 相邻 bi-gram 的 TF-IDF（L2 归一化）。

    构建时在本机语料上 fit（计算 IDF 与词表），查询时复用同一词表/IDF。
    状态可持久化（state/restore），因此离线构建一次即可长期查询。
    """

    def __init__(self):
        self.vocab = {}          # token -> idx
        self.idf = None          # np.ndarray, shape=(len(vocab),)
        self._fitted = False

    @staticmethod
    def _tokens(text):
        text = re.sub(r"\s+", "", str(text or ""))
        toks = list(text)
        for i in range(len(text) - 1):
            toks.append(text[i:i + 2])
        return toks

    def fit(self, corpus):
        df = {}
        n = max(len(corpus), 1)
        for doc in corpus:
            for t in set(self._tokens(doc)):
                df[t] = df.get(t, 0) + 1
        self.vocab = {t: i for i, t in enumerate(sorted(df.keys()))}
        self.idf = np.array(
            [math.log((n + 1.0) / (df[t] + 1.0)) + 1.0 for t in self.vocab],
            dtype=np.float32,
        )
        self._fitted = True
        return self

    def _vectorize(self, text):
        v = np.zeros(len(self.vocab), dtype=np.float32)
        for t in self._tokens(text):
            idx = self.vocab.get(t)
            if idx is not None:
                v[idx] += 1.0
        if self.idf is not None:
            v = v * self.idf
        norm = np.linalg.norm(v)
        if norm > 0:
            v = v / norm
        return v

    def embed(self, texts):
        if not self._fitted:
            self.fit(texts)
        return [self._vectorize(t) for t in texts]

    # --- 持久化 ---
    def state(self):
        return {
            "vocab": list(self.vocab.keys()),
            "idf": self.idf.tolist() if self.idf is not None else [],
        }

    def restore(self, state):
        vocab = (state or {}).get("vocab", [])
        self.vocab = {t: i for i, t in enumerate(vocab)}
        idf = (state or {}).get("idf", [])
        self.idf = np.asarray(idf, dtype=np.float32) if idf else None
        self._fitted = bool(self.vocab)
        return self


# --------------------------------------------------------------------------- #
# 工厂
# --------------------------------------------------------------------------- #
def get_embedder(rag_cfg: dict, global_cfg: dict):
    """按 provider 返回对应 embedder（用于离线构建）。"""
    emb_cfg = (rag_cfg or {}).get("embedding", {}) or {}
    provider = (emb_cfg.get("provider") or "volc").lower()
    if provider == "local":
        return LocalEmbedding()
    return VolcEmbedding(
        model=emb_cfg.get("model", DEFAULT_MODEL),
        base_url=emb_cfg.get("base_url", DEFAULT_BASE_URL),
        api_key=_resolve_api_key(emb_cfg, global_cfg),
        batch_size=emb_cfg.get("batch_size", DEFAULT_BATCH),
        timeout=emb_cfg.get("timeout", DEFAULT_TIMEOUT),
    )


def get_provider(rag_cfg: dict) -> str:
    emb_cfg = (rag_cfg or {}).get("embedding", {}) or {}
    return (emb_cfg.get("provider") or "volc").lower()


def restore_query_embedder(provider: str, collection_dir: str, rag_cfg: dict, global_cfg: dict):
    """按已持久化集合恢复 embedder（用于在线查询）。"""
    provider = (provider or "volc").lower()
    if provider == "local":
        e = LocalEmbedding()
        sp = os.path.join(collection_dir, "embedding_state.json")
        if os.path.exists(sp):
            try:
                with open(sp, encoding="utf-8") as f:
                    e.restore(json.load(f))
            except Exception:
                pass
        if not e.vocab:
            return None
        return e
    return get_embedder(rag_cfg, global_cfg)
