"""Offline regression: python scripts/test_voice_optimization.py."""
import asyncio
import gzip
import json
import queue
import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.connection import ConnectionHandler
from core.providers.asr.volces_plan_asr import ASRProvider
from core.providers.tts.volces_plan_tts import TTSProvider
from core.utils.reply_limiter import IGNORED, ReplyLimiter
from core.utils.turn_gate import should_end_turn
from plugins_func.register import Action, ActionResponse


def effective_chars(text):
    return sum(ch not in IGNORED for ch in text)


class TurnTests(unittest.TestCase):
    def test_pause_matrix(self):
        for duration in (400, 800, 1500, 2999):
            self.assertEqual(should_end_turn("我想知道为什么", duration), (False, "waiting"))
        self.assertEqual(should_end_turn("我想知道为什么", 3000), (True, "fallback"))

    def test_complete_question(self):
        self.assertEqual(should_end_turn("月亮为什么会变形？", 660), (True, "semantic"))

    def test_hanging_punctuation(self):
        for text in ("我想知道因为。", "如果明天。", "我今天想先算等于。"):
            self.assertFalse(should_end_turn(text, 1500)[0])

    def test_length_is_not_semantics(self):
        self.assertFalse(should_end_turn("这是一段长度超过八个字但没有结束的片段", 1000)[0])

    def test_empty_fallback(self):
        self.assertEqual(should_end_turn("", 3000), (True, "fallback"))


class LimiterTests(unittest.TestCase):
    def test_chars_across_chunks(self):
        limiter = ReplyLimiter()
        for chunk in ("甲" * 17, "乙" * 17, "丙" * 100):
            limiter.feed(chunk)
        self.assertEqual(effective_chars(limiter.spoken_text()), 60)
        self.assertTrue(limiter.spoken_text().endswith("。"))
        self.assertEqual(limiter.sentences, 1)
        self.assertEqual(limiter.feed("更多内容"), [])

    def test_two_sentences(self):
        limiter = ReplyLimiter()
        limiter.feed("第一句。第二句。第三句。")
        self.assertEqual(limiter.spoken_text(), "第一句。第二句。")

    def test_english_sentences(self):
        limiter = ReplyLimiter()
        limiter.feed("Hello. Goodbye. More.")
        self.assertEqual(limiter.spoken_text(), "Hello. Goodbye.")

    def test_disabled(self):
        self.assertIsNone(ReplyLimiter.from_config({}))


class TranscriptTests(unittest.TestCase):
    def setUp(self):
        self.provider = ASRProvider({}, True)

    def test_full_snapshot_repetition(self):
        snapshot = {"utterances": [
            {"text": "再说一遍。", "definite": True},
            {"text": "再说一遍。", "definite": True},
            {"text": "我想", "definite": False},
        ]}
        self.provider._update_transcript(snapshot)
        self.provider._update_transcript(snapshot)
        self.assertEqual(self.provider.text, "再说一遍。再说一遍。")
        self.assertEqual(self.provider.partial_text, "我想")

    def test_partial_replaced(self):
        for text in ("月", "月亮", "月亮为什么？"):
            self.provider._update_transcript({"text": text})
        self.assertEqual(self.provider.partial_text, "月亮为什么？")
        self.provider._update_transcript({"text": "月亮为什么？"}, final=True)
        self.assertEqual(self.provider.text, "月亮为什么？")
        self.assertEqual(self.provider.partial_text, "")

    def test_final_frame(self):
        payload = gzip.compress(json.dumps({"result": {"text": "你好"}}).encode())
        frame = bytes([0x11, 0x93, 0x11, 0]) + struct.pack(">iI", -2, len(payload)) + payload
        self.assertTrue(self.provider.parse_response(frame)["is_last_package"])


class WatchdogTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_silence_packets(self):
        provider = ASRProvider({}, True)
        ws = SimpleNamespace(send=AsyncMock())
        provider.asr_ws = ws
        provider._last_voice_monotonic = time.monotonic()
        conn = SimpleNamespace(
            stop_event=threading.Event(), client_listen_mode="auto",
            client_have_voice=True, client_voice_stop=False,
            vad=SimpleNamespace(semantic_endpoint=True, semantic_fallback_ms=120),
        )
        task = asyncio.create_task(provider._watch_endpoint(conn, ws))
        await asyncio.sleep(0.2)
        self.assertTrue(conn.client_voice_stop)
        ws.send.assert_awaited_once()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def test_voice_refreshes_deadline(self):
        provider = ASRProvider({}, True)
        provider.asr_ws = SimpleNamespace(send=AsyncMock())
        provider._last_voice_monotonic = time.monotonic()
        conn = SimpleNamespace(
            stop_event=threading.Event(), client_listen_mode="auto",
            client_have_voice=True, client_voice_stop=False,
            vad=SimpleNamespace(semantic_endpoint=True, semantic_fallback_ms=150),
        )
        task = asyncio.create_task(provider._watch_endpoint(conn, provider.asr_ws))
        await asyncio.sleep(0.1)
        provider._last_voice_monotonic = time.monotonic()
        await asyncio.sleep(0.1)
        self.assertFalse(conn.client_voice_stop)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


class ChatTests(unittest.TestCase):
    def connection(self):
        conn = ConnectionHandler.__new__(ConnectionHandler)
        conn.config = {"reply_limit": {"enabled": True, "max_chars": 60, "max_sentences": 2}}
        conn.logger = MagicMock()
        conn.dialogue = MagicMock()
        conn.tts = MagicMock()
        conn.tts.tts_text_queue = queue.Queue()
        conn.memory = None
        conn.current_speaker = None
        conn.system_introduced_speakers = set()
        conn.session_id = "offline"
        conn.client_abort = False
        conn.features = {"emoji": False}
        conn.intent_type = "none"
        conn.llm = MagicMock()
        return conn

    def test_plain_stream_closed(self):
        conn = self.connection()
        closed = []

        def stream():
            try:
                for _ in range(50):
                    yield "甲" * 10
            finally:
                closed.append(True)

        conn.llm.response.return_value = stream()
        conn.chat("测试")
        content = []
        while not conn.tts.tts_text_queue.empty():
            item = conn.tts.tts_text_queue.get()
            if item.content_detail:
                content.append(item.content_detail)
        self.assertEqual(effective_chars("".join(content)), 60)
        self.assertEqual(closed, [True])

    def test_direct_answer_cancelled_early(self):
        conn = self.connection()
        conn.intent_type = "function_call"
        conn.func_handler = MagicMock()
        conn.func_handler.get_functions.return_value = []
        consumed = []
        closed = []

        def stream():
            try:
                yield None, [SimpleNamespace(
                    index=0, id="test", function=SimpleNamespace(
                        name="direct_answer", arguments='{"response":"'
                    )
                )]
                for _ in range(100):
                    consumed.append(1)
                    yield None, [SimpleNamespace(
                        index=0, id=None, function=SimpleNamespace(
                            name=None, arguments="甲" * 10
                        )
                    )]
            finally:
                closed.append(True)

        conn.llm.response_with_functions.return_value = stream()
        conn.chat("测试")
        self.assertLess(len(consumed), 10)
        self.assertEqual(closed, [True])
        spoken = conn.tts.store_tts_text.call_args.args[1]
        self.assertEqual(effective_chars(spoken), 60)

    def test_tools_share_budget(self):
        conn = self.connection()
        conn.sentence_id = "test"
        limiter = ReplyLimiter()
        limiter.feed("甲" * 50)
        results = [
            (ActionResponse(action=Action.RESPONSE, response="乙" * 30),
             {"name": "one"}),
            (ActionResponse(action=Action.RESPONSE, response="丙" * 30),
             {"name": "two"}),
        ]
        conn._handle_function_result(results, 0, limiter=limiter)
        self.assertEqual(effective_chars(limiter.spoken_text()), 60)
        self.assertEqual(conn.tts.tts_one_sentence.call_count, 1)

    def test_recursive_budget_forwarded(self):
        conn = self.connection()
        conn.chat = MagicMock()
        limiter = ReplyLimiter()
        result = ActionResponse(action=Action.REQLLM, result="information")
        conn._handle_function_result(
            [(result, {"name": "lookup", "id": "id", "arguments": "{}"})],
            0, limiter=limiter,
        )
        conn.chat.assert_called_once_with(None, depth=1, limiter=limiter)


class CacheTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.provider = TTSProvider({
            "voice": "one", "cache_dir": self.temp.name, "cache_all_text": True,
        }, True)

    async def asyncTearDown(self):
        self.temp.cleanup()

    async def test_identity(self):
        p = self.provider
        first = p._tts_cache_path("你好。")
        self.assertEqual(first, p._tts_cache_path("你好"))
        p.voice = "two"
        self.assertNotEqual(first, p._tts_cache_path("你好"))
        p.voice = "one"
        p.audio_params["sample_rate"] = 16000
        self.assertNotEqual(first, p._tts_cache_path("你好"))
        p.audio_params["sample_rate"] = 24000
        p.resource_id = "different"
        self.assertNotEqual(first, p._tts_cache_path("你好"))

    async def test_hit_and_atomic_write(self):
        p = self.provider
        p._tts_bidirection = AsyncMock(return_value=b"test-audio")
        with patch("core.providers.tts.volces_plan_tts.websockets.connect",
                   return_value=MagicMock()) as connect:
            first = await p.text_to_speak("你好", None)
            second = await p.text_to_speak("你好。", None)
        self.assertEqual(first, second)
        self.assertEqual(connect.call_count, 1)
        self.assertEqual(list(Path(self.temp.name).glob(".tts-*")), [])

    async def test_concurrent_same_key(self):
        p = self.provider

        async def synth(*args):
            await asyncio.sleep(0.1)
            return b"test-audio"

        p._tts_bidirection = AsyncMock(side_effect=synth)
        with patch("core.providers.tts.volces_plan_tts.websockets.connect",
                   return_value=MagicMock()):
            outputs = await asyncio.gather(
                p.text_to_speak("你好", None), p.text_to_speak("你好", None)
            )
        self.assertEqual(outputs, [b"test-audio", b"test-audio"])
        self.assertEqual(p._tts_bidirection.await_count, 1)

    async def test_private_text_not_cached(self):
        p = self.provider
        p.cache_all_text = False
        p._cache_texts = {"你好"}
        p._tts_bidirection = AsyncMock(return_value=b"test-audio")
        with patch("core.providers.tts.volces_plan_tts.websockets.connect",
                   return_value=MagicMock()):
            await p.text_to_speak("我的电话号码是123456", None)
        self.assertEqual(list(Path(self.temp.name).glob("*.mp3")), [])

    async def test_empty_cache_resynthesized(self):
        p = self.provider
        Path(p._tts_cache_path("你好")).touch()
        p._tts_bidirection = AsyncMock(return_value=b"test-audio")
        with patch("core.providers.tts.volces_plan_tts.websockets.connect",
                   return_value=MagicMock()):
            self.assertEqual(await p.text_to_speak("你好", None), b"test-audio")
        self.assertEqual(p._tts_bidirection.await_count, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
