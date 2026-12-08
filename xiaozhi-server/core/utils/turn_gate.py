"""轻量语义判停：判断 ASR 累积文本是否像一轮完整发言。

只做保守判断：不确定时返回 False，交给 3 秒兜底，避免抢答。
"""
import re

# 句尾出现这些词时，通常说明用户还没说完
HANG_TAIL = (
    "然后", "还有", "因为", "但是", "就是", "那个", "这个", "我觉得",
    "先算", "等于", "加", "减", "乘", "除", "和", "跟", "把", "被", "让",
    "如果", "虽然", "而且", "或者", "所以", "今天", "明天", "昨天",
    "很", "非常", "特别", "牢牢", "地", "得", "的",
    "会", "有", "想", "想要", "为了",
    "你今天", "我今天", "他今天", "她今天",
)

# 中文/英文句末标点
TERMINAL = ("。", "！", "？", "!", "?", "；", ";")
TRAILING = "，,、；;：:"


def _core(text: str) -> str:
    return re.sub(r"[\s，。！？、,.!?；;：:]+", "", text or "")


def is_complete_turn(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    t = t.rstrip('”"’\'）)】]')

    # 逗号/顿号/分号结尾：明显未说完
    if t.endswith(TRAILING):
        return False

    # 悬挂词结尾：继续等（先去掉句末标点再判断，例如“我牢牢。”）
    stripped = t.rstrip("。！？!?；;")
    if any(stripped.endswith(word) for word in HANG_TAIL):
        return False
    if re.search(r"(为什么|怎么|如果|因为|能不能|可不可以)$", stripped):
        return False

    if len(_core(t)) >= 5 and (
        t.endswith(("？", "?"))
        or re.search(r"(吗|呢|多少|好不好|对不对)$", t)
    ):
        return True

    # 算式：没说结果就继续等；说了“等于/结果”则视为完整
    if re.search(r"[+\-×÷*/=]", t):
        if re.search(r"(等于|多少|几|结果|答案)", t):
            return True
        return False

    # 已给出算式结果，视为完整
    if re.search(r"(等于|结果|答案)\s*[是:]?\s*\d", t):
        return True

    # 太短的片段（“森林里。”“小事。”）不可靠
    if len(_core(t)) < 5:
        return False

    # ASR text length alone is not evidence of a completed thought.
    return t.endswith(TERMINAL)


def should_end_turn(text: str, silence_ms: int, fallback_ms: int = 3000):
    """返回 (是否结束本轮, 原因)。

    保守策略：语义完整才立即结束；不完整时一直等到 silence_ms 达到
    fallback_ms（默认 3 秒）再强制结束，避免句中停顿被误判为说完。
    """
    semantic = is_complete_turn(text)
    if semantic:
        return True, "semantic"
    if silence_ms >= max(1, fallback_ms):
        return True, "fallback"
    return False, "waiting"
