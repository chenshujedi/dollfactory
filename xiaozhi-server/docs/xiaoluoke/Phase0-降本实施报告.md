# 小洛克精灵 · Phase 0 降本实施报告

> 日期：2026-08-24
> 目标：在不推翻 MVP 的前提下，先吃下"性价比最高、0 硬件、可独立上线"的降本项。
> 结论：**模型路由已全链路打通并验证；方舟前缀缓存代码就绪（默认关闭，待方舟开通）；max_tokens 原已具备。**

---

## 一、本轮已完成（可上线）

### 1. 模型路由（llm_model 全链路打通）✅
**改动文件**
- `core/providers/llm/openai/openai.py`：`response()` / `response_with_functions()` 的 `model` 由写死 `self.model_name` 改为 `kwargs.get("model") or self.model_name`，支持按调用覆盖。
- `core/connection.py` `chat()`：从 `self._doll_role` 取 `llm_model`，作为 `model` 参数传入 LLM 调用（角色未指定则回退全局）。
- `data/doll_roles.json`：小洛克精灵新增 `"llm_model": "doubao-seed-2.0-mini"`。
- `doll-admin` 后台 SQLite：`role_groups.llm_model` 由空补为 `doubao-seed-2.0-mini`（上线换真实 MAC 走后台时仍需此值）。

**管理后台 UI**：经核查，`static/index.html` 本就含 `llm_model` 输入框（line 183）、列表展示（245）、编辑回填（264）、提交收集（277），且 `/api/role-groups` 的 PUT/POST 均接受 `llm_model` —— 前后端接线早已完备，本轮仅补齐库内空值，无需改前端。

**验证**：本地 `resolve("*")` 与后台 `/api/resolve?device_id=真实MAC` 均正确回传 `llm_model=doubao-seed-2.0-mini`；`model` 选择逻辑单测通过（传角色模型用角色、否则回退全局）。

### 2. 方舟前缀缓存（代码就绪，默认关闭）⚙️
**改动文件**：`core/providers/llm/openai/openai.py`
- 新增 `_maybe_apply_prompt_cache(request_params)`：对 `volces.com` 域名、首条 `system` 消息打 `cache_control: {"type": "ephemeral"}` 标记。
- **默认关闭**：仅当环境变量 `ARK_PROMPT_CACHE=1` 时启用，对 MVP 零侵入、不报错。
- 命中前提：需在方舟控制台开通对应模型的「推理(缓存)」服务，否则标记无效（被忽略）。

### 3. max_tokens 限制（原已具备，本轮未改）
`config.yaml` 已固定 `max_tokens: 800`，`response()` 已读取该值作为上限，属合理约束。

---

## 二、验证结果

| 检查项 | 结果 |
|---|---|
| `py_compile` openai.py / connection.py / resolver | 通过 |
| 本地解析透传 llm_model | 通过 |
| 后台 /api/resolve 透传 llm_model | 通过 |
| model 选择逻辑（覆盖/回退） | 通过 |
| 前缀缓存钩子默认关闭且不破坏 | 通过 |

---

## 三、未做 / 暂缓（原因）

1. **结构化输出（JSON `{reply,emotion,memory}`）**：需改 LLM 输出契约与下游流式解析，破坏现有 MVP 稳定性，风险高。建议并入 Phase 2 情感层统一设计。
2. **语义缓存 / 上下文压缩 / 长期记忆(Mem0) / 情感调节层 / 人格图谱 / 每问 RAG 检索 / 后台监控看板**：属 Phase 1–3，本轮未启动。
3. **模型升级到角色扮演专用模型**（如 `doubao-seed-character`）：路由机制已支持，仅改 `llm_model` 字段值即可，前提是方舟对该 key 开放权限。当前用 `doubao-seed-2.0-mini` 仅作链路验证。

---

## 四、需你处理的事项（决策/联调）

- [ ] **重启主服务器**（8001/8003）使代码生效，真机联调听声确认模型路由无误（主服当前未运行）。
- [ ] **方舟控制台**确认 `doubao-seed-2.0-mini` 已开通「推理(缓存)」服务 → 设 `ARK_PROMPT_CACHE=1` 重启主服，观察 `usage.cache_read_input_tokens` 验证降本。
- [ ] 决定是否将 `llm_model` 升级为角色扮演专用模型（Seed-Character 等）。
- [ ] Phase 1–3（记忆/情感/监控等）的取舍与排期由你定。

---

## 五、生效方式
- 角色解析每次新连接实时读取，重启主服后新连接即走新模型路由。
- 前缀缓存需额外 **环境变量 `ARK_PROMPT_CACHE=1` + 方舟开通缓存服务** 才生效。
