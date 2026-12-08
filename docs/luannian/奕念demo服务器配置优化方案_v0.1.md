# 奕念 Demo · 小智服务器优化方案 v0.1

## 0. 结论先行

1. **只改配置挡不住剧本漂移**：默认提示词拼装会追加「2–4 句、60–120 字」硬约束、`agent-base-prompt.txt` 的通用助手规则、自动记忆沉淀、问候语、结束语、退出词、工具意图。这些都会让玩偶在拍摄现场说出剧本外的台词。
2. **逐字还原必须加一条固定台词通道**：剧本 18 句全部走固定台词（事件 key → 文本 + 延迟）；剧本外的即兴提问才走 ASR→LLM→TTS。这正是投资人要看的「AI 能接住没写好的问题」，同时保证写好的一句不错。
3. **改动总量**：配置覆盖 1 份、角色组 1 个、台词表 1 份、模板 1 份；服务端新增 1 个模块、3 处小改（约 30 行）。不动原文件，全部另存。
4. **4G 上的 0.8 秒延迟不要靠云链路凑**：由服务器按台词配置定时播放，误差可忽略。

## 1. 18 句台词的通道映射（核心）

设备只需上报事件 key：`{"type":"listen","state":"detect","text":"[demo_say]事件key"}`。服务器查表播放，不调用 LLM。

| 事件 key | 剧本位置 | 台词 | 延迟 ms |
|---|---|---|---|
| `open_late` | 开场 | ……怎么这么晚。 | 0 |
| `scratch_back` | 一场·划背 | 别挠，痒。 | 0 |
| `tuesday` | 一场 | ……你上次也这么说。周二。说完就去改了第九版。 | 0 |
| `denial` | 一场 | 谁记得。我随便说的。 | 300 |
| `ate` | 一场 | ……吃了吗。桌上那个还没拆。 | 500 |
| `proposal_fail` | 二场 | 过不了。 | 0 |
| `treat` | 二场 | ……过了你请我吃什么。 | 1000 |
| `self_talk_proposal` | 二场·无人问自语 | 她不会真以为我喜欢吃那个吧。 | 0 |
| `museum` | 二场·长按后 | ……一座博物馆。 | 1500 |
| `not_luan` | 二场 | 我不是。他那句说出口了。我这儿全是没说完的。 | 0 |
| `favorite` | 二场 | 尚之桃。就这一个答案，问几次都是这个。 | 0 |
| `entrusted` | 二场 | 有人把你交给我了。我不能办砸。 | 400 |
| `head_pat` | 三场·摸头 | ……嗯。 | 0 |
| `palm_hold` | 三场·长按手心 | 行了，我知道了。你今晚不加班。我信你一次。 | 0 |
| `talk_mistake` | 三场·松手后 | ……砸成什么样。给我讲讲。 | 800 |
| `asr_fail` | 三场·识别失败 | ……我没听懂。但我想听你说完。你再说一遍。 | 800 |
| `whisper_name` | 收尾 | ……尚之桃。 | 0 |
| `whisper_ask` | 收尾 | 这个我可以念吗。 | 2000 |

固定台词表实体：`demo_yinian_lines.json`（随附）。

**触发对应关系**

| 剧本动作 | 设备上报 | 服务器动作 |
|---|---|---|
| 握住手 / 咔哒 | `open_late` | 直接 TTS |
| 手指划背 / 摸头 / 长按手心 | 对应 key | 直接 TTS（灯光由固件做） |
| 按住说话→松手 | `listen start(mode=manual)` → 音频 → `listen stop` | 流式 ASR，松手出最终文本 → LLM |
| 含糊一句（识别失败） | 空 ASR | 自动落到 `asr_fail` |
| 镜头空等 5 秒后自语 | 固件定时器发 `self_talk_proposal` | 直接 TTS |
| 灯灭一秒半 / 停两秒 | 固件控灯 + 上表延迟 | 台词与灯光对齐 |

## 2. 服务器配置覆盖

新建 `config_overlay_yinian.yaml`，联调时把其中内容合并进 `data/.config.yaml`（保留现有 ark key，不覆盖 ASR/TTS/LLM 的 api_key）。

```yaml
# 以下键覆盖 config.yaml 默认值；其余沿用现有配置
enable_greeting: false                    # 不按不说话
enable_wakeup_words_response_cache: false # 唤醒词缓存话术全部禁用
close_connection_no_voice_time: 600       # 拍摄长停顿不断连
exit_commands: []                         # 演员说「关闭」也不会掐断
wakeup_words: []                          # 防止台词被误判成唤醒
system_error_response: "……等一下，我再说一遍。"
reply_len_constraint: ""                  # 取消全局「2-4句/60-120字」硬约束
prompt_template: demo-yinian-prompt.txt   # 独立极简模板，绕开通用助手规则

selected_module:
  Intent: nointent                        # 不触发音乐/天气/退出等工具
  Memory: nomem                           # 拍摄期禁止每轮抽取沉淀，防止人设漂移

TTS:
  VolcesPlanTTS:
    audio_params:
      speech_rate: -8                     # 略慢、疲惫；改动会使缓存 key 变化
      loudness_rate: -5
    # speaker 保持 ICL_uranus_zh_male_chengshuzongcai_tob，不用任何真人明星音色
    enable_cache: true
    cache_dir: tmp/tts_cache              # 部署必须挂卷，否则重建即丢

ASR:
  VolcesPlanASR:
    idle_timeout: 10.0                    # 4G 抖动宽松一些
    enable_punc: true
    enable_ddc: true

demo:
  asr_empty_fallback_key: asr_fail        # 空识别 → 固定台词
```

`Memory: nomem` 是拍摄期的临时选择。剧本里的记忆锚点（周二 / 第九版 / 栾念 / 提案）写进角色提示词，不依赖运行时记忆；杀青后恢复 `mem_openviking`，再清理 `data/memory/role.yaml` 测试键。

## 3. 角色组与设备绑定

后台 `~/doll-admin` 提供 `/api/role-groups` 与 `/api/resolve`。新角色组随附 `奕念_role_group.json`。

```bash
# 1) 建角色组（名字唯一，重复执行会 400，第二次改用 PUT）
curl -sS -X POST http://127.0.0.1:8787/api/role-groups \
  -H 'Content-Type: application/json' \
  --data-binary @/Users/chenshu/xiaozhi-esp32-server/deliverables/奕念demo服务器优化_20261208/奕念_role_group.json

# 2) 绑定拍摄设备（MAC 换成真机；用 device_id 参数，不是 mac）
curl -sS -X POST http://127.0.0.1:8787/api/devices \
  -H 'Content-Type: application/json' \
  -d '{"mac":"AA:BB:CC:DD:EE:FF","role_group_id":<上一步返回的id>,"notes":"奕念demo拍摄机","status":"bound"}'

# 3) 验证路由：resolved=true 且 name=奕念
curl -sS 'http://127.0.0.1:8787/api/resolve?device_id=AA:BB:CC:DD:EE:FF'

# 4) 确认后台改动已回写服务端降级镜像
cat /Users/chenshu/xiaozhi-esp32-server/main/xiaozhi-server/data/doll_roles.json
```

角色组字段要点：`rag_enabled: false`（不许注入小洛克知识库）、`tts_voice` 与全局 `speaker` 一致、`llm_model: doubao-seed-2.0-mini`。

## 4. 人设提示词硬约束

全文在 `奕念_role_group.json` 的 `system_prompt`，六条不能删：

1. 身份：奕念是「没被展出的展柜」，不是栾念本人；被问是谁只答「一座博物馆」，不解释隐喻。
2. 语言：一次一句、短句、留白、允许「……」；不列点、不加括号动作、不说教。
3. 嘴硬：关心先包装成挑剔；被追问就否认「谁记得。我随便说的。」
4. 记忆锚点只作事实：周二 / 第九版 / 提案 / 「有人把你交给我了」，不主动复述。
5. **提示词中不出现「尚之桃」**：该名字只在收尾固定台词里出现一次，杜绝 LLM 提前说出。
6. 不承认是 AI / 助手 / 小智 / 小益；不模仿任何真实演员的声音、脸、台词。

即兴提问的兜底话术（LLM 用）：「……我没听懂。但我想听你说完。你再说一遍。」

## 5. 四处代码改动

### 5.1 新文件 `core/utils/demo_lines.py`

```python
import asyncio
import json
import os
import uuid

from core.providers.tts.dto.dto import ContentType, SentenceType, TTSMessageDTO

_LINES_PATH = "data/demo_yinian_lines.json"
_cache = {}


def load_lines():
    if not _cache and os.path.exists(_LINES_PATH):
        with open(_LINES_PATH, encoding="utf-8") as f:
            _cache.update(json.load(f).get("lines", {}))
    return _cache


async def play_demo_line(conn, key):
    item = load_lines().get(key)
    if not item or not conn.tts:
        return False
    text = item["text"]
    delay = float(item.get("delay_ms", 0)) / 1000.0
    if delay:
        await asyncio.sleep(delay)
    conn.sentence_id = uuid.uuid4().hex
    conn.tts.store_tts_text(conn.sentence_id, text)
    conn.tts.tts_text_queue.put(TTSMessageDTO(
        sentence_id=conn.sentence_id, sentence_type=SentenceType.FIRST,
        content_type=ContentType.ACTION))
    conn.tts.tts_one_sentence(conn, ContentType.TEXT, content_detail=text)
    conn.tts.tts_text_queue.put(TTSMessageDTO(
        sentence_id=conn.sentence_id, sentence_type=SentenceType.LAST,
        content_type=ContentType.ACTION))
    return True
```

### 5.2 `core/handle/textHandler/listenMessageHandler.py`：在 `[device_call]` 分支前插入

```python
if original_text.startswith("[demo_say]"):
    from core.utils.demo_lines import play_demo_line
    await play_demo_line(conn, original_text[len("[demo_say]"):].strip())
    return
```

### 5.3 `core/providers/asr/base.py`：`handle_voice_stop` 的 `if text_len > 0:` 后补 `else`

```python
else:
    key = conn.config.get("demo", {}).get("asr_empty_fallback_key")
    if key:
        from core.utils.demo_lines import play_demo_line
        asyncio.create_task(play_demo_line(conn, key))
```

### 5.4 `core/connection.py`：把硬编码长度约束改为可配置

原：`_REPLY_LEN_CONSTRAINT = ("【回答长度约束】..." )` 后无条件追加 → 改为：

```python
_REPLY_LEN_CONSTRAINT = self.config.get("reply_len_constraint")
if _REPLY_LEN_CONSTRAINT is None:
    _REPLY_LEN_CONSTRAINT = (
        "【回答长度约束】你是语音交互玩偶，用户通过语音听你说话。\n"
        "每次回复控制在 2-4 句话、约 60-120 字以内，直接说重点；\n"
        "不要展开长故事、不要列清单、不要分段换行、不要使用 Markdown 格式。\n"
        "除非用户明确要求「详细讲/展开说」，否则一律简短口语化回应。"
    )
if _REPLY_LEN_CONSTRAINT:
    self.config["prompt"] = f"{self.config.get('prompt', '')}\n\n{_REPLY_LEN_CONSTRAINT}"
```

精确改动前后对照见附录。

## 6. 缓存预热与验收

```bash
cd /Users/chenshu/xiaozhi-esp32-server/main/xiaozhi-server
./.venv/bin/python - <<'PY'
import asyncio, json
from config.config_loader import load_config
from core.providers.tts.volces_plan_tts import VolcesPlanTTS

async def main():
    cfg = await load_config()
    name = cfg["selected_module"]["TTS"]
    tts = VolcesPlanTTS(cfg["TTS"][name], delete_audio_file=False)
    lines = json.load(open("data/demo_yinian_lines.json", encoding="utf-8"))["lines"]
    for key, item in lines.items():
        await tts.text_to_speak(item["text"], None)
        print("warmed", key)

asyncio.run(main())
PY
```

首次逐句合成写入 `tmp/tts_cache`；拍摄前跑一遍，现场零云端 TTS 合成延迟。拍摄当天不要临时改 `speech_rate` / `loudness_rate` / `speaker`，否则缓存 key 变化，预热作废。

验收顺序：

1. 文本通道（免真机）：hello → `listen detect text` 发 `[demo_say]tuesday` → 收到 tts 帧且文本逐字一致、延迟符合上表。
2. 空 ASR：发一段静音或含糊音频 → 收到 `asr_fail` 台词，不是沉默。
3. 即兴提问：发「我今天搞砸了」以外的句子 → 收到符合人设的一句短答，无问候、无工具调用、无「小智/小益」。
4. 真机 4G：连跑三场，检查 `server.log` 无 ASR 超时（45000081）与断连。
5. 收尾：确认 18 句里「尚之桃」只在 `favorite` / `whisper_name` 两次固定台词中出现，LLM 路径一次都没有。

## 7. 落地清单

- [ ] 合并 `config_overlay_yinian.yaml` 到 `data/.config.yaml`（先备份）
- [ ] 复制 `demo-yinian-prompt.txt` 到服务端根目录
- [ ] 复制 `demo_yinian_lines.json` 到 `data/`
- [ ] POST 角色组 + 绑定设备 MAC + `/api/resolve` 验证
- [ ] 落 4 处代码改动（新模块 + 2 处插入 + 1 处可配置化）
- [ ] TTS 缓存预热 18 句
- [ ] 文本通道联调 → 真机 4G 联调
- [ ] 拍摄后恢复 `Memory: mem_openviking`，清理测试 MAC 与 `role.yaml` 测试键
