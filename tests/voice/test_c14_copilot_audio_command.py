"""
C14: /voice/copilot/command really transcribes a spoken command (audio_base64) before running it.

Before C14 the audio was ignored and, with no command_text, a default revenue question ran. Here the ASR
engine is replaced by a recording fake (the real CPU Whisper path is exercised by
scripts/c14/spoken_manager_copilot_ssi08.py); what is under test is the API contract: decoding, limits,
WAV handling, routing of the transcript into the copilot, and refusal of empty input.
"""
from __future__ import annotations

import base64
import io
import struct
import wave

import pytest
from httpx import ASGITransport, AsyncClient

from src.backend.core.auth_middleware import SecurityContext, get_security_context
from src.backend.main import app
from src.backend.voice import speech_engines
from src.backend.voice.speech_engines import SpeechEngineUnavailableError, Transcription
from tests.voice.test_voice_api_contract import override_voice_api_dependencies


def _wav(rate: int = 22050, seconds: float = 0.5) -> bytes:
    n = int(rate * seconds)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{n}h", *([1000] * n)))
    return buf.getvalue()


def _ctx():
    return SecurityContext(user_id="u_manager_api", tenant_id="t_api_voice_mgr", email="manager@example.com",
                           roles=["sales_manager"], permissions=["voice:copilot"], mfa_verified=True,
                           jti="jti_c14", correlation_id="corr_c14")


@pytest.mark.asyncio
async def test_spoken_command_is_transcribed_and_routed(monkeypatch):
    heard = []

    def fake_transcribe(pcm, rate=16000, hint_language=None):
        heard.append((len(pcm), rate, hint_language))
        return Transcription(text="Quelles sont les objections les plus fréquentes ?", language="fr-FR",
                             confidence=0.91, audio_seconds=len(pcm) / 32000)

    monkeypatch.setattr(speech_engines.SpeechToTextEngine, "transcribe", classmethod(lambda cls, *a, **k: fake_transcribe(*a, **k)))
    async with override_voice_api_dependencies():
        async def _sec():
            return _ctx()
        app.dependency_overrides[get_security_context] = _sec
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.post("/api/v1/voice/copilot/command",
                                  json={"audio_base64": base64.b64encode(_wav()).decode(), "language": "fr-FR"})
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["transcript"].startswith("Quelles sont les objections")
            assert body["transcript_language"] == "fr-FR" and body["transcript_confidence"] == 0.91
            assert (body.get("sales_intelligence") or {}).get("intent") == "OBJECTIONS"
            # 22.05 kHz WAV was resampled to 16 kHz PCM16 before ASR (0.5 s -> 16000 bytes)
            assert heard == [(16000, 16000, "fr-FR")]

            # typed text still wins and is not sent to ASR
            r2 = await client.post("/api/v1/voice/copilot/command", json={"command_text": "Quelles prévisions ?",
                                                                         "audio_base64": base64.b64encode(_wav()).decode()})
            assert r2.status_code == 200 and r2.json()["transcript"] is None and len(heard) == 1

            # no input at all: refused (no silent default question any more)
            assert (await client.post("/api/v1/voice/copilot/command", json={})).status_code == 422
            assert (await client.post("/api/v1/voice/copilot/command", json={"command_text": "   "})).status_code == 422
            # malformed inputs
            assert (await client.post("/api/v1/voice/copilot/command", json={"audio_base64": "%%%notb64"})).status_code == 400
            odd = base64.b64encode(b"\x01\x02\x03").decode()
            assert (await client.post("/api/v1/voice/copilot/command", json={"audio_base64": odd})).status_code == 400
            big = base64.b64encode(b"\x00" * 1_000_002).decode()
            assert (await client.post("/api/v1/voice/copilot/command", json={"audio_base64": big})).status_code in (413, 422)


@pytest.mark.asyncio
async def test_spoken_command_silence_and_engine_unavailable(monkeypatch):
    mode = {"m": "silence"}

    def fake(cls, pcm, rate=16000, hint_language=None):
        if mode["m"] == "down":
            raise SpeechEngineUnavailableError("model missing")
        return Transcription(text="", language="fr-FR", confidence=0.0, audio_seconds=0.5)

    monkeypatch.setattr(speech_engines.SpeechToTextEngine, "transcribe", classmethod(fake))
    async with override_voice_api_dependencies():
        async def _sec():
            return _ctx()
        app.dependency_overrides[get_security_context] = _sec
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            audio = base64.b64encode(_wav()).decode()
            assert (await client.post("/api/v1/voice/copilot/command", json={"audio_base64": audio})).status_code == 422
            mode["m"] = "down"
            r = await client.post("/api/v1/voice/copilot/command", json={"audio_base64": audio})
            assert r.status_code == 503 and "model missing" not in r.text
