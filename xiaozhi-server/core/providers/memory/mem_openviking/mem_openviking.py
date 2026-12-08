"""
记忆 Provider —— 云端 OpenViking Context（Memory）+ 本地兜底
==========================================================

混合后端，本地优先、云端增强（与 rag_openviking 同一设计哲学）：

  实体关系：  Role 1 ── N ── Account 1 ── 1 ── Device(MAC)
  - 账户私密块(account:{MAC})：PII / 交谈人信息
        → **永远只存本地 YAML**，绝不上云（隐私红线）。
  - 角色块(role:{role_id})：与角色相关的世界观/互动/话题
        → 本地 YAML 始终更新（缓存 + 回退）；
        → 云端 enabled 且具备 api_key 时，额外写入 OpenViking Memory，
          实现跨账户/跨设备统一角色记忆库（这正是 OpenViking 的强项）。

云端 SDK(openviking)未安装 / 未配置 key / 网络异常 → 自动回退本地，
绝不破坏 MVP 链路。PII 分类复用 mem_layered 的规则分类器（self-contained）。

接口对齐 mem_layered：
  MemoryProvider(config, summary_memory)
  init_memory(role_id, llm, summary_memory, save_to_file, account_id, **kwargs)
  async save_memory(msgs, session_id) -> role_memory
  async query_memory(query) -> str
"""

from ..base import MemoryProviderBase, logger
import time
import json
import os
import re
import threading
import yaml
from config.config_loader import get_project_dir

TAG = __name__


# ---------------------------------------------------------------------------
# 复用 mem_layered 的总结 prompt 与 JSON 抽取（self-contained，去 opuslib_next 依赖）
# ---------------------------------------------------------------------------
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


# PII 强信号：命中即归私密块
PII_PATTERNS = [
    re.compile(r"1[3-9]\d{9}"),
    re.compile(r"\d{15,18}[Xx]?"),
    re.compile(r"(我叫|我是|称呼我|我的名字[是为]|朋友们?叫我)[：: ]?\S{1,8}"),
    re.compile(r"\d{1,3}\s*岁"),
    re.compile(r"(我在|就读于|上?[中小学幼稚园幼儿园]|学校[是叫为]|xx[小学初中高中])[：: ]?\S{2,16}"),
    re.compile(r"(家住|家庭住址|地址[是叫为]|住在)[：: ]?\S{2,24}"),
    re.compile(r"(爸爸|妈妈|爷爷|奶奶|外公|外婆|弟弟|妹妹|哥哥|姐姐)[叫是]?\S{1,8}"),
    re.compile(r"(\d{1,3}(?:[-\s]?\d{4}){2,3})"),
]

ROLE_HINTS = [
    "洛克", "王国", "宠物", "精灵", "魔法", "冒险", "游戏", "动画", "卡通",
    "喜欢", "最爱", "想学", "想知道", "为什么", "怎么", "知识", "故事", "儿歌",
    "角色", "人设", "性格", "台词", "配音", "互动",
]


def classify_segment(text: str) -> str:
    if any(p.search(text) for p in PII_PATTERNS):
        return "private"
    hits = sum(1 for h in ROLE_HINTS if h in text)
    if hits >= 1:
        return "role"
    return "role"


def _split_summary(summary_str: str):
    private_parts, role_parts = [], []
    try:
        obj = json.loads(summary_str)
        if isinstance(obj.get("时空档案"), dict):
            ig = obj["时空档案"].get("身份图谱", {})
            if ig:
                private_parts.append("【身份】" + json.dumps(ig, ensure_ascii=False))
        if obj.get("高光语录"):
            private_parts.append("【原话】" + json.dumps(obj["高光语录"], ensure_ascii=False))
        for k in ("记忆立方", "关系网络", "待响应"):
            if obj.get(k):
                role_parts.append(f"【{k}】" + json.dumps(obj[k], ensure_ascii=False))
    except Exception:
        for seg in re.split(r"[\n;；]", summary_str):
            seg = seg.strip()
            if not seg:
                continue
            (private_parts if classify_segment(seg) == "private" else role_parts).append(seg)

    private_str = "\n".join(private_parts).strip()
    role_str = "\n".join(role_parts).strip()

    # 安全网：角色块若残留 PII，强制移入私密块
    if role_str:
        kept = []
        for line in role_str.split("\n"):
            if any(p.search(line) for p in PII_PATTERNS):
                private_str = (private_str + "\n" + line).strip()
            else:
                kept.append(line)
        role_str = "\n".join(kept).strip()
    return private_str, role_str


def _merge(prev: str, new: str, cap: int = 1500) -> str:
    if not prev:
        return new
    if not new:
        return prev
    combined = (prev + "\n" + new).strip()
    if len(combined) > cap:
        combined = combined[-cap:]
    return combined


# ---------------------------------------------------------------------------
# 云端接入统一走 core.utils.openviking_client（封装了 SDK 的事件循环怪癖与
# search 返回结构差异；见该模块 docstring 的实测结论）。
# 本模块不在 import 阶段导入 openviking，未装 SDK 时不影响服务启动。
# ---------------------------------------------------------------------------
from core.utils.openviking_client import (  # noqa: E402
    acquire_async_client,
    extract_search_texts,
    release_client,
)


class MemoryProvider(MemoryProviderBase):
    def __init__(self, config, summary_memory):
        super().__init__(config)
        self.account_id = None
        self.role_id = None
        self.save_to_file = True
        self._lock = threading.Lock()
        proj = get_project_dir()
        # 本地双重命名空间 YAML（缓存 + 回退，私密块唯一真源）
        self._account_path = os.path.join(proj, "data", "memory", "account.yaml")
        self._role_path = os.path.join(proj, "data", "memory", "role.yaml")
        self.account_memory = ""
        self.role_memory = ""
        # 云端开关（懒加载，import 阶段不触碰 SDK）
        self._cloud_cfg = None
        self._cloud_ready = False

    # ------------------------------------------------------------------
    def _ensure_cloud(self):
        """惰性判定云端是否可用；仅判定一次，避免每次 save/query 重复 IO。"""
        if self._cloud_cfg is not None:
            return self._cloud_ready
        from core.utils.openviking_config import get_openviking_config, is_cloud_enabled

        cfg = get_openviking_config()
        self._cloud_cfg = cfg
        self._cloud_ready = is_cloud_enabled(cfg)
        if self._cloud_ready:
            logger.bind(tag=TAG).info("OpenViking 记忆云端已启用")
        return self._cloud_ready

    def init_memory(
        self, role_id, llm, summary_memory=None, save_to_file=True,
        account_id=None, **kwargs
    ):
        super().init_memory(role_id, llm, **kwargs)
        self.role_id = role_id
        # account_id = 设备 MAC（账户），必须与 role_id（角色名）严格区分。
        # 缺失时置 None：宁可本次不持久化私密块，也绝不回退到共享的 role_id，
        # 否则不同设备的 PII 会写进同一 YAML key（跨设备记忆混桶）。
        # 正常链路由 connection.py 传入 account_id=self.device_id（真实 MAC）。
        self.account_id = account_id or None
        if not self.account_id:
            logger.bind(tag=TAG).warning(
                "account_id 缺失(设备未上报 MAC)，私密块将不落盘以防跨设备泄漏；"
                "角色块仍按 role_id 共享保存。"
            )
        self.save_to_file = save_to_file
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

                # 本地：私密块 + 角色块落盘（缓存 + 回退）
                with self._lock:
                    self.role_memory = _merge(self.role_memory, role_str)
                    self._save_ns(self._role_path, self.role_id, self.role_memory)
                    if self.account_id:
                        # 私密块按 account_id(真实MAC) 分桶，确保设备隔离
                        self.account_memory = _merge(self.account_memory, private_str)
                        self._save_ns(self._account_path, self.account_id, self.account_memory)
                    elif private_str:
                        logger.bind(tag=TAG).warning(
                            "account_id 缺失，跳过私密块落盘（防跨设备泄漏）"
                        )

                # 云端：仅角色块上云（私密块永不外传）
                if self._ensure_cloud():
                    try:
                        await self._cloud_save_role(role_str)
                    except Exception as e:
                        logger.bind(tag=TAG).warning(f"云端角色记忆写入失败，保留本地: {e}")

                logger.bind(tag=TAG).info(
                    f"记忆保存成功 - 账户:{self.account_id}(私密{len(private_str)}字) "
                    f"角色:{self.role_id}(角色{len(role_str)}字)"
                    + (" [云端:已同步角色块]" if self._cloud_ready else "")
                )
            except Exception as e:
                logger.bind(tag=TAG).error(f"保存记忆失败: {e}")
        else:
            summary_id = session_id if session_id else self.role_id
            from config.manage_api_client import generate_and_save_chat_summary
            await generate_and_save_chat_summary(summary_id)
        return self.role_memory

    async def _cloud_save_role(self, role_str: str):
        """把角色块写入 OpenViking Context（跨账户共享角色库）。

        真实 SDK 调用链：create_session → add_message → commit_session。
        agent_id 在 acquire_async_client 构造时即设定（客户端级身份），此处不再传。

        本方法在 save_memory 的守护线程临时 loop 上被 await，因此用
        ephemeral=True：每次新建独立 AsyncHTTPClient 并在 finally 关闭，
        绝不把临时 loop 的客户端塞进按 loop 缓存。
        任意一步异常由调用方（save_memory 的 try/except）回退本地。
        """
        if not role_str.strip():
            return
        cfg = self._cloud_cfg
        client, created = await acquire_async_client(cfg, ephemeral=True)
        try:
            session_id = f"role-{self.role_id}"
            try:
                await client.create_session(session_id=session_id)
            except Exception:
                pass  # 会话已存在则忽略
            await client.add_message(session_id=session_id, role="user", content=role_str)
            await client.commit_session(session_id=session_id)
        finally:
            await release_client(client, created)

    # ------------------------------------------------------------------
    async def query_memory(self, query: str) -> str:
        parts = []
        if self.account_memory:
            parts.append("[私密记忆·本设备]\n" + self.account_memory)
        if self.role_memory:
            parts.append("[角色记忆·本地]\n" + self.role_memory)

        # 云端：补充召回 OpenViking 中的角色记忆
        if self._ensure_cloud():
            try:
                cloud_role = await self._cloud_query_role(query)
                if cloud_role:
                    parts.append("[角色记忆·云端]\n" + cloud_role)
            except Exception as e:
                logger.bind(tag=TAG).warning(f"云端角色记忆召回失败，保留本地: {e}")
        return "\n".join(parts)

    async def _cloud_query_role(self, query: str) -> str:
        """从 OpenViking Context 召回角色记忆。

        本方法经 run_coroutine_threadsafe 投到主 loop 上被 await，因此用
        ephemeral=False：按主 loop 缓存复用同一 AsyncHTTPClient（开销最低）。
        """
        cfg = self._cloud_cfg
        client, created = await acquire_async_client(cfg, ephemeral=False)
        try:
            session_id = f"role-{self.role_id}"
            hits = await client.search(
                query=query, session_id=session_id,
                limit=cfg.get("memory_top_k", 5),
            )
        except Exception:
            return ""
        finally:
            await release_client(client, created)
        texts = extract_search_texts(hits)
        return "\n".join(texts[: cfg.get("memory_top_k", 5)]).strip()
