"""Markdown 感知分块（零依赖）。

策略：
1. 按标题（# ~ ######）切分章节，标题作为块的语义前缀保留。
2. 单章节超过 chunk_size 时，按中文/英文标点递归断句，带 overlap 避免切坏语义。
"""
import os
import re

DEFAULT_CHUNK_SIZE = 500
DEFAULT_OVERLAP = 80

_PUNCT = set("。！？；!?;\n…\u2026")


def _split_by_punctuation(text: str, size: int, overlap: int):
    text = text.strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]
    chunks = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + size, n)
        if end < n:
            cut = end
            while cut > start and text[cut - 1] not in _PUNCT:
                cut -= 1
            if cut == start:  # 整段无标点，硬切
                cut = end
            end = cut
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break
        start = max(start + 1, end - overlap)
    return chunks


def chunk_markdown(text: str, chunk_size: int = DEFAULT_CHUNK_SIZE, overlap: int = DEFAULT_OVERLAP):
    lines = text.split("\n")
    sections = []
    current_heading = ""
    buf = []
    for line in lines:
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            if buf:
                sections.append((current_heading, "\n".join(buf).strip()))
                buf = []
            current_heading = m.group(2).strip()
        else:
            buf.append(line)
    if buf:
        sections.append((current_heading, "\n".join(buf).strip()))

    out = []
    for heading, body in sections:
        if not body:
            continue
        if len(body) <= chunk_size:
            out.append((heading, body))
        else:
            for sub in _split_by_punctuation(body, chunk_size, overlap):
                out.append((heading, sub))

    result = []
    for heading, body in out:
        result.append(f"【{heading}】\n{body}" if heading else body)
    return result


def chunk_file(path: str, chunk_size: int = DEFAULT_CHUNK_SIZE, overlap: int = DEFAULT_OVERLAP):
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    return chunk_markdown(text, chunk_size, overlap)


def chunk_knowledge_dir(knowledge_dir: str, chunk_size: int = DEFAULT_CHUNK_SIZE, overlap: int = DEFAULT_OVERLAP):
    """遍历目录下所有 .md，返回 [(source_file, idx, text), ...]"""
    results = []
    for root, _, files in os.walk(knowledge_dir):
        for fn in sorted(files):
            if fn.lower().endswith(".md"):
                fp = os.path.join(root, fn)
                for i, c in enumerate(chunk_file(fp, chunk_size, overlap)):
                    results.append((fn, i, c))
    return results
