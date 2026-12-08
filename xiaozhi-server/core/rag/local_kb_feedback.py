"""本地知识库反馈沉淀（Phase D · 数据飞轮闭环）

核心约束（用户 2026-08-24 确立）：端侧链路必过本地服务器 → 数据必须在本地有存档。
本模块让「本地知识库随用随厚」在 RAG 维度也闭环：

  - 每轮对话后，用本地 LLM 从 (user, assistant) 抽取**事实性知识**
    （角色世界观/设定/性格、用户稳定偏好），排除 PII/闲聊/重复。
  - 追加进本地文件 feedback_facts.json（与 local_rag 的向量索引同目录），
    带来源/置信度/时间戳。
  - 该文件被 local_rag.persona_prime（全文注入）与 build_collection（逐问检索）
    读取，使新事实立即进入角色知识库。

设计要点：
  - **完全独立于 OpenViking 云端**。即使云端未启用/未装 SDK，本地飞轮照样转。
  - **绝不触碰私密块**：feedback 落在「共享角色知识库」命名空间，与 account.yaml
    （PII 真源）物理隔离。抽取 prompt 已强制排除 PII。
  - 任何异常都不影响主对话链路（调用方 try/except 包裹）。
"""
import os
import json
import time

from config.config_loader import get_project_dir

# ---- 可调参数 ----
_CONF_THRESHOLD = 0.6          # 置信度低于此值不沉淀
_MAX_PER_TURN = 3              # 单轮最多追加条数
_FEEDBACK_FILENAME = "feedback_facts.json"


def _feedback_path(role_name: str) -> str:
    # 与 local_rag._collection_dir 同目录：data/rag_index/role_{role}/feedback_facts.json
    persist = "data/rag_index"
    return os.path.join(get_project_dir(), persist, f"role_{role_name}", _FEEDBACK_FILENAME)


def load_feedback_facts(role_name: str) -> list:
    """读取已沉淀的事实列表（空则返回 []）。"""
    p = _feedback_path(role_name)
    if not os.path.exists(p):
        return []
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def append_facts(role_name: str, facts: list) -> int:
    """去重后追加 facts。返回实际新增条数。"""
    if not facts:
        return 0
    p = _feedback_path(role_name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    existing = load_feedback_facts(role_name)
    exist_texts = {e.get("text", "").strip() for e in existing if isinstance(e, dict)}

    added = 0
    for fct in facts:
        t = (fct.get("text") or "").strip()
        if not t:
            continue
        # 去重：完全相同，或已是某条现有事实的子串/超串
        if t in exist_texts:
            continue
        if any(t in e or e in t for e in exist_texts):
            continue
        existing.append({
            "text": t,
            "confidence": round(float(fct.get("confidence", 1.0) or 0.0), 2),
            "source": "dialogue",
            "ts": int(time.time()),
        })
        exist_texts.add(t)
        added += 1
    if added == 0:
        return 0
    with open(p, "w", encoding="utf-8") as f:
        json.dump(existing, f, ensure_ascii=False, indent=2)
    return added


# ---------------------------------------------------------------------------
# LLM 抽取
# ---------------------------------------------------------------------------
_EXTRACT_PROMPT = """你是一个角色知识库萃取器。下面是一段角色「{role}」与用户的对话。
请从中抽取**值得沉淀进长期角色知识库的事实性知识**，让角色在未来对话中更连贯、更个性化。

只抽取以下类别：
1. 角色世界观/设定/性格的新事实（能力、喜好、背景故事、口头禅等）。
2. 用户的稳定偏好或特征（如"用户喜欢探险""用户怕黑""用户常问魔法问题"）。
注意：用户稳定偏好可抽取，但**严禁**抽取任何 PII（真实姓名、电话、住址、学校、家庭成员姓名等具体身份信息）。

严禁抽取：
- 闲聊、客套话、临时话题（如"今天天气真好"）。
- 已在通用设定中显然已知的内容。
- 任何个人隐私（PII）。
- 模糊、无信息量或无法验证的陈述。

输出严格的 JSON 数组，每个元素：{{"text": "一条事实性知识陈述（简洁，≤40字）", "confidence": 0.0~1.0}}
若无可抽取内容，输出 []。不要任何解释或额外文字。

对话：
用户：{user}
角色：{assistant}
"""


def _parse_facts(raw: str) -> list:
    if not raw:
        return []
    s = raw.strip()
    # 处理 ```json ... ``` 包裹
    if "```json" in s:
        s = s[s.find("```json") + 7:]
        s = s[: s.find("```")] if "```" in s else s
    elif "```" in s:
        s = s[s.find("```") + 3:]
        s = s[: s.find("```")] if "```" in s else s
    try:
        obj = json.loads(s)
    except Exception:
        return []
    if not isinstance(obj, list):
        return []
    out = []
    for item in obj:
        if isinstance(item, dict) and (item.get("text") or "").strip():
            out.append(item)
    return out


def extract_facts(llm, role_name: str, user_text: str, assistant_text: str) -> list:
    """调本地 LLM 抽取事实性知识，返回原始 fact 列表（含 confidence）。"""
    prompt = _EXTRACT_PROMPT.format(
        role=role_name, user=(user_text or ""), assistant=(assistant_text or "")
    )
    try:
        raw = llm.response_no_stream(prompt, "", max_tokens=800, temperature=0.2)
    except Exception:
        return []
    return _parse_facts(raw)


def extract_and_append(llm, role_name: str, user_text: str, assistant_text: str,
                       enabled: bool = True) -> int:
    """端到端：抽取 → 置信度过滤 → 去重追加 → 返回新增条数。"""
    if not enabled or not role_name:
        return 0
    if not (user_text and assistant_text):
        return 0
    facts = extract_facts(llm, role_name, user_text, assistant_text)
    facts = [f for f in facts if (float(f.get("confidence", 0) or 0)) >= _CONF_THRESHOLD]
    facts = facts[:_MAX_PER_TURN]
    return append_facts(role_name, facts)
