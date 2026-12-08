# 奕念 Demo · 本机小智服务器配置优化方案 v0.2

> 输入：`/home/ubuntu/luannian/` 下 6 份文件（v0.1 方案、附录、角色组 JSON、配置覆盖片、台词表、提示词模板）
> 基线：本机当前仍在为「栾念」真机（MAC `84:C7:BB:XX:XX:XX`）提供语音服务
> 结论：**不能按 v0.1 做全局配置覆盖**，必须改为「按设备/角色隔离的 Demo Profile」，否则会同时改掉栾念的行为。

---

## 0. 结论先行

1. **v0.1 的配置覆盖片有 9 处与实际代码不符**（见第 2 节），其中 4 处会直接导致「改了不生效」或「栾念被连带改坏」。
2. **推荐方案：单容器 + 设备级 Demo Profile**。
   - 新增角色组「奕念」（`status: draft`），只绑定 Demo 设备 MAC；
   - 连接建立时按角色名识别，若是奕念则对**该连接自己的 config 副本**应用 Demo 参数（`ConnectionHandler.config` 在 `__init__` 中是 `copy.deepcopy`，天然按连接隔离）；
   - 栾念连接完全不受影响，无需第二套服务、无需改公网入口。
3. **代码改动收敛为 3 个文件 + 1 个新文件 + 1 处 compose 挂载**：
   - 新增 `core/utils/demo_mode.py`（应用 Demo 参数 + 固定台词播放）
   - `core/connection.py`（接入 Demo Profile、回复长度约束可配置）
   - `core/handle/textHandler/listenMessageHandler.py`（`[demo_say]` 固定台词通道）
   - `core/providers/asr/volces_plan_asr.py`（空识别兜底）
   - `docker-compose.yml` 增加新文件只读挂载并重建容器
4. 台词表与提示词模板放 `data/`（已是读写挂载），**不需要新增根目录挂载**。
5. 固定台词 18 句、空识别兜底、即兴回答三条通道互不污染：固定台词不走 LLM、不写字幕、不进对话历史；即兴回答不走工具/记忆；空识别必落到 `asr_fail`。

---

## 1. 本机现状（方案基线）

| 项 | 现状 |
|---|---|
| 服务端 | 容器 `xiaozhi-esp32-server`，WS 8001 / HTTP+OTA 8003 |
| 管理后台 | 容器 `doll-admin`，8787，SQLite 为角色唯一权威源 |
| 实际 compose | `/home/ubuntu/小智/xiaozhi-server/docker-compose.yml`（代码用**文件级只读挂载**，新增文件必须加挂载） |
| 当前默认角色 | 栾念（role_group id=7，已发布 v2，线上发布单 id=5） |
| 当前测试设备 | `84:C7:BB:XX:XX:XX`（绑定栾念，4G） |
| 商用 API 档案 | LLM `ark_plan_mini` / TTS `volces_seed_tts` / ASR `volces_sauc_asr` / Memory `mem_openviking_hybrid`，`api_providers.yaml` 每 3 秒热加载 |
| TTS | 火山 seed-tts-2.0 双流，`speaker` 由角色组 `tts_voice` 覆盖 |
| ASR | 火山 sauc 流式，`idle_timeout` 当前 4.0 |
| VAD | `min_silence_duration_ms=1200`、`semantic_fallback_ms=3500`（栾念用） |
| 回复限制 | `reply_limit: 60 字 / 2 句` + `connection.py` 内硬编码「2 句、60 字」约束 |
| 会话结束 | `close_connection_no_voice_time=120`；`exit_commands: ["退出","关闭"]` |
| 唤醒相关 | `enable_greeting: true`、`enable_wakeup_words_response_cache: true`、`wakeup_words` 含 11 个词（不含「你好小益」） |
| 提示词模板 | `prompt_template: agent-base-prompt.txt`（通用助手规则，会与剧本冲突） |
| 记忆 | `mem_openviking_hybrid`（云端 SDK 未装，实际回退本地；每轮会抽记忆） |
| 已有能力 | 角色路由、按角色换音色、RAG、MCP、TTS 本地缓存、`[device_call]` 固定台词分支 |

---

## 2. v0.1 与实际代码的差异（必须修正）

| # | v0.1 写法 | 实际情况 | 修正 |
|---|---|---|---|
| 1 | `TTS.VolcesPlanTTS.audio_params` | 运行时 `selected_module.TTS` 已被 `api_providers.yaml` 热加载改成 `volces_seed_tts`，`VolcesPlanTTS` 块**不生效** | 按连接的 `config["TTS"]["volces_seed_tts"]` 覆盖（动态取 `selected_module.TTS`） |
| 2 | `ASR.VolcesPlanASR.idle_timeout` | 同上，实际 profile 名是 `volces_sauc_asr`，`VolcesPlanASR` 块不生效 | 按连接覆盖 `config["ASR"]["volces_sauc_asr"]["idle_timeout"]` |
| 3 | `selected_module.Memory: nomem` | `api_providers.yaml` 的 `active.Memory` 会在启动/热加载时覆盖该键 | **直接 `conn.memory = None`**（连接级），既跳过召回也跳过保存 |
| 4 | `selected_module.Intent: nointent` | 该项不受 `api_providers` 管理，配置有效 | 可保留；同时设 `conn.intent=None`、`intent_type="nointent"`、`load_function_plugin=False` |
| 5 | `reply_len_constraint: ""` | 代码里是硬编码常量，必须改代码 | 改为读配置；同时**关闭 `reply_limit`（60 字/2 句）**，否则即兴回答仍被截断 |
| 6 | 空识别兜底改 `asr/base.py` 的 `if text_len > 0` 加 `else` | 本机 ASR 是流式 `volces_plan_asr`，空文本时 **根本不会调用** `base.handle_voice_stop` | 改 `volces_plan_asr._forward_asr_results` 的 `final` 分支 |
| 7 | `close_connection_no_voice_time: 600` | 该值在 `__init__` 已算出 `timeout_seconds = +60` | 覆盖配置的同时重算 `conn.timeout_seconds` |
| 8 | `exit_commands: []` | 该值在 `__init__` 已赋给 `self.cmd_exit` | 覆盖配置的同时 `conn.cmd_exit=[]` |
| 9 | `prompt_template: demo-yinian-prompt.txt` | `PromptManager` 在 `ConnectionHandler.__init__` 就加载模板，晚改不生效 | 覆盖后调用 `prompt_manager._load_base_template()` 重载 |
| 10 | `/api/devices` 传 `role_group_id` | 实际接口只读 `role_group`（角色**名字**） | 改为 `{"mac":"...","role_group":"奕念"}` |
| 11 | 台词表/模板放服务端根目录 | 根目录未挂载，只有文件级挂载；放根目录需重建镜像 | 放 `data/`（读写挂载），模板路径写 `data/demo-yinian-prompt.txt` |
| 12 | 新增 `core/utils/demo_lines.py` | 代码目录未整体挂载，新文件不会出现在容器 | 在 compose 增加该文件只读挂载 + `--force-recreate` |

---

## 3. 方案总览

### 3.1 隔离策略

```
设备连接 (WS /xiaozhi/v1/)
  → handle_connection 取 device-id
  → _initialize_components 第一行：apply_demo_profile(conn)
       ├─ 读 config["demo"]（enabled / role_names / device_ids）
       ├─ 调 doll_role_resolver.resolve(device_id)
       ├─ 命中「奕念」→ 只改 conn.config（连接级副本）+ conn 上的运行态
       └─ 未命中 → 原样返回，栾念/其它角色零影响
  → TTS / ASR / Memory / Intent 用覆盖后的配置初始化
```

### 3.2 三条对话通道

| 通道 | 触发 | 路径 | 是否进 LLM/记忆 |
|---|---|---|---|
| 固定台词 | 设备发 `listen detect text="[demo_say]key"` | 查 `demo_yinian_lines.json` → 延迟 → TTS 队列 | 否 |
| 即兴回答 | 设备 `listen start(manual)` → 音频 → `listen stop` | 流式 ASR → LLM（奕念提示词 + Demo 模板）→ TTS | 是（LLM），记忆已禁用 |
| 空识别兜底 | 结束帧后最终文本为空 | 查 `asr_empty_fallback_key` → 播 `asr_fail` | 否 |

### 3.3 为什么不用第二套实例

- 第二容器需要独立端口/独立公网路径/独立 API key/独立 TTS 缓存，资源翻倍；
- Demo 设备按 MAC 路由到新角色组，单容器已能完全隔离；
- 文件级挂载 + 连接级 config 副本，改动面可控（3 个文件 + 1 个新文件）。

---

## 4. 配置项映射表

| 目标项 | Demo 目标值 | 落地位置 | 作用域 |
|---|---|---|---|
| 角色名 / 显示名 | 奕念 / 奕念 · 互动陪伴玩偶 | doll-admin 角色组 | 设备级 |
| system_prompt | `奕念_role_group.json` 全文 | doll-admin 角色组 | 设备级 |
| greeting | 空 | doll-admin 角色组 | 设备级 |
| tts_voice | `ICL_uranus_zh_male_chengshuzongcai_tob` | doll-admin 角色组 | 设备级 |
| llm_model | `doubao-seed-2.0-mini` | doll-admin 角色组 | 设备级 |
| rag_enabled | false | doll-admin 角色组 | 设备级 |
| status | draft | doll-admin 角色组 | 不影响默认组 |
| enable_greeting | false | `conn.config` | 连接级 |
| enable_wakeup_words_response_cache | false | `conn.config` | 连接级 |
| wakeup_words | [] | `conn.config` | 连接级 |
| close_connection_no_voice_time | 600（+ `timeout_seconds=660`） | `conn.config` + `conn.timeout_seconds` | 连接级 |
| exit_commands | []（+ `conn.cmd_exit=[]`） | `conn.config` + `conn.cmd_exit` | 连接级 |
| system_error_response | `……等一下，我再说一遍。` | `conn.config` | 连接级 |
| reply_len_constraint | `""`（不追加） | 代码 + `conn.config` | 连接级 |
| reply_limit | `enabled: false` | `conn.config` | 连接级 |
| prompt_template | `data/demo-yinian-prompt.txt` | `conn.config` + 重载模板 | 连接级 |
| selected_module.Intent | `nointent` | `conn.config` | 连接级 |
| intent 实例 | `None` | `conn.intent` | 连接级 |
| Memory | 禁用 | `conn.memory = None` | 连接级 |
| TTS speech_rate / loudness_rate | -8 / -5 | `conn.config.TTS[当前TTS档案].audio_params` | 连接级 |
| ASR idle_timeout | 10.0 | `conn.config.ASR[当前ASR档案].idle_timeout` | 连接级 |
| 固定台词表 | `data/demo_yinian_lines.json` | `data/` | Demo 设备 |
| 空识别兜底 key | `asr_fail` | `data/.config.yaml` 的 `demo` 块 | Demo 设备 |

> 说明：`demo` 块本身写在全局 `data/.config.yaml`，但**只有 apply_demo_profile 命中奕念角色时才生效**；栾念连接读取不到这些行为。

---

## 5. 代码改动清单

### 5.1 新增 `core/utils/demo_mode.py`

职责：识别 Demo 连接、应用连接级覆盖、播放固定台词。

```python
import asyncio
import json
import os
import time
import uuid

from core.providers.tts.dto.dto import ContentType, SentenceType, TTSMessageDTO

TAG = __name__
_lines_cache = {"mtime": 0, "lines": {}}


def _norm_mac(value: str) -> str:
    return "".join(ch for ch in (value or "").upper() if ch.isalnum())


def _match_demo_role(conn, demo: dict) -> bool:
    from core.utils.doll_role_resolver import resolve

    roles = set(demo.get("role_names") or [])
    devices = {_norm_mac(x) for x in (demo.get("device_ids") or []) if x}
    mac = _norm_mac(conn.device_id or "")
    if devices and mac in devices:
        return True
    if not roles:
        return False
    role = resolve(conn.device_id) or {}
    return role.get("name") in roles


def apply_demo_profile(conn) -> bool:
    demo = conn.config.get("demo") or {}
    if not demo.get("enabled"):
        return False
    try:
        if not _match_demo_role(conn, demo):
            return False
    except Exception:
        return False

    conn._demo_mode = True

    # 会话生命周期
    idle = int(demo.get("close_connection_no_voice_time", 600))
    conn.config["close_connection_no_voice_time"] = idle
    conn.timeout_seconds = idle + 60
    conn.config["exit_commands"] = []
    conn.cmd_exit = []
    conn.config["wakeup_words"] = []
    conn.config["enable_wakeup_words_response_cache"] = False
    conn.config["enable_greeting"] = False
    conn.config["system_error_response"] = demo.get(
        "system_error_response", "……等一下，我再说一遍。"
    )

    # 回复长度：关闭 60 字/2 句硬限与提示词硬约束
    conn.config["reply_len_constraint"] = ""
    conn.config["reply_limit"] = {"enabled": False}

    # 提示词模板：必须在组件初始化前换掉并重载
    conn.config["prompt_template"] = demo.get(
        "prompt_template", "data/demo-yinian-prompt.txt"
    )
    try:
        conn.prompt_manager._load_base_template()
    except Exception:
        pass

    # 意图/工具：全部关闭
    conn.config.setdefault("selected_module", {})["Intent"] = "nointent"
    conn.intent = None
    conn.intent_type = "nointent"
    conn.load_function_plugin = False

    # 记忆：连接级禁用（不召回、不保存）
    conn.memory = None

    # TTS：按当前生效档案覆盖语速/音量
    tts_name = (conn.config.get("selected_module") or {}).get("TTS")
    if tts_name:
        conn.config.setdefault("TTS", {}).setdefault(tts_name, {})[
            "audio_params"
        ] = dict(demo.get("tts_audio_params") or {})

    # ASR：放宽空闲超时，避免 4G 抖动触发 45000081
    asr_name = (conn.config.get("selected_module") or {}).get("ASR")
    if asr_name:
        conn.config.setdefault("ASR", {}).setdefault(asr_name, {})[
            "idle_timeout"
        ] = float(demo.get("asr_idle_timeout", 10.0))

    return True


def _load_lines(conn) -> dict:
    demo = conn.config.get("demo") or {}
    path = demo.get("lines_file", "data/demo_yinian_lines.json")
    try:
        mtime = os.path.getmtime(path)
        if _lines_cache["mtime"] != mtime:
            with open(path, encoding="utf-8") as f:
                _lines_cache["lines"] = (json.load(f) or {}).get("lines", {})
            _lines_cache["mtime"] = mtime
    except Exception:
        return {}
    return _lines_cache["lines"]


async def play_demo_line(conn, key: str) -> bool:
    if not key or not getattr(conn, "_demo_mode", False):
        return False
    item = _load_lines(conn).get(key)
    if not item:
        conn.logger.bind(tag=TAG).warning(f"未找到 Demo 台词: {key}")
        return False

    # TTS 可能仍在初始化：最多等 3 秒（与 [device_call] 分支一致）
    start = time.time()
    while time.time() - start < 3:
        if conn.tts:
            break
        await asyncio.sleep(0.1)
    if not conn.tts:
        return False

    text = item.get("text") or ""
    delay = float(item.get("delay_ms", 0)) / 1000.0
    if delay:
        await asyncio.sleep(delay)

    sentence_id = uuid.uuid4().hex
    conn.sentence_id = sentence_id
    conn.tts.store_tts_text(sentence_id, text)
    conn.tts.tts_text_queue.put(
        TTSMessageDTO(
            sentence_id=sentence_id,
            sentence_type=SentenceType.FIRST,
            content_type=ContentType.ACTION,
        )
    )
    conn.tts.tts_one_sentence(
        conn, ContentType.TEXT, content_detail=text, sentence_id=sentence_id
    )
    conn.tts.tts_text_queue.put(
        TTSMessageDTO(
            sentence_id=sentence_id,
            sentence_type=SentenceType.LAST,
            content_type=ContentType.ACTION,
        )
    )
    conn.logger.bind(tag=TAG).info(f"播放 Demo 台词: {key} -> {text}")
    return True
```

### 5.2 `core/connection.py`

**改动 A：`_initialize_components` 第一行接入 Demo Profile（必须早于 TTS/ASR 初始化）**

```python
def _initialize_components(self):
    try:
        from core.utils.demo_mode import apply_demo_profile
        if apply_demo_profile(self):
            self.logger.bind(tag=TAG).info("已应用奕念 Demo 连接配置")
        if self.tts is None:
            ...
```

**改动 B：回复长度硬约束改为可配置（约 799-805 行）**

```python
_REPLY_LEN_CONSTRAINT = self.config.get("reply_len_constraint")
if _REPLY_LEN_CONSTRAINT is None:
    _REPLY_LEN_CONSTRAINT = (
        "【回答长度约束】你是语音交互玩偶，用户通过语音听你说话。\n"
        "每次最多回复 2 句话、总数不超过 60 字，直接给答案；\n"
        "不要展开长故事、不要列清单、不要分段换行、不要使用 Markdown 格式。\n"
        "超出部分会被系统直接截断，所以请把最重要的内容放在前两句。"
    )
if _REPLY_LEN_CONSTRAINT:
    self.config["prompt"] = f"{self.config.get('prompt', '')}\n\n{_REPLY_LEN_CONSTRAINT}"
```

> 默认（未配置 `reply_len_constraint`）行为与现在完全一致，栾念不受影响。

### 5.3 `core/handle/textHandler/listenMessageHandler.py`

在 `state == "detect"` 且 `"text" in msg_json` 的分支里，`[device_call]` 判断**之前**插入：

```python
if original_text.startswith("[demo_say]"):
    from core.utils.demo_mode import play_demo_line
    key = original_text[len("[demo_say]"):].strip()
    await play_demo_line(conn, key)
    return
```

### 5.4 `core/providers/asr/volces_plan_asr.py`

在 `_forward_asr_results` 的 `if final:` 分支补空识别兜底（仅 Demo 连接）：

```python
if final:
    if self.text and audio_data and (
        conn.client_voice_stop or self._is_stopping
    ):
        await self.handle_voice_stop(conn, audio_data.copy())
    elif not self.text and getattr(conn, "_demo_mode", False):
        key = (conn.config.get("demo") or {}).get("asr_empty_fallback_key")
        if key:
            from core.utils.demo_mode import play_demo_line
            await play_demo_line(conn, key)
    break
```

### 5.5 `docker-compose.yml`（`/home/ubuntu/小智/xiaozhi-server/docker-compose.yml`）

在代码覆盖挂载段新增一行：

```yaml
      - ./core/utils/demo_mode.py:/opt/xiaozhi-esp32-server/core/utils/demo_mode.py:ro
```

然后：

```bash
cd /home/ubuntu/小智/xiaozhi-server
sudo -n docker compose up -d --no-build --force-recreate xiaozhi-esp32-server
```

> `--force-recreate` 会重建容器，**当前在线连接会断开一次**，建议避开栾念测试时段。

---

## 6. `data/.config.yaml` 新增块

```yaml
# 奕念 Demo 连接级配置（仅对绑定「奕念」角色的设备生效，栾念不受影响）
demo:
  enabled: true
  role_names: ["奕念"]
  # device_ids: ["AA:BB:CC:DD:EE:FF"]   # 可选：精确到 MAC，优先级高于 role_names
  lines_file: data/demo_yinian_lines.json
  prompt_template: data/demo-yinian-prompt.txt
  asr_empty_fallback_key: asr_fail
  close_connection_no_voice_time: 600
  system_error_response: "……等一下，我再说一遍。"
  tts_audio_params:
    speech_rate: -8
    loudness_rate: -5
  asr_idle_timeout: 10.0
```

---

## 7. 角色组、设备绑定与文件落地

### 7.1 文件复制

```bash
cp /home/ubuntu/luannian/demo_yinian_lines.json  /home/ubuntu/小智/xiaozhi-server/data/
cp /home/ubuntu/luannian/demo-yinian-prompt.txt  /home/ubuntu/小智/xiaozhi-server/data/
```

### 7.2 建角色组（`status: draft`，不会抢默认组）

```bash
curl -sS -X POST http://127.0.0.1:8787/api/role-groups \
  -H 'Content-Type: application/json' \
  --data-binary @/home/ubuntu/luannian/奕念_role_group.json
```

### 7.3 绑定 Demo 设备（注意参数是 `role_group` 名字）

```bash
curl -sS -X POST http://127.0.0.1:8787/api/devices \
  -H 'Content-Type: application/json' \
  -d '{"mac":"<DEMO_DEVICE_MAC>","role_group":"奕念","notes":"奕念demo拍摄机"}'
```

### 7.4 验证路由

```bash
curl -sS 'http://127.0.0.1:8787/api/resolve?device_id=<DEMO_DEVICE_MAC>'
# 期望：resolved=true，role_group.name=奕念
```

> 新建/改绑后 `doll-admin` 会自动把默认角色写回 `data/doll_roles.json`；奕念不是默认组，不会出现在镜像里。后台故障时 Demo 设备会回退默认组（栾念），拍摄期需保证 `doll-admin` 在线。

---

## 8. TTS 预热（18 句）

固定台词要「零云端合成延迟」，必须在拍摄前用**与运行时完全相同**的 `speaker + audio_params` 预热；缓存 key 含 `text + voice + endpoint + resource + audio_params`。

```bash
sudo -n docker exec -i xiaozhi-esp32-server python3 - <<'PY'
import asyncio, json, yaml
from config.config_loader import load_config
from core.utils.api_providers import patch_config
from core.utils.modules_initialize import initialize_tts

async def main():
    cfg = await load_config()
    with open("data/api_providers.yaml", encoding="utf-8") as f:
        patch_config(cfg, yaml.safe_load(f) or {})
    demo = cfg["demo"]
    name = cfg["selected_module"]["TTS"]
    cfg["TTS"][name]["speaker"] = "ICL_uranus_zh_male_chengshuzongcai_tob"
    cfg["TTS"][name]["audio_params"] = demo["tts_audio_params"]
    tts = initialize_tts(cfg)
    lines = json.load(open(demo["lines_file"], encoding="utf-8"))["lines"]
    stats = await tts.prewarm([v["text"] for v in lines.values()])
    print("prewarm:", stats)

asyncio.run(main())
PY
```

> 预热后不要临时改 `speech_rate` / `loudness_rate` / `speaker` / `cache_dir`，否则缓存 key 变化，预热作废。

---

## 9. 不影响栾念的验证

| 检查 | 期望 |
|---|---|
| 栾念设备连接 | 日志出现「角色路由命中组[栾念]」，**没有**「已应用奕念 Demo 连接配置」 |
| 栾念会话参数 | VAD 1.2s/3.5s、`reply_limit` 60 字/2 句仍生效、「退出/关闭」仍能结束 |
| 栾念 TTS | 仍用 `ICL_uranus_zh_male_yuanqishaonian_tob`，语速/音量不变 |
| 栾念记忆 | 仍每轮召回/保存（openviking 回退本地告警与现在一致） |
| 奕念设备连接 | 日志出现「已应用奕念 Demo 连接配置」；TTS 音色 `chengshuzongcai`；ASR `idle_timeout=10.0` |
| 两条连接同时在线 | 互不串参数（连接级 config 副本） |
| 代码回归 | 未配置 `reply_len_constraint` 时，回复长度行为与改动前一致 |

---

## 10. 风险与回滚

| 风险 | 等级 | 处置 |
|---|---|---|
| `--force-recreate` 断开会话 | 中 | 避开栾念测试时段；提前告知 |
| Demo 设备 MAC 未绑定 → 落到默认组栾念 | 高 | 实施后必须 `/api/resolve` 验证 `name=奕念`，再开拍 |
| `doll-admin` 故障 → 回退栾念 | 中 | 拍摄期保持后台在线；必要时临时把 Demo MAC pin 到本地镜像（拍完恢复） |
| 即兴回答说出真实演员名/收尾名字 | 中 | 提示词已禁；验收时逐条检查 LLM 路径 |
| 「栾念」被识别成同音字 | 中 | 演员放慢咬字；必要时加 ASR 后处理映射 |
| 4G 抖动触发 ASR 45000081 | 中 | Demo 连接 `idle_timeout=10.0`；日志盯该错误码 |
| 固定台词被误触 | 低 | `[demo_say]` 为文本消息，只有固件能发；ASR 文本不会被解析为该前缀（除非用户念出方括号） |
| 预热缓存失效 | 低 | 参数定稿后再预热；拍摄当天不改参数 |

### 回滚命令

```bash
# 1) 代码回滚（实施前会生成 .bak 时间戳）
cd /home/ubuntu/小智/xiaozhi-server
cp -a core/connection.py.bak.<TS> core/connection.py
cp -a core/handle/textHandler/listenMessageHandler.py.bak.<TS> core/handle/textHandler/listenMessageHandler.py
cp -a core/providers/asr/volces_plan_asr.py.bak.<TS> core/providers/asr/volces_plan_asr.py
rm -f core/utils/demo_mode.py
# 2) compose 删除 demo_mode 挂载行后重建
sudo -n docker compose up -d --no-build --force-recreate xiaozhi-esp32-server
# 3) 配置回滚
cp -a data/.config.yaml.bak.<TS> data/.config.yaml
# 4) 角色解绑/删除（先解绑设备，再删角色组）
curl -sS -X PUT http://127.0.0.1:8787/api/devices/<device_row_id> \
  -H 'Content-Type: application/json' -d '{"role_group":"栾念"}'
curl -sS -X DELETE http://127.0.0.1:8787/api/role-groups/<rg_id>
```

---

## 11. 验收步骤

1. **文本通道（免真机）**：hello → `listen detect text="[demo_say]tuesday"` → 收到 TTS 音频，文本逐字为「……你上次也这么说。周二。说完就去改了第九版。」，延迟符合台词表。
2. **空识别兜底**：发一段静音或含糊音频 → 收到「……我没听懂。但我想听你说完。你再说一遍。」，不是沉默。
3. **即兴提问**：手动模式说「我今天搞砸了」→ 收到符合人设的单句短答，无问候、无工具调用、无「小智/小益/小洛克」，且未被 60 字/2 句截断。
4. **真机 4G**：连跑三轮，`server.log` 无 ASR 45000081、无异常断连。
5. **栾念回归**：栾念设备连接、对话、退出、记忆均与改动前一致。
6. **收尾检查**：「尚之桃」只在 `favorite` / `whisper_name` 两条固定台词出现，LLM 路径一次都没有。

---

## 12. 实施顺序与待确认

### 实施顺序

1. 备份：compose、connection.py、listenMessageHandler.py、volces_plan_asr.py、data/.config.yaml、doll_admin.db
2. 复制 `demo_yinian_lines.json`、`demo-yinian-prompt.txt` 到 `data/`
3. 新增 `core/utils/demo_mode.py`，改 3 个文件，compose 加挂载
4. 追加 `data/.config.yaml` 的 `demo` 块
5. `docker compose up -d --no-build --force-recreate xiaozhi-esp32-server`
6. 建角色组「奕念」+ 绑定 Demo 设备 MAC + `/api/resolve` 验证
7. TTS 预热 18 句
8. 按第 11 节验收

### 待确认

- **Demo 设备 MAC**（绑定角色组必需；未知则先用 `device_ids` 占位并跳过绑定验证）
- 是否接受重建容器导致的**一次短暂断连**（栾念真机在线时）
- Demo 拍摄时间窗口（决定 `demo.enabled` 是长期保留还是拍完关闭）
- 是否需要保留 `Memory` 的长期记忆（当前方案 Demo 期完全禁用；拍完恢复栾念不受影响）
