"""
Phase C04 (Task 08) & Phase C05 (Tasks 10, 11, 12) Automated Verification:
1. StreamingTTSSynthesizer: sentence ordering, OutputGuard claim blocking BEFORE speech,
   and instant barge-in cancellation.
2. AudioSocketServer: genuine loopback TCP AudioSocket binary framing (UUID handshake,
   bidirectional 8kHz PCM16 audio frames, VAD turn commit, DTMF '0' human transfer,
   and 0x00 hangup cleanup).
"""
from __future__ import annotations

import asyncio
import math
import struct
import uuid

import pytest

from src.ai.output_guard import EvidenceEnvelope
from src.backend.voice.audiosocket_bridge import (
    KIND_AUDIO_8K,
    KIND_DTMF,
    KIND_HANGUP,
    KIND_UUID,
    AudioSocketServer,
    encode_frame,
    read_frame,
)
from src.backend.voice.streaming_tts import StreamingTTSSynthesizer


async def _token_gen(text: str, chunk_size: int = 8):
    for i in range(0, len(text), chunk_size):
        yield text[i : i + chunk_size]
        await asyncio.sleep(0.005)


def _tone_pcm16(freq_hz: float, duration_s: float, sample_rate: int = 8000, amp: int = 8000) -> bytes:
    n = int(sample_rate * duration_s)
    samples = [int(amp * math.sin(2.0 * math.pi * freq_hz * i / sample_rate)) for i in range(n)]
    return struct.pack(f"<{n}h", *samples)


@pytest.mark.asyncio
async def test_streaming_tts_blocks_unverified_claims_before_audio_and_preserves_order():
    synth = StreamingTTSSynthesizer(max_queue_size=2)
    text = (
        "Bonjour et bienvenue chez Selia Commercial. "
        "Votre commande SO-999 est payée pour 9999 MAD. "
        "Puis-je vous aider avec autre chose ?"
    )
    chunks = []
    async for ch in synth.stream_audio(
        _token_gen(text),
        language="fr-FR",
        evidence=EvidenceEnvelope(tenant_id="t_stream"),
    ):
        chunks.append(ch)

    assert len(chunks) == 3
    assert [c.seq for c in chunks] == [0, 1, 2]
    assert all(len(c.wav_bytes) > 44 for c in chunks)
    # Sentence 1 contained an ungrounded price + paid claim -> replaced BEFORE TTS!
    assert "9999" not in chunks[1].sentence
    assert "vérifier ces informations commerciales" in chunks[1].sentence


@pytest.mark.asyncio
async def test_streaming_tts_cancels_promptly_on_barge_in():
    synth = StreamingTTSSynthesizer(max_queue_size=2)
    cancel = asyncio.Event()
    text = (
        "Première phrase complète pour tester l'interruption. "
        "Deuxième phrase qui ne doit jamais être jouée après barge-in. "
        "Troisième phrase également annulée."
    )
    received = []
    async for ch in synth.stream_audio(_token_gen(text), language="fr-FR", cancel_event=cancel):
        received.append(ch)
        cancel.set()  # Caller interrupts immediately after first sentence!
        break

    assert len(received) == 1
    assert received[0].seq == 0


@pytest.mark.asyncio
async def test_streaming_tts_blocks_split_window_commercial_claims():
    """Task 09: Rolling 2-sentence window blocks unverified commercial claims split across chunks."""
    synth = StreamingTTSSynthesizer(max_queue_size=2)
    text = (
        "Voici la mise à jour de votre commande SO-888. "
        "Elle est confirmée pour 4500 MAD dès aujourd'hui."
    )
    chunks = []
    async for ch in synth.stream_audio(
        _token_gen(text),
        language="fr-FR",
        evidence=EvidenceEnvelope(tenant_id="t_stream"),
    ):
        chunks.append(ch)
    assert len(chunks) == 2
    assert "4500" not in chunks[1].sentence
    assert "vérifier ces informations commerciales" in chunks[1].sentence


@pytest.mark.asyncio
async def test_audiosocket_tcp_bidirectional_media_dtmf_and_hangup():
    handled_turns = []

    async def _fake_turn_handler(call_uuid: str, tenant_id: str, pcm16_16k: bytes):
        handled_turns.append((call_uuid, tenant_id, len(pcm16_16k)))
        reply_pcm = _tone_pcm16(440.0, 0.06, sample_rate=8000, amp=4000)
        return reply_pcm, 8000

    server = AudioSocketServer(
        host="127.0.0.1",
        port=0,  # ephemeral loopback port
        default_tenant_id="tenant-sip-a",
        turn_handler=_fake_turn_handler,
        silence_frames_to_commit=3,
        energy_threshold=300,
    )
    host, port = await server.start()
    try:
        reader, writer = await asyncio.open_connection(host, port)
        call_id = uuid.uuid4()
        writer.write(encode_frame(KIND_UUID, call_id.bytes))

        # Send 3 voiced 20ms 8kHz frames + 4 silent frames to trigger turn commit
        voiced = _tone_pcm16(500.0, 0.02, sample_rate=8000, amp=6000)
        silence = b"\x00" * 320
        for _ in range(3):
            writer.write(encode_frame(KIND_AUDIO_8K, voiced))
        for _ in range(4):
            writer.write(encode_frame(KIND_AUDIO_8K, silence))
        await writer.drain()

        # Receive synthesized audio frames (0.06s @ 8kHz = 3 x 20ms frames)
        for _ in range(3):
            out_kind, out_payload = await asyncio.wait_for(read_frame(reader), timeout=3.0)
            assert out_kind == KIND_AUDIO_8K
            assert len(out_payload) > 0

        # Send DTMF '0' (human transfer) and HANGUP (0x00)
        writer.write(encode_frame(KIND_DTMF, b"0"))
        writer.write(encode_frame(KIND_HANGUP, b""))
        await writer.drain()
        await asyncio.sleep(0.1)
        writer.close()
        await writer.wait_closed()

        state = server.sessions[str(call_id)]
        assert state.tenant_id == "tenant-sip-a"
        assert state.frames_in == 7
        assert state.frames_out >= 1
        assert state.dtmf_digits == ["0"]
        assert state.human_transfer_requested is True
        assert state.active is False
        assert len(handled_turns) == 1
        assert handled_turns[0][0] == str(call_id)
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_audiosocket_keeps_the_leg_alive_while_the_agent_thinks():
    """Asterisk ends an AudioSocket call after 2 s without frames. A slow turn (LLM fall-through) with a caller
    whose phone sends no RTP during silence must still receive silence frames at least every second."""
    import time as _time

    async def _slow_turn(call_uuid: str, tenant_id: str, pcm16_16k: bytes):
        await asyncio.sleep(2.6)
        return _tone_pcm16(440.0, 0.04, sample_rate=8000, amp=4000), 8000

    server = AudioSocketServer(host="127.0.0.1", port=0, default_tenant_id="tenant-sip-a", turn_handler=_slow_turn,
                               silence_frames_to_commit=3, energy_threshold=300)
    host, port = await server.start()
    try:
        reader, writer = await asyncio.open_connection(host, port)
        writer.write(encode_frame(KIND_UUID, uuid.uuid4().bytes))
        voiced = _tone_pcm16(500.0, 0.02, sample_rate=8000, amp=6000)
        for _ in range(3):
            writer.write(encode_frame(KIND_AUDIO_8K, voiced))
        for _ in range(4):
            writer.write(encode_frame(KIND_AUDIO_8K, b"\x00" * 320))
        await writer.drain()  # then the caller goes silent: no more frames (DTX)
        t0, stamps, voiced_out = _time.perf_counter(), [], False
        while _time.perf_counter() - t0 < 4.0 and not voiced_out:
            kind, payload = await asyncio.wait_for(read_frame(reader), timeout=1.5)  # never 1.5 s without a frame
            assert kind == KIND_AUDIO_8K
            stamps.append(_time.perf_counter() - t0)
            voiced_out = any(payload)
        assert voiced_out, "the reply audio arrived after the keepalive frames"
        gaps = [b - a for a, b in zip([0.0] + stamps, stamps)]
        assert max(gaps) < 1.0 and len(stamps) >= 4
        writer.write(encode_frame(KIND_HANGUP, b""))
        await writer.drain()
        writer.close()
    finally:
        await server.stop()
