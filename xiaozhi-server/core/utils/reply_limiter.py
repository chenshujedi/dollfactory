"""回复长度硬上限：对 LLM 流式输出按字符数与句数做截断。

设计要点：
- 边到边发（不攒整段），避免增加首音延迟；
- 达到上限的那一小段补一个句号，保证 TTS 能立即切句播报；
- 只统计有效字符（中英文、数字），标点与空白不计入长度。
"""

TERMINALS = "。！？.!?；;\n"
IGNORED = set(
    " \t\r\n，。！？、,.!?；;：:\"'“”‘’（）()【】[]—…·《》<>"
)


class ReplyLimiter:
    def __init__(self, max_chars=60, max_sentences=2):
        self.max_chars = max(1, int(max_chars))
        self.max_sentences = max(1, int(max_sentences))
        self.chars = 0
        self.sentences = 0
        self.truncated = False
        self.reported = False
        self._spoken = []

    @classmethod
    def from_config(cls, config):
        cfg = (config or {}).get("reply_limit") or {}
        if not cfg.get("enabled", False):
            return None
        return cls(cfg.get("max_chars", 60), cfg.get("max_sentences", 2))

    def feed(self, text):
        """喂入一个流式片段，返回本轮允许播报的文本片段（可能为空）。"""
        if self.truncated or not text:
            return []
        buf = []
        for ch in text:
            if ch in TERMINALS:
                buf.append(ch)
                self.sentences += 1
                if self.sentences >= self.max_sentences:
                    self.truncated = True
                    break
                continue
            if ch in IGNORED:
                buf.append(ch)
                continue
            if self.chars >= self.max_chars:
                self.truncated = True
                break
            self.chars += 1
            buf.append(ch)
            if self.chars >= self.max_chars:
                # 刚好达到上限：立即收口，保证本段带上句号及时开播
                self.truncated = True
                break
        out = "".join(buf)
        if not out:
            return []
        if self.truncated and out[-1] not in TERMINALS:
            out = out.rstrip("，,、：:；; ") + "。"
            self.sentences += 1
        self._spoken.append(out)
        return [out]

    def spoken_text(self):
        return "".join(self._spoken)
