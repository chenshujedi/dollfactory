# 架构设计 · 小洛克精灵本地 RAG 模块

> 生成日期：2026-08-22
> 基于：xiaozhi-esp32-server 现有角色路由架构（doll_role_resolver + connection.py 注入钩子）
> 状态：待用户确认

---

## 1. 设计目标

为现有"小智"后端新增一个**带本地 RAG 知识库**的明星玩偶角色「小洛克精灵」：
- 每次回答都能利用本地知识库组织内容（不编造、可溯源）
- 知识库跑在当前 Mac 服务器，零外部向量服务依赖
- 复用既有角色路由通道，对现有代码最小侵入

## 2. 关键决策（ADR）

| ADR | 决策 | 理由 |
|-----|------|------|
| 001 | 向量库 **ChromaDB** 本地持久化 | 零外部向量服务，每角色一 collection `role_<name>` |
| 002 | Embedding **火山方舟 `doubao-embedding-text-240515`** | `POST /api/v3/embeddings`，与 LLM 共用 `ARK_API_KEY` |
| 003 | 注入策略 = 连接初始化 persona 注入（主） | 严格复用既有钩子，最小侵入，首问即带知识 |
| 004 | 分块 = Markdown 标题感知 + 中文标点递归 | 块 ~500 字、overlap ~80 字，零额外依赖 |
| 005 | 图标库锁定 **Lucide**（P0 合规） | 前端用 `lucide`，禁止 emoji 图标 |

## 3. 模块划分（新增文件）

```
core/rag/
  __init__.py
  volc_embedding.py    # 方舟 embedding → Chroma EmbeddingFunction 适配
  local_rag.py         # LocalRAG：集合初始化 / 检索 / persona_prime()
  chunker.py           # Markdown 分块（零依赖）
scripts/build_knowledge_base.py     # 离线 ingestion CLI
data/knowledge/小洛克精灵/*.md       # 知识源（来自 PM 种子知识库）
data/rag_index/                        # Chroma 持久化（加入 .gitignore）
```

## 4. 精确改动点（最小侵入，已核对行号）

**`core/connection.py`**（`_init_prompt_enhancement`，实测行号）：
1. 行 666 `def _init_prompt_enhancement(self):` 开头加 `self._doll_role = None`
2. 行 677 `_role = doll_resolve(self.device_id)` 之后加 `self._doll_role = _role`
3. **行 700 与 702 之间**插入注入块（best-effort，失败不影响主流程）：
```python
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
> 不改动 `change_system_prompt` / `build_enhanced_prompt`：知识块已并入 `self.config["prompt"]`，经既有渲染下发。

**`config.yaml`**：顶层新增 `RAG:` 段（见下）。

**`doll-admin`**：数据层已就绪（`rag_enabled` 已落库、`_rg_payload` 已回传），无需改代码；上线时把「小洛克精灵」角色 `rag_enabled=1` 并放知识源。

## 5. config.yaml 新增 `RAG:` 段

```yaml
RAG:
  enabled: true
  embedding:
    provider: volc
    model: doubao-embedding-text-240515
    api_key: ${ARK_API_KEY}
    base_url: https://ark.cn-beijing.volces.com/api/v3/embeddings
    batch_size: 4
    timeout: 30
  vector_store:
    type: chroma
    persist_dir: data/rag_index
  retrieval:
    top_k: 5
    init_top_k: 3
    score_threshold: 0.0
  knowledge_dir: data/knowledge
```
联动：`RAG.enabled`（全局）与 `role_group.rag_enabled`（角色）同时为 true 才注入。

## 6. 火山方舟 embedding 调用要点

`POST https://ark.cn-beijing.volces.com/api/v3/embeddings`，
`json={model, input:[...], encoding_format:"float"}`，
`Authorization: Bearer <ARK_API_KEY>`，返回 `data[].embedding`（顺序与输入一致）。
运行时单条、ingestion 按 `batch_size=4` 串行（方舟限流）。Chroma 首写自动推断维度（该模型实测 2560，无需硬编码）。

## 7. 数据流

```
连入 → resolve 取 role(rag_enabled) → 覆写 prompt/voice(既有)
     → [新增] rag_enabled 时 embed(greeting) → chroma.query(init_top_k=3)
     → 拼 [角色知识库] 块进 prompt → change_system_prompt 下发
```

注入模板（追加到 system_prompt 末尾）：
```
[角色知识库]
你是「{display_name}」，以下是关于你的设定与资料（来自本地知识库，请用你的口吻自然融入回答，不要逐字照抄）：
- {chunk_1}
- {chunk_2}
- {chunk_3}
```

## 8. 实施步骤（落地顺序）

1. 写 `core/rag/{__init__,volc_embedding,local_rag,chunker}.py`
2. 写 `scripts/build_knowledge_base.py`
3. `config.yaml` 加 `RAG` 段；`data/.config.yaml`（或环境变量）放 `ARK_API_KEY`
4. 放 `data/knowledge/小洛克精灵/*.md`（来自 PM 种子知识库）
5. `connection.py` 三处改动
6. 跑构建脚本生成 `data/rag_index/`
7. doll-admin 建「小洛克精灵」角色组（`system_prompt`/`tts_voice=ICL_uranus_zh_male_yuanqishaonian_tob`/`rag_enabled=1`），绑设备 MAC
8. 联调：连入设备 → 日志应出现「本地RAG知识块已注入系统提示词」

## 9. 风险与边界

- 首次上线必须先跑 `build_knowledge_base.py`，否则 `persona_prime` 拿不到集合自动跳过（角色照常工作，但无知识库）
- `ARK_API_KEY` 勿写明文进 `config.yaml`，走环境变量或 `data/.config.yaml`
- 二期可补每问 function-call 检索（`plugins_func/functions/search_local_rag.py`）增强长对话；一期用连接初始化注入即可上线
- 版权边界：科普可用官方设定；商业场景角色扮演播报建议法务确认与《洛克王国》官方设定的使用边界
