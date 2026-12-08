"""玩偶AI 用量埋点采集（数据飞轮燃料）。

每轮对话结束后由 connection.chat() 调用 record_turn()，把本轮的
模型 / 路由 / RAG / 记忆 / 估算 token 与成本 以 JSONL 追加写入
data/usage/usage_log.jsonl。纯本地、零依赖、零外部网络，仅用于后续
计算 local_confidence（本地可答置信度）与成本趋势。

环境变量：
  USAGE_TELEMETRY=0  关闭采集（默认开启）。

注意：token / 成本均为"粗略估算"（中文约 1.6 字符/token + 近似单价），
仅用于趋势分析，不代表方舟实际账单。精确账单以方舟计量为准。
"""
import os
import json
import time
import threading

# 项目根：core/utils -> up 3 = xiaozhi-server
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_USAGE_DIR = os.path.join(_PROJECT_ROOT, "data", "usage")
_LOG_PATH = os.path.join(_USAGE_DIR, "usage_log.jsonl")

_lock = threading.Lock()

# 估算单价（人民币），均为"粗略近似值"，仅用于趋势。
_RATE = {
    "llm_in_yuan_per_token": 0.0000003,   # ~0.3 元/百万 token
    "llm_out_yuan_per_token": 0.0000006,  # ~0.6 元/百万 token
    "tts_yuan_per_char": 0.0005,          # 5 元/万字符
}
_CHARS_PER_TOKEN = 1.6  # 中文约 1.6 字符/token


def _est_tokens(chars: int) -> int:
    if not chars:
        return 0
    return max(1, round(chars / _CHARS_PER_TOKEN))


def record_turn(
    session_id=None,
    device_id=None,
    role=None,
    model_type="three_stage",
    llm_model=None,
    tts_voice=None,
    rag_enabled=False,
    rag_injected=False,
    kb_chars=0,
    memory_present=False,
    input_chars=0,
    output_chars=0,
    tts_chars=0,
    intent_type=None,
):
    if os.environ.get("USAGE_TELEMETRY") == "0":
        return
    try:
        in_tok = _est_tokens(input_chars)
        out_tok = _est_tokens(output_chars)
        cost = (
            in_tok * _RATE["llm_in_yuan_per_token"]
            + out_tok * _RATE["llm_out_yuan_per_token"]
            + (tts_chars or 0) * _RATE["tts_yuan_per_char"]
        )
        rec = {
            "ts": int(time.time()),
            "session_id": session_id,
            "device_id": device_id,
            "role": role,
            "model_type": model_type,
            "llm_model": llm_model,
            "tts_voice": tts_voice,
            "rag_enabled": bool(rag_enabled),
            "rag_injected": bool(rag_injected),
            "kb_chars": int(kb_chars or 0),
            "memory_present": bool(memory_present),
            "input_chars": int(input_chars or 0),
            "output_chars": int(output_chars or 0),
            "tts_chars": int(tts_chars or 0),
            "est_in_tokens": in_tok,
            "est_out_tokens": out_tok,
            "est_cost_cny": round(cost, 6),
            "intent_type": intent_type,
        }
        line = json.dumps(rec, ensure_ascii=False)
        with _lock:
            os.makedirs(_USAGE_DIR, exist_ok=True)
            with open(_LOG_PATH, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception:
        # 埋点绝不影响主流程
        pass


def summarize(days=7):
    """读取 JSONL，返回最近 days 天的聚合（用于看板 / 飞轮健康度）。"""
    try:
        if not os.path.exists(_LOG_PATH):
            return {"turns": 0}
        cutoff = time.time() - days * 86400
        agg = {
            "turns": 0,
            "est_cost_cny": 0.0,
            "rag_injected_turns": 0,
            "memory_turns": 0,
            "by_role": {},
            "by_model": {},
            "in_sum": 0,
            "out_sum": 0,
        }
        with open(_LOG_PATH, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if r.get("ts", 0) < cutoff:
                    continue
                agg["turns"] += 1
                agg["est_cost_cny"] += r.get("est_cost_cny", 0)
                if r.get("rag_injected"):
                    agg["rag_injected_turns"] += 1
                if r.get("memory_present"):
                    agg["memory_turns"] += 1
                agg["in_sum"] += r.get("est_in_tokens", 0)
                agg["out_sum"] += r.get("est_out_tokens", 0)
                rb = r.get("role") or "unknown"
                agg["by_role"][rb] = agg["by_role"].get(rb, 0) + 1
                mb = r.get("llm_model") or "default"
                agg["by_model"][mb] = agg["by_model"].get(mb, 0) + 1
        if agg["turns"]:
            agg["avg_in_tokens"] = round(agg["in_sum"] / agg["turns"], 1)
            agg["avg_out_tokens"] = round(agg["out_sum"] / agg["turns"], 1)
            agg["est_cost_cny"] = round(agg["est_cost_cny"], 4)
            agg["rag_injected_rate"] = round(agg["rag_injected_turns"] / agg["turns"], 3)
            agg["memory_rate"] = round(agg["memory_turns"] / agg["turns"], 3)
        return agg
    except Exception:
        return {"turns": 0, "error": "summarize failed"}
