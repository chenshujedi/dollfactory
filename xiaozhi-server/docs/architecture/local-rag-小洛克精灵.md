# 本地自建 RAG 知识库 · 「小洛克精灵」角色 — 架构设计

> 作者：高见远（首席架构师）
> 日期：2026-08-22
> 范围：xiaozhi-esp32-server 新增本地自建 RAG 模块（最小侵入）
> 状态：设计定稿，待开发落地

## 0. 背景与约束

- 目标：在现有本地「小智」后端上，给明星玩偶角色「小洛克精灵」挂载本地自建 RAG 知识库。
- 已确认方案：本地向量库跑在当前 Mac 服务器（磁盘持久化，零外部向量服务）+ 火山方舟 embedding API 做向量化。
- 复用既有能力（已现场核实）：
  - 角色人设两层叠加：`config.yaml` 顶层 `prompt` + 按设备 MAC 的 `role_group`。
  - `core/utils/doll_role_resolver.py::resolve(device_id)` → doll-admin `GET /api/resolve` → 返回 `role_group` dict，含 `system_prompt / tts_voice / llm_model / rag_enabled`。
  - 注入点：`core/connection.py::_init_prompt_enhancement()`（行 666–710）已做 `self.config["prompt"] = _role["system_prompt"]` 与 `self.tts.voice = _voice`。
  - LLM 为火山方舟 Doubao（openai 协议，`base_url: https://ark.cn-beijing.volces.com/api/v3`）。
- 现状缺口：`rag_enabled` 字段已落库、已回传，但未被消费；现有 RAG 仅外部 RAGFlow 工具 `plugins_func/functions/search_from_ragflow.py`（当前未加载）。

## 1. 设计目标（最小侵入）

- 不改动 LLM / TTS / 对话主链路；只在「角色路由」钩子内追加 RAG 注入。
- RAG 为 best-effort：知识库未构建 / embedding 失败 / 向量库缺失 → 自动跳过，角色回退到纯 `system_prompt`，零崩溃风险。
- 单角色单知识库，按 `role_group.name` 隔离集合（collection 名 `role_<name>`）。
- 向量检索零外部依赖（本地 Chroma）；向量化复用已接入的方舟 embedding（与 LLM 同账号、同网络安全域）。

## 2. 模块划分

```
core/rag/
  __init__.py
  volc_embedding.py        # 火山方舟 embedding 封装（Chroma EmbeddingFunction）
  local_rag.py             # LocalRAG：集合初始化 / 单问检索 / 连接级 persona 注入
  chunker.py               # Markdown 标题感知分块（零额外依赖）
scripts/
  build_knowledge_base.py  # 离线 ingestion CLI
plugins_func/functions/
  search_local_rag.py      # (可选 Phase-2) 每问检索 function-call 工具，镜像 search_from_ragflow
data/
  knowledge/小洛克精灵/*.md   # 知识库源
  rag_index/                  # Chroma 持久化目录（加入 .gitignore）
```

## 3. 选型与 ADR（详见 docs/decisions/ADR-00x）

- ADR-001 向量库：ChromaDB（本地持久化，磁盘）
- ADR-002 Embedding：火山方舟 `doubao-embedding-text-240515`
- ADR-003 注入策略：连接初始化 persona 注入（主） + 每问 function-call 检索（增强）
- ADR-004 分块策略：Markdown 标题感知 + 段落递归
- ADR-005 视觉资产：图标库锁定 Lucide（P0 合规；本模块无前端）

## 4. 数据流

```
设备连入 (MAC)
  -> connection._init_prompt_enhancement()
     -> doll_role_resolver.resolve() 取得 role_group{..., rag_enabled}
     -> 覆写 self.config["prompt"] = role.system_prompt          (既有)
     -> 覆写 self.tts.voice = role.tts_voice                     (既有)
     -> [新增] if RAG.enabled and role.rag_enabled:
            persona_prime(role.name, role.greeting, config)
              -> 火山方舟 embedding(role 暖身 query)              # 单条
              -> chroma collection("role_<name>").query(top_k<=init_top_k)
              -> 拼装 [角色知识库] 块
            self.config["prompt"] += 知识块
     -> build_enhanced_prompt() -> change_system_prompt()        # 知识随系统提示词下发
用户提问
  -> (Phase-2 可选) LLM 调 search_local_rag(question)
       -> embedding(question) -> chroma.query(top_k=5) -> REQLLM 上下文
```

## 5. 配置段设计（config.yaml 新增 `RAG`）

```yaml
RAG:
  enabled: true                      # 全局总开关；具体角色还需 role_group.rag_enabled 同时为真
  embedding:
    provider: volc                   # 火山方舟
    model: doubao-embedding-text-240515
    api_key: ${ARK_API_KEY}          # 与 LLM 同方舟 key；密钥放 data/.config.yaml 或环境变量，不落明文
    base_url: https://ark.cn-beijing.volces.com/api/v3/embeddings
    batch_size: 4                    # 方舟 embedding 限流，单次建议 <=4 条
    timeout: 30
  vector_store:
    type: chroma
    persist_dir: data/rag_index
  retrieval:
    top_k: 5                         # 每问检索条数（Phase-2）
    init_top_k: 3                    # 连接初始化注入条数（控制提示词体积）
    score_threshold: 0.0             # 余弦距离阈值，0 = 不裁剪
  knowledge_dir: data/knowledge      # 知识库源 markdown 目录
```

联动规则：`RAG.enabled`（全局）与 `role_group.rag_enabled`（角色）必须同时为 true 才注入。
仅开全局不开放到角色 = 不注入；角色开但全局关 = 不注入。

## 6. 火山方舟 embedding 调用（真实片段，位置 core/rag/volc_embedding.py）

```python
import os
import httpx
from chromadb.utils import embedding_functions

ARK_EMBED_URL = "https://ark.cn-beijing.volces.com/api/v3/embeddings"


class VolcEmbeddingFunction(embedding_functions.EmbeddingFunction):
    def __init__(self, api_key: str, model: str = "doubao-embedding-text-240515",
                 batch_size: int = 4, timeout: int = 30):
        self.api_key, self.model = api_key, model
        self.batch_size, self.timeout = batch_size, timeout

    def _embed(self, texts):
        out = []
        for i in range(0, len(texts), self.batch_size):
            batch = texts[i:i + self.batch_size]
            resp = httpx.post(
                ARK_EMBED_URL,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                json={"model": self.model, "input": batch, "encoding_format": "float"},
                timeout=self.timeout,
            )
            resp.raise_for_status()
            # 返回顺序与输入顺序一致
            out.extend(d["embedding"] for d in resp.json()["data"])
        return out

    def embed_documents(self, texts):
        return self._embed(list(texts))

    def embed_query(self, text):
        return self._embed([text])[0]
```

维度说明：Chroma 在首次写入时按实际向量自动推断维度，无需硬编码。
`doubao-embedding-text-240515` 实测维度 2560；若选用 `doubao-embedding`（v2，默认 2048，可经 `dim` 降维）以接入点为准。
构建后可用 `len(collection.get(limit=1)["embeddings"][0])` 校验维度。

## 7. 检索与注入拼装模板

连接初始化 persona 注入块（追加到 `role.system_prompt` 末尾）：

```
[角色知识库]
你是「{display_name}」，以下是关于你的设定与资料（来自本地知识库，请用你的口吻自然融入回答，不要逐字照抄）：
- {chunk_1}
- {chunk_2}
- {chunk_3}
```

每问检索返回（Phase-2，REQLLM 上下文）：

```
# 关于问题「{question}」的本地知识库检索结果
{chunk_1}
---
{chunk_2}
```

## 8. 精确改动点（最小侵入）

文件：`core/connection.py`

- 行 666 `def _init_prompt_enhancement(self):` 方法开头新增：
  `self._doll_role = None  # 供 RAG 注入 / 工具读取`

- 行 677 `_role = doll_resolve(self.device_id)` 之后（仍在 `if self.device_id:` 内）新增：
  `self._doll_role = _role`

- 行 700（角色路由 `except` 结束）与 行 702（`enhanced_prompt = ...`）之间插入：

```python
# === 玩偶AI 本地 RAG 知识库注入（最小侵入，best-effort）===
try:
    from core.rag.local_rag import persona_prime
    _rg = getattr(self, "_doll_role", None)
    if _rg and _rg.get("rag_enabled"):
        _kb = persona_prime(_rg.get("name"), _rg.get("greeting", ""), self.config)
        if _kb:
            self.config["prompt"] = f"{self.config.get('prompt', '')}\n\n{_kb}"
            self.logger.bind(tag=TAG).info("本地RAG知识块已注入系统提示词")
except Exception as _re:
    self.logger.bind(tag=TAG).warning(f"本地RAG注入失败，跳过: {_re}")
```

- 无需改动 `change_system_prompt` / `build_enhanced_prompt`：知识块已并入 `self.config["prompt"]`，经既有 `base_prompt` 渲染下发。

文件：`config.yaml`

- 顶层新增 `RAG:` 段（见第 5 节）。密钥放 `data/.config.yaml` 覆盖或环境变量 `ARK_API_KEY`，不写明文。

文件：`doll-admin`（数据层已就绪，无需改代码）

- `db.py` 的 `role_groups` 表已含 `rag_enabled`；`_rg_payload()` 已回传。无需改。
- 上线动作：在后台把「小洛克精灵」角色组 `rag_enabled` 置 1，并把知识源放到 `data/knowledge/小洛克精灵/` 后跑构建脚本。

## 9. ingestion 脚本（scripts/build_knowledge_base.py）要点

- 用法：`python scripts/build_knowledge_base.py --role 小洛克精灵`（或 `--all`）。
- 流程：遍历 `data/knowledge/<role>/*.md` → `chunker.chunk_md()` → 分批 `VolcEmbeddingFunction.embed_documents` →
  `collection.upsert(ids, documents, embeddings, metadatas={"role": name, "source": file, "chunk_idx": idx})`。
- ID 用确定性 hash（`f"{role}:{file}:{idx}"`），重跑幂等覆盖。
- 构建后打印 chunk 数、向量维度、集合名。
- 首次上线必须先跑一次，否则 `persona_prime` 拿不到集合，自动跳过（角色照常工作，无知识库）。

## 10. 依赖与运维

- 新增依赖：`chromadb`（本地向量库；Mac 服务器 `pip install chromadb`）。分块零额外依赖（内置 `chunker.py`）。
- `.gitignore`：追加 `data/rag_index/`。
- 限流：方舟 embedding 不支持高并发，ingestion 已按 `batch_size=4` 串行；运行时单条 embedding 不受影响。
- 降级矩阵：

| 情形 | 行为 |
|------|------|
| `RAG.enabled=false` 或 `role.rag_enabled=false` | 不注入，纯 system_prompt |
| 角色集合未构建（rag_index 无该 collection） | 跳过注入，记 warning |
| embedding 调用异常 / 超时 | 捕获异常，跳过注入，角色照常工作 |
| 检索结果为空 | 不拼块，不下发 |

## 11. P0 合规声明

- 本模块为后端，无 UI；若后续为知识库管理新增后台页面（doll-admin 前端），图标库锁定 Lucide
  （React: `lucide-react` / 原生: `lucide`，MIT 协议），禁止 emoji 图标方案；前端依赖须含对应包。
- 本架构文档与 API 文档不含 emoji。
- 文档不硬编码颜色（唯一例外 #fff/#000，本模块未使用）。
