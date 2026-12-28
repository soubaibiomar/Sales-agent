"""
C14: AudioSocket per-turn deadline and localized spoken fallback (real loopback TCP AudioSocket framing).

A hung turn handler (LLM stall under host contention) or a stalled reply stream must not leave the caller in
silence: the turn is cancelled at AUDIOSOCKET_TURN_TIMEOUT_SECONDS, the call stays up (keep-alive frames
continue), the caller hears a short prompt in their locked language, the event is counted in Prometheus, and
the next turn works normally.
"""
from __future__ import annotations

import asyncio
import math
import struct
import time
import uuid

import pytest

from src.backend.core.operations import VOICE_TURN_TIMEOUTS
from src.backend.voice.audiosocket_bridge import (
    KIND_AUDIO_8K, KIND_HANGUP, KIND_UUID, AudioSocketServer, encode_frame, read_frame,
)
from src.backend.voice.language_ivr import TURN_TIMEOUT_TEXT, IvrPromptCache, turn_timeout_language

FALLBACK_MARK = 1234  # sample value the fake fallback prompt is made of, so the test can recognise it
REPLY_MARK = 2222


def _tone(duration_s: float, amp: int = 6000) -> bytes:
    n = int(8000 * duration_s)
    return struct.pack(f"<{n}h", *[int(amp * math.sin(2 * math.pi * 500 * i / 8000)) for i in range(n)])


def _const(value: int, duration_s: float = 0.06) -> bytes:
    n = int(8000 * duration_s)
    return struct.pack(f"<{n}h", *([value] * n))


def _contains(payload: bytes, value: int) -> bool:
    samples = struct.unpack(f"<{len(payload) // 2}h", payload)
    return sum(1 for s in samples if abs(s - value) <= 2) > len(samples) // 2


async def _speak(writer) -> None:
    for _ in range(3):
        writer.write(encode_frame(KIND_AUDIO_8K, _tone(0.02)))
    for _ in range(4):
        writer.write(encode_frame(KIND_AUDIO_8K, b"\x00" * 320))
    await writer.drain()


async def _collect(reader, seconds: float, until=None):
    """Reads frames for up to `seconds`; returns (frames, max_gap_s). Stops early when until(payload) is true."""
    frames, stamps, t0 = [], [], time.perf_counter()
    while time.perf_counter() - t0 < seconds:
        try:
            kind, payload = await asyncio.wait_for(read_frame(reader), timeout=1.5)
        except asyncio.TimeoutError:
            break
        assert kind == KIND_AUDIO_8K
        frames.append(payload)
        stamps.append(time.perf_counter() - t0)
        if until is not None and until(payload):
            break
    gaps = [b - a for a, b in zip([0.0] + stamps, stamps)]
    return frames, (max(gaps) if gaps else 99.0)


def test_turn_timeout_language_mapping_and_texts():
    assert turn_timeout_language("fr-FR") == "fr-FR"
    assert turn_timeout_language("en") == "en-US"
    assert turn_timeout_language("ar-MA") == "ar-MA"
    assert turn_timeout_language("ary-Latn") == "ary-Arab"  # Arabizi is spoken from Arabic-script Darija
    assert turn_timeout_language(None) == "fr-FR"
    assert turn_timeout_language("de-DE") == "fr-FR"
    for lang, text in TURN_TIMEOUT_TEXT.items():
        assert ("0" in text) or ("صفر" in text), lang  # every prompt offers the human transfer key
    calls = []
    cache = IvrPromptCache(synthesize=lambda text, lang: (calls.append((lang, text)) or (b"\x01\x00" * 800, 16000, "fake")))
    pcm, rate = cache.turn_timeout("ary-Latn")
    assert rate == 8000 and pcm and calls == [("ary-Arab", TURN_TIMEOUT_TEXT["ary-Arab"])]
    cache.turn_timeout("ary-Latn")
    assert len(calls) == 1  # cached: no synthesis on the call path once warmed


@pytest.mark.asyncio
async def test_hung_handler_is_cancelled_fallback_played_call_survives_next_turn_works():
    cancelled = asyncio.Event()
    turns = {"n": 0}
    asked_languages = []

    async def _turn(call_uuid, tenant_id, pcm16_16k):
        turns["n"] += 1
        if turns["n"] == 1:
            try:
                await asyncio.sleep(3600)  # Ollama hang
            except asyncio.CancelledError:
                cancelled.set()
                raise
        return _const(REPLY_MARK), 8000

    def _prompt(language):
        asked_languages.append(language)
        return _const(FALLBACK_MARK, 0.1), 8000

    before = VOICE_TURN_TIMEOUTS.labels(channel="audiosocket", stage="handler")._value.get()
    server = AudioSocketServer(host="127.0.0.1", port=0, default_tenant_id="tenant-c14", turn_handler=_turn,
                               silence_frames_to_commit=3, energy_threshold=300, turn_timeout_s=1.2,
                               timeout_prompt=_prompt)
    host, port = await server.start()
    try:
        reader, writer = await asyncio.open_connection(host, port)
        writer.write(encode_frame(KIND_UUID, uuid.uuid4().bytes))
        await _speak(writer)
        t0 = time.perf_counter()
        frames, max_gap = await _collect(reader, 6.0, until=lambda p: _contains(p, FALLBACK_MARK))
        elapsed = time.perf_counter() - t0
        assert frames and _contains(frames[-1], FALLBACK_MARK), "no fallback prompt was played"
        assert 1.0 <= elapsed < 4.0, elapsed  # bounded by the deadline, not by the hung handler
        assert max_gap < 1.0  # keep-alive never stopped: Asterisk's 2 s inactivity timer is satisfied
        await asyncio.wait_for(cancelled.wait(), timeout=1.0)  # the hung work was really cancelled
        assert len(server.turn_timeouts) == 1 and server.turn_timeouts[0]["stage"] == "handler"
        assert server.turn_timeouts[0].get("fallback_started") is True
        assert asked_languages == [None]  # no IVR lock: the prompt layer falls back to French
        # The call is still up and the next turn is answered normally.
        await _speak(writer)
        frames2, _ = await _collect(reader, 4.0, until=lambda p: _contains(p, REPLY_MARK))
        assert frames2 and _contains(frames2[-1], REPLY_MARK)
        writer.write(encode_frame(KIND_HANGUP, b""))
        await writer.drain()
        writer.close()
    finally:
        await server.stop()
    after = VOICE_TURN_TIMEOUTS.labels(channel="audiosocket", stage="handler")._value.get()
    assert after - before == 1


@pytest.mark.asyncio
async def test_stalled_reply_stream_is_cut_after_played_sentences():
    closed = asyncio.Event()

    async def _turn(call_uuid, tenant_id, pcm16_16k):
        async def _gen():
            try:
                yield _const(REPLY_MARK), 8000  # first sentence plays
                await asyncio.sleep(3600)      # TTS stalls on the second sentence
                yield _const(REPLY_MARK), 8000
            finally:
                closed.set()
        return _gen()

    server = AudioSocketServer(host="127.0.0.1", port=0, default_tenant_id="tenant-c14", turn_handler=_turn,
                               silence_frames_to_commit=3, energy_threshold=300, turn_timeout_s=1.0,
                               timeout_prompt=lambda lang: (_const(FALLBACK_MARK, 0.1), 8000))
    host, port = await server.start()
    try:
        reader, writer = await asyncio.open_connection(host, port)
        writer.write(encode_frame(KIND_UUID, uuid.uuid4().bytes))
        await _speak(writer)
        frames, max_gap = await _collect(reader, 5.0, until=lambda p: _contains(p, FALLBACK_MARK))
        assert any(_contains(f, REPLY_MARK) for f in frames) and _contains(frames[-1], FALLBACK_MARK)
        assert max_gap < 1.0
        await asyncio.wait_for(closed.wait(), timeout=1.0)  # the stalled generator was finalised (no leak)
        assert server.turn_timeouts[-1]["stage"] == "stream" and server.turn_timeouts[-1]["played_chunks"] == 1
        writer.write(encode_frame(KIND_HANGUP, b""))
        await writer.drain()
        writer.close()
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_hangup_during_hung_turn_plays_nothing_and_leaves_no_task():
    async def _turn(call_uuid, tenant_id, pcm16_16k):
        await asyncio.sleep(3600)

    prompts = []
    server = AudioSocketServer(host="127.0.0.1", port=0, default_tenant_id="tenant-c14", turn_handler=_turn,
                               silence_frames_to_commit=3, energy_threshold=300, turn_timeout_s=5.0,
                               timeout_prompt=lambda lang: (prompts.append(lang) or (_const(FALLBACK_MARK), 8000)))
    host, port = await server.start()
    try:
        reader, writer = await asyncio.open_connection(host, port)
        writer.write(encode_frame(KIND_UUID, uuid.uuid4().bytes))
        await _speak(writer)
        await asyncio.sleep(0.4)
        writer.write(encode_frame(KIND_HANGUP, b""))
        await writer.drain()
        writer.close()
        await asyncio.sleep(0.5)
        assert not server._handler_tasks  # connection handler finished; the hung turn did not pin it
        assert prompts == [] and server.turn_timeouts == []
    finally:
        await server.stop()
