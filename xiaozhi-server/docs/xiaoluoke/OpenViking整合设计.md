# OpenViking Context 整合设计（记忆库 + 知识库）

> 服务：xiaozhi-esp32-server · 角色「小洛克精灵」MVP
> 目标：把本地 RAG 知识库与分层记忆，平滑接入火山方舟 **OpenViking Context**（Agent 记忆 / 上下文数据库），做**混合后端：本地优先、云端增强**。
> 状态：**代码已落地并验证（本地回退路径全通过）**，云端路径待 `pip install openviking` + 填 key 后一键激活。

---

## 0. 为什么能整合（抽象一致性）

OpenViking 把 **Memory（记忆）/ Resource（知识）/ Skill** 统一抽象成"虚拟文件系统 + 分层上下文"，与我们本地已实现的两套东西抽象完全一致：

| 我们的模块 | OpenViking 对应 | 说明 |
|---|---|---|
| 本地 RAG（`local_rag.py`） | **Resource（知识库）** — `add_resource` 导入，服务端语义检索 | 把"整库注入"升级为"按需检索"，直接兑现降本 |
| 分层记忆（`mem_layered.py`） | **Memory（长期记忆）** — `create_session`→`add_message`→`commit_session` 自动抽取 | 账户私密块 + 角色共享库的云端版 |
| 多设备共享角色库 | 多 Agent 协作共享（一个 Context 作中枢） | 天然支持 |
| 账户/角色隐私隔离 | 多租户安全隔离（agent_id 隔离） | 我们的 PII 路由仍须保留 |

接入方式：MCP / CLI / HTTP API / Python SDK（`openviking`），Base URL `https://api.vikingdb.cn-beijing.volces.com/openviking`，独立 OpenViking API Key。费用走 **Agent Plan 的 AFP 额度抵扣**，与现有 LLM/TTS/ASR 的方舟 ark key 同体系、不冲突。

---

## 1. 混合后端策略（核心设计）

**不重写 provider 接口、不改动策略路由层，只替换存储/检索后端。**

- **知识库 → Resource**：角色知识目录 `add_resource` 导入；per-turn 调 OpenViking 语义检索拿 top-k 片段注入，token 从"整库"降到"相关片段"。
- **记忆 → Memory（双命名空间复用 agent_id）**：
  - 私密块 `account:{MAC}` → agent_id = 设备 MAC（或哈希），隔离到账户，**永不外传**。
  - 角色块 `role:{role_id}` → 一个共享 agent_id，所有设备写入同一角色库（跨设备共享）。
- **红线**：本地 `classify_segment` PII 分类**写入前执行**，PII 只进账户命名空间，角色命名空间物理上不含 PII。OpenViking 的多租户隔离是"团队级"，不能替我们判断"这条是不是 PII"。
- **本地 YAML 永远保留**：作缓存 + 回退，使云端化不破坏"0 外部依赖"的本地飞轮物理基础。

### 启用开关

| 维度 | 默认 | 激活条件 |
|---|---|---|
| 知识库云端检索 | 关（走本地整库注入） | `OpenVikingContext.enabled=true` + `api_key` |
| 记忆云端角色库 | 关（走本地 YAML） | 同上 |
| 私密块上云 | **永不** | —（红线） |

未装 SDK / 无 key / 网络异常 → **全部自动回退本地**，绝不破坏 MVP 链路（已验证）。

---

## 2. 落地文件清单（已实现）

| 文件 | 作用 |
|---|---|
| `core/utils/openviking_config.py` | 统一读配置：主 `config.yaml` → 覆盖层 `data/.config.yaml` → 环境变量（`OPENVIKING_API_KEY` 等）。`is_cloud_enabled()` 判定云端是否真可用。 |
| `core/rag/rag_openviking.py` | RAG provider。`persona_prime()` 接口对齐 `local_rag`，云端优先、本地回退；`sync_knowledge_base()` 把角色知识目录导入 Resource。 |
| `core/rag/local_kb_feedback.py` | **Phase D 本地回流闭环**：每轮对话后 LLM 抽取事实性知识（排除 PII/闲聊/重复），追加到 `data/rag_index/role_{name}/feedback_facts.json`；`local_rag` 的 `persona_prime`（全文注入）与 `build_collection`（逐问检索）均读取，使本地知识库随用随厚。完全独立于云端。 |
| `core/providers/memory/mem_openviking/mem_openviking.py` | 记忆 provider。双命名空间本地 YAML（缓存/回退）+ 云端角色块增强；私密块永不上云；PII 分类复用 `mem_layered` 规则分类器（self-contained）。 |
| `core/connection.py`（745-750） | RAG 调用点已由 `local_rag.persona_prime` 切到 `rag_openviking.persona_prime`。 |
| `data/.config.yaml` | `selected_module.Memory: mem_openviking`；新增 `Memory.mem_openviking` 块；新增 `OpenVikingContext` 块（`enabled:false`）。 |

---

## 3. 配置接线

`data/.config.yaml` 已写入：

```yaml
selected_module:
  LLM: DoubaoPlanLLM
  TTS: VolcesPlanTTS
  ASR: VolcesPlanASR
  Memory: mem_openviking          # 云端 OpenViking 记忆（混合后端）

Memory:
  mem_openviking:
    type: mem_openviking
    llm: DoubaoPlanLLM

OpenVikingContext:
  enabled: false                 # 先关：本地优先跑通
  api_key: ""                    # 推荐环境变量 OPENVIKING_API_KEY
  base_url: https://api.vikingdb.cn-beijing.volces.com/openviking
  agent_id_prefix: xiaoluoke
  knowledge_resource_path: viking://resources/xiaoluoke/kb
  init_top_k: 3
  memory_top_k: 5
```

激活云端（两步）：
1. `pip install openviking`（服务端 `.venv`）
2. 设 `OPENVIKING_API_KEY=...` 环境变量，并把 `OpenVikingContext.enabled` 改为 `true`

——无需改任何代码，provider 自动走云端路径。

---

## 4. 验证结果（2026-08-24）

- ✅ 工厂 `memory.create_instance("mem_openviking", ...)` 正确加载 `MemoryProvider`
- ✅ 真实服务器配置（含 `data/.config.yaml` 覆盖层）合并后，`selected_module.Memory = mem_openviking` 生效
- ✅ `is_cloud_enabled()` 默认 `False` → 走本地，不破链路
- ✅ `rag_openviking.persona_prime` 未配置云端时回退 `local_rag`，无异常
- ✅ `mem_openviking` 实例化 + `init_memory` + 异步 `query_memory` 正常
- ⚠️ 云端路径（OpenViking SDK 调用）尚未实跑：需装 SDK + 填 key 后再端到端验证

---

## 5. 分阶段路线（后续）

- **Phase A（已落地，本地跑通）**：RAG/记忆 provider 接线 + 混合后端骨架 + 配置开关。
- **Phase B（装 SDK 即用）**：`pip install openviking` 后验证知识库上云（`sync_knowledge_base`）+ 记忆云端角色库读写；确认跨设备角色记忆共享。
- **Phase C（策略层）**：引入 `local_confidence` 门控——本地知识库健康度低时升云、本地够强时留本地，把"飞轮论"工程化；并可接 `/api/usage` 看板统计云端命中率/成本。
- **Phase D（已落地 2026-08-24）：本地回流闭环**。`core/rag/local_kb_feedback.py` 在每轮对话后（与记忆同生命周期、独立线程）用本地 LLM 抽取事实性知识 → 置信度过滤(>=0.6) + 去重 → 落盘 `feedback_facts.json`。`local_rag.persona_prime` 全文注入时拼接、`build_collection` 纳入向量索引，RAG 维度也进入「用的越多本地越厚」飞轮。|

## 6. 风险

- **地域/配额**：仅北京地域 + 仅 Agent Plan 个人版 AFP 抵扣。需确认当前 Ark 套餐含该额度。
- **延迟**：每轮多一次网络往返；流水线已有云端 ASR/LLM/TTS（~700ms+），边际可控；可并行化。
- **厂商锁定**：云端化会打破"0 外部依赖"本地飞轮——故坚持**混合后端**，本地 YAML 作主/缓存，云端作"健康度低时扩容"。
- **SDK 不确定性**：OpenViking 方法名（recall/query、create_session/session 等）以官方 SDK 为准；代码已对常见命名做容错探测，且任何云端异常均回退本地。

---

## 7. 架构硬约束：本地真源飞轮（数据必须在本地有存档）

**底层原则（用户 2026-08-24 确立）**：无论问答用何种模型、中间经过多少次云端，只要端侧设备的链路必须经过本地服务器，**数据必须在本地有存档**。这样才能保证「用的越多 → 本地知识库越厚 → 在算法与 tokens 消耗本地化的前提下性能不降 → 用户量大后凭本地积累提高会话效率/质量、降低单次 tokens」。

**这不是偏好，而是对本地存档代码的硬约束**。据此对当前实现做"本地真源符合度"核查：

| 维度 | 本地存档机制 | 是否符合"运行时常沉淀" | 说明 |
|---|---|---|---|
| 记忆·私密块 | `account.yaml` 每轮 `_save_ns` | ✅ | 永不上云，本地唯一真源 |
| 记忆·角色块 | `role.yaml` 每轮 `_save_ns` + 云端增强 | ✅ | 本地先落盘，云端是额外同步 |
| RAG 知识库 | `feedback_facts.json` 每轮 LLM 抽取沉淀（Phase D） | ✅（Phase D 已闭环） | 本地对话抽取，随用随厚；与 `persona_prime`/`build_collection` 打通 |
| 埋点 | `usage_collector` JSONL | ✅（统计） | 仅用量统计，非知识沉淀 |

**Phase D 已闭环（2026-08-24）**：新增 `core/rag/local_kb_feedback.py`，每轮对话后在独立线程用本地 LLM 抽取事实性知识（角色设定/用户稳定偏好，排除 PII/闲聊/重复）→ 置信度过滤(>=0.6) + 去重 → 落盘 `data/rag_index/role_{name}/feedback_facts.json`。`local_rag.persona_prime` 全文注入时拼接该文件、`build_collection` 把其纳入向量索引，RAG 维度现在也满足「用的越多本地越厚」飞轮原则。|

**实现要点（Phase D）**：
- 抽取与存储完全**独立于 OpenViking 云端**：纯本地 LLM + 本地文件，即使云端未启用/未装 SDK，本地飞轮照样转，守住「数据必须在本地存档」红线。
- 防污染：置信度阈值 0.6、单轮上限 3 条、与既有事实去重；抽取 prompt 强制排除 PII（真实姓名/电话/住址/学校/家庭成员等）。
- 私密块(`account:{MAC}`)只进 `account.yaml`，绝不进共享角色知识库(`role.yaml`/`feedback_facts.json`)，物理隔离。
- 闭环后：本地知识库随使用自动增厚 → 后续 `local_confidence` 门控可逐步把更多查询留在本地 → 单次 tokens 下降、性能不降，兑现「量大后提效降耗」。|
> 此约束同时意味着：**云端永远是"增强/扩容"而非"替代"**——即使未来接 S2S 或更强模型，本地 YAML 仍是真源与回退。
