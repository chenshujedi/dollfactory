"""Local ESP32 protocol regression. Test recordings and JSON stay outside the source tree."""
import argparse
import asyncio
import audioop
import json
import math
import sys
import time
import wave
from pathlib import Path

import opuslib_next
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.utils.reply_limiter import IGNORED

RATE = 24000
FRAME_MS = 60
SAMPLES = RATE * FRAME_MS // 1000
SIZE = SAMPLES * 2


async def run(args):
    encoder = opuslib_next.Encoder(RATE, 1, "audio")
    decoder = opuslib_next.Decoder(RATE, 1)
    started = time.monotonic()
    events = []
    audio = bytearray()
    stopped = asyncio.Event()
    end_speech = None
    async with websockets.connect(
        args.url, additional_headers={
            "device-id": "02:00:00:00:80:01", "client-id": "voice-regression",
        }, max_size=2**22,
    ) as ws:
        await ws.send(json.dumps({
            "type": "hello", "version": 1, "transport": "websocket",
            "audio_params": {"format": "opus", "sample_rate": RATE,
                             "channels": 1, "frame_duration": FRAME_MS},
        }))
        hello = json.loads(await asyncio.wait_for(ws.recv(), 15))
        assert hello.get("type") == "hello", hello

        async def read():
            async for raw in ws:
                stamp = round(time.monotonic() - started, 3)
                if isinstance(raw, bytes):
                    audio.extend(decoder.decode(raw, RATE * 120 // 1000))
                    events.append({"time": stamp, "type": "audio", "bytes": len(raw)})
                else:
                    event = json.loads(raw)
                    events.append({"time": stamp, **event})
                    if event.get("type") == "tts" and event.get("state") == "stop":
                        stopped.set()

        async def play(data):
            tick = time.monotonic()
            for offset in range(0, len(data), SIZE):
                if stopped.is_set():
                    break
                await ws.send(encoder.encode(data[offset:offset + SIZE].ljust(SIZE, b"\0"), SAMPLES))
                tick += FRAME_MS / 1000
                await asyncio.sleep(max(0, tick - time.monotonic()))

        reader = asyncio.create_task(read())
        silence_task = None
        try:
            if args.text:
                await ws.send(json.dumps({
                    "type": "listen", "state": "detect", "text": args.text,
                }))
                end_speech = time.monotonic() - started
            else:
                with wave.open(args.wav, "rb") as source:
                    pcm = source.readframes(source.getnframes())
                    channels, rate = source.getnchannels(), source.getframerate()
                    assert source.getsampwidth() == 2
                if channels == 2:
                    pcm = audioop.tomono(pcm, 2, 0.5, 0.5)
                assert channels in (1, 2)
                if rate != RATE:
                    pcm = audioop.ratecv(pcm, 2, 1, rate, RATE, None)[0]
                if args.prefix:
                    pcm = pcm[:int(args.prefix * RATE) * 2]
                await ws.send(json.dumps({"type": "listen", "state": "start", "mode": "auto"}))
                half = len(pcm) // SIZE // 2 * SIZE
                await play(pcm[:half])
                if args.pause_ms:
                    events.append({"time": round(time.monotonic() - started, 3),
                                   "type": "test_pause", "duration_ms": args.pause_ms})
                    await play(b"\0" * SIZE * math.ceil(args.pause_ms / FRAME_MS))
                await play(pcm[half:])
                end_speech = time.monotonic() - started
                if not args.no_silence:
                    silence_task = asyncio.create_task(play(b"\0" * SIZE * math.ceil(args.timeout * 1000 / FRAME_MS)))
            await asyncio.wait_for(stopped.wait(), args.timeout)
            # The server's stop follows the last paced audio packet.
        except asyncio.TimeoutError:
            events.append({"time": round(time.monotonic() - started, 3), "type": "test_timeout"})
        finally:
            reader.cancel()
            if silence_task:
                silence_task.cancel()
            await asyncio.gather(reader, *([silence_task] if silence_task else []), return_exceptions=True)

    sentences = [e.get("text", "") for e in events
                 if e.get("type") == "tts" and e.get("state") == "sentence_start"]
    spoken = "".join(sentences)
    first_audio = next((e["time"] for e in events if e["type"] == "audio"), None)
    result = {
        "case": args.case, "pause_ms": args.pause_ms, "no_silence": args.no_silence,
        "tts_stop": stopped.is_set(), "spoken": spoken,
        "effective_chars": sum(ch not in IGNORED for ch in spoken),
        "stt": [e.get("text") for e in events if e.get("type") == "stt"],
        "audio_packets": sum(e["type"] == "audio" for e in events),
        "audio_seconds": round(len(audio) / 2 / RATE, 3),
        "first_audio_after_speech": round(first_audio - end_speech, 3) if first_audio is not None else None,
        "events": events,
    }
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.audio_output:
        with wave.open(args.audio_output, "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(RATE)
            output.writeframes(audio)
    print(json.dumps({key: value for key, value in result.items() if key != "events"},
                     ensure_ascii=False))
    if not stopped.is_set() or not audio or result["effective_chars"] > 60:
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="ws://127.0.0.1:8001/xiaozhi/v1/")
    parser.add_argument("--wav")
    parser.add_argument("--text")
    parser.add_argument("--pause-ms", type=int, default=0)
    parser.add_argument("--prefix", type=float)
    parser.add_argument("--no-silence", action="store_true")
    parser.add_argument("--timeout", type=float, default=45)
    parser.add_argument("--case", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--audio-output")
    options = parser.parse_args()
    if not options.wav and not options.text:
        parser.error("--wav or --text is required")
    asyncio.run(run(options))
