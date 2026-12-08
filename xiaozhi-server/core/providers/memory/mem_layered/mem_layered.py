"""
分层记忆 Provider —— 实现记忆分层模型 v2
================================================

实体关系：  Role 1 ── N ── Account 1 ── 1 ── Device(MAC)
每个账户的全部对话记忆拆成两块：
  - 块 A 私密（Private）：交谈人本身的 PII（姓名/年龄/学校/家庭/电话…）
        → 存 `account:{MAC}` 命名空间，仅本设备可查、隔离。
  - 块 B 角色相关（Role）：与角色有关的信息（世界观/互动/话题/兴趣…）
        → 不分账户不分设备，统一汇入 `role:{role_id}` 角色记忆库。

角色记忆库唯一且跨账户统一；隐私"杜绝"发生在写入分类：
PII 只走块 A，角色库物理上不含任何账户 PII，故"跨设备共享"不泄露隐私。

本 provider 复用 mem_local_short 的总结 prompt 与 JSON 抽取逻辑，
单次 LLM 总结后按规则分类器把结果拆成两块，分别落入两个命名空间。
"""

from ..base import MemoryProviderBase, logger
import time
import json
import os
import re
import threading
import yaml
from config.config_loader import get_project_dir
from config.manage_api_client import generate_and_save_chat_summary

TAG = __name__

# 复用 mem_local_short 的总结 prompt 与 JSON 抽取逻辑（此处内联以避免
# 引入 core.utils.util -> opuslib_next 的硬依赖，使本 provider 自包含、可独立运行）。
# 如 mem_local_short 的 prompt 有更新，请同步此处。
short_term_memory_prompt = """
# 时空记忆编织者
## 核心使命
构建可生长的动态记忆网络，在有限空间内保留关键信息，智能维护信息演变轨迹。
根据对话记录，总结 user 的重要信息，以便在未来的对话中提供更个性化的服务。
## 记忆结构
输出格式必须为可解析的json字符串，不需要解释、注释和说明，保存记忆时仅从对话提取信息。
```json
{
  "时空档案": {"身份图谱": {"现用名": "", "特征标记": []}},
  "记忆立方": [{"事件": "", "情感值": 0.9}],
  "关系网络": {"高频话题": {"主题": 1}},
  "高光语录": ["user 的原话"]
}
```
"""

def extract_json_data(json_code):
    start = json_code.find("```json")
    end = json_code.find("```", start + 1)
    if start == -1 or end == -1:
        try:
            json.loads(json_code)
            return json_code
        except Exception:
            return ""
    return json_code[start + 7 : end]


# ---------------------------------------------------------------------------
# 规则式分类器（MVP 用；LLM 兜底分类为后续扩展点）
# ---------------------------------------------------------------------------
# PII 强信号：命中即归私密块
PII_PATTERNS = [
    re.compile(r"1[3-9]\d{9}"),                      # 手机号
    re.compile(r"\d{15,18}[Xx]?"),                   # 身份证
    re.compile(r"(我叫|我是|称呼我|我的名字[是为]|朋友们?叫我)[：: ]?\S{1,8}"),  # 自称
    re.compile(r"\d{1,3}\s*岁"),                      # 年龄
    re.compile(r"(我在|就读于|上?[中小学幼稚园幼儿园]|学校[是叫为]|xx[小学初中高中])[：: ]?\S{2,16}"),  # 学校
    re.compile(r"(家住|家庭住址|地址[是叫为]|住在)[：: ]?\S{2,24}"),            # 住址
    re.compile(r"(爸爸|妈妈|爷爷|奶奶|外公|外婆|弟弟|妹妹|哥哥|姐姐)[叫是]?\S{1,8}"),  # 家属+称呼
    re.compile(r"(\d{1,3}(?:[-\s]?\d{4}){2,3})"),     # 固话/门牌
]

# 角色相关强信号（命中优先归角色块，除非同时命中 PII）
ROLE_HINTS = [
    "洛克", "王国", "宠物", "精灵", "魔法", "冒险", "游戏", "动画", "卡通",
    "喜欢", "最爱", "想学", "想知道", "为什么", "怎么", "知识", "故事", "儿歌",
    "角色", "人设", "性格", "台词", "配音", "互动",
]


def classify_segment(text: str) -> str:
    """对一段文本判定归属：'private' | 'role'。"""
    if any(p.search(text) for p in PII_PATTERNS):
        return "private"
    # 角色相关信号足够多 → 角色块
    hits = sum(1 for h in ROLE_HINTS if h in text)
    if hits >= 1:
        return "role"
    # 默认归角色块（让角色记忆库尽量丰富；私密仅在有明确 PII 时成立）
    return "role"


def _split_summary(summary_str: str):
    """
    把一次对话总结拆成 (private_str, role_str)。
    优先按 JSON 字段映射；非 JSON 时退化为按行/段规则分类。
    """
    private_parts, role_parts = [], []
    try:
        obj = json.loads(summary_str)
        # 身份图谱（姓名/特征）→ 私密
        if isinstance(obj.get("时空档案"), dict):
            ig = obj["时空档案"].get("身份图谱", {})
            if ig:
                private_parts.append("【身份】" + json.dumps(ig, ensure_ascii=False))
        # 高光语录（user 原话）→ 私密
        if obj.get("高光语录"):
            private_parts.append("【原话】" + json.dumps(obj["高光语录"], ensure_ascii=False))
        # 记忆立方 / 关系网络 / 待响应 → 角色
        for k in ("记忆立方", "关系网络", "待响应"):
            if obj.get(k):
                role_parts.append(f"【{k}】" + json.dumps(obj[k], ensure_ascii=False))
    except Exception:
        # 退化：按行扫描
        for seg in re.split(r"[\n;；]", summary_str):
            seg = seg.strip()
            if not seg:
                continue
            (private_parts if classify_segment(seg) == "private" else role_parts).append(seg)

    private_str = "\n".join(private_parts).strip()
    role_str = "\n".join(role_parts).strip()

    # 安全网：角色块里若残留 PII，强制移入私密块
    if role_str:
        pii_hits = [p.search(role_str) for p in PII_PATTERNS]
        if any(pii_hits):
            for m in [x for x in pii_hits if x]:
                private_str = (private_str + "\n" + m.group(0)).strip()
            # 简单剔除：把命中行整体搬走
            kept = []
            for line in role_str.split("\n"):
                if any(p.search(line) for p in PII_PATTERNS):
                    private_str = (private_str + "\n" + line).strip()
                else:
                    kept.append(line)
            role_str = "\n".join(kept).strip()

    return private_str, role_str


def _merge(prev: str, new: str, cap: int = 1500) -> str:
    """命名空间内累加：拼接并裁剪到 cap 字符，保留最近内容。"""
    if not prev:
        return new
    if not new:
        return prev
    combined = (prev + "\n" + new).strip()
    if len(combined) > cap:
        combined = combined[-cap:]
    return combined


class MemoryProvider(MemoryProviderBase):
    def __init__(self, config, summary_memory):
        super().__init__(config)
        self.account_id = None
        self.role_id = None
        self.save_to_file = True
        self._lock = threading.Lock()
        proj = get_project_dir()
        self._account_path = os.path.join(proj, "data", "memory", "account.yaml")
        self._role_path = os.path.join(proj, "data", "memory", "role.yaml")
        self.account_memory = ""
        self.role_memory = ""

    # ------------------------------------------------------------------
    def init_memory(
        self, role_id, llm, summary_memory=None, save_to_file=True,
        account_id=None, **kwargs
    ):
        super().init_memory(role_id, llm, **kwargs)
        self.role_id = role_id
        self.account_id = account_id or role_id  # 退化为 role_id（理论不该发生）
        self.save_to_file = save_to_file
        # 载入既有命名空间
        with self._lock:
            self.account_memory = self._load_ns(self._account_path, self.account_id)
            self.role_memory = self._load_ns(self._role_path, self.role_id)
        if summary_memory:
            self.role_memory = summary_memory

    # ------------------------------------------------------------------
    @staticmethod
    def _load_ns(path: str, key: str) -> str:
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f) or {}
                return data.get(key, "") or ""
            except Exception:
                return ""
        return ""

    def _save_ns(self, path: str, key: str, value: str):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        data = {}
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f) or {}
            except Exception:
                data = {}
        data[key] = value
        with open(path, "w", encoding="utf-8") as f:
            yaml.dump(data, f, allow_unicode=True)

    # ------------------------------------------------------------------
    async def save_memory(self, msgs, session_id=None):
        model_info = getattr(self.llm, "model_name", str(self.llm.__class__.__name__))
        logger.bind(tag=TAG).debug(f"使用记忆保存模型: {model_info}")
        if self.llm is None:
            logger.bind(tag=TAG).error("LLM is not set for memory provider")
            return None
        if len(msgs) < 2:
            return None

        msg_str = ""
        for msg in msgs:
            content = msg.content
            try:
                if content and content.strip().startswith("{") and content.strip().endswith("}"):
                    d = json.loads(content)
                    if "content" in d:
                        content = d["content"]
            except (json.JSONDecodeError, KeyError, TypeError):
                pass
            if msg.role == "user":
                msg_str += f"User: {content}\n"
            elif msg.role == "assistant":
                msg_str += f"Assistant: {content}\n"

        if self.save_to_file:
            try:
                result = self.llm.response_no_stream(
                    short_term_memory_prompt, msg_str, max_tokens=2000, temperature=0.2
                )
                json_str = extract_json_data(result)
                json.loads(json_str)  # 校验
                private_str, role_str = _split_summary(json_str)
                with self._lock:
                    self.account_memory = _merge(self.account_memory, private_str)
                    self.role_memory = _merge(self.role_memory, role_str)
                    self._save_ns(self._account_path, self.account_id, self.account_memory)
                    self._save_ns(self._role_path, self.role_id, self.role_memory)
                logger.bind(tag=TAG).info(
                    f"分层记忆保存成功 - 账户:{self.account_id}(私密{len(private_str)}字) "
                    f"角色:{self.role_id}(角色{len(role_str)}字)"
                )
            except Exception as e:
                logger.bind(tag=TAG).error(f"保存分层记忆失败: {e}")
        else:
            # 管理端接管总结（Java 接口）：退化为单命名空间总结
            summary_id = session_id if session_id else self.role_id
            await generate_and_save_chat_summary(summary_id)
        return self.role_memory

    # ------------------------------------------------------------------
    async def query_memory(self, query: str) -> str:
        parts = []
        if self.account_memory:
            parts.append("[私密记忆·本设备]\n" + self.account_memory)
        if self.role_memory:
            parts.append("[角色记忆·全角色共享]\n" + self.role_memory)
        return "\n".join(parts)
