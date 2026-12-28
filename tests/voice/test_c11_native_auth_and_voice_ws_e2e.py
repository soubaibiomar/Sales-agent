"""
Phase C10/C11 Native Runtime Qualification — Live Authenticated Voice WebSocket E2E:
Verifies the exact protocol invoked by `apps/mobile/www/shell.js` (`native_bridge.js` + `api_client.js`):
  1. Authenticated `POST /api/v1/voice/sessions` (RS256 Bearer token) -> returns `session_id` + signed `session_token`.
  2. Live WebSocket `/api/v1/voice/ws/{session_id}?token={session_token}`:
     - Receives `SESSION_INITIALIZED` with mandatory AI & recording disclosure.
     - Sends real spoken 16kHz PCM16 audio (Piper TTS -> PCM16) + trailing silence so server VAD commits.
     - Server runs real faster-whisper ASR -> CustomerVoiceAgent -> DB-grounded Product price -> Piper TTS `audio_base64`.
     - Client receives `TURN_COMPLETED` with non-empty `user_transcript`, grounded `agent_response`, and valid WAV `audio_base64`.
     - Client sends `{"type": "BARGE_IN"}` -> receives `BARGE_IN_CONFIRMED`.
  3. Unauthenticated / invalid token WebSocket connection is rejected fail-closed (`4401`).
"""
from __future__ import annotations

import base64
import json
import uuid
from pathlib import Path

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src.backend.core.database import AsyncSessionLocal, init_db
from src.backend.core.security import SecurityService
from src.backend.main import app
from src.backend.models.entities import Product, Tenant, User
from src.backend.voice.audiosocket_bridge import resample_pcm16
from src.backend.voice.speech_engines import TextToSpeechEngine


@pytest.mark.asyncio
async def test_c11_live_authenticated_voice_websocket_pcm_asr_tts_and_barge_in():
    await init_db()
    tid = f"t-nat-ws-{uuid.uuid4().hex[:6]}"
    uid = str(uuid.uuid4())
    async with AsyncSessionLocal() as db:
        db.add(Tenant(id=tid, name="Atlas Solar Native", slug=tid, is_active=True))
        db.add(User(id=uid, tenant_id=tid, email=f"nat-{uid[:6]}@selia.test", hashed_password="x", full_name="Native Tester", is_active=True))
        db.add(
            Product(
                id=f"p-nat-{uuid.uuid4().hex[:6]}",
                tenant_id=tid,
                sku="PANEL-400",
                name="Panneau Solaire 400W",
                description="Panneau solaire 400W",
                category="SOLAR",
                base_price_cents=180000,
                currency="MAD",
                is_active=True,
            )
        )
        await db.commit()

    token_res = SecurityService.create_access_token(
        user_id=uid,
        tenant_id=tid,
        email=f"nat-{uid[:6]}@selia.test",
        roles=["ADMIN"],
        permissions=["voice:session", "voice:copilot"],
        mfa_verified=True,
    )
    access_token = token_res[0] if isinstance(token_res, tuple) else token_res

    # Synthesize real French spoken query to 16kHz PCM16
    wav_in, sr_in, _ = TextToSpeechEngine.synthesize("Bonjour, quel est le prix du panneau solaire ?", "fr-FR")
    pcm16_16k = resample_pcm16(wav_in[44:], sr_in, 16000)

    with TestClient(app) as client:
        # 1. Create authenticated voice session
        resp = client.post(
            "/api/v1/voice/sessions",
            headers={"Authorization": f"Bearer {access_token}"},
            json={"voice_mode": "CUSTOMER", "channel_type": "WEB_VOICE", "language": "fr-FR", "recording_consent": False},
        )
        assert resp.status_code == 201, resp.text
        sess_data = resp.json()
        session_id = sess_data["session_id"]
        ws_token = sess_data["session_token"]
        assert session_id and ws_token

        # 2. Invalid token MUST fail closed with exact WebSocket close code 4401
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect(f"/api/v1/voice/ws/{session_id}?token=invalid.token") as bad_ws:
                bad_ws.receive_json()
        assert exc_info.value.code == 4401, f"Expected exact close code 4401, got {exc_info.value.code}"

        # 3. Genuine authenticated Voice WebSocket conversation
        with client.websocket_connect(f"/api/v1/voice/ws/{session_id}?token={ws_token}") as ws:
            init_msg = ws.receive_json()
            assert init_msg["type"] == "SESSION_INITIALIZED"
            assert "enregistr" in init_msg["disclosure_text"].lower()

            # Stream 16kHz PCM16 audio in 20ms (640-byte) frames + 1.2s trailing silence for VAD commit
            frame_bytes = 640
            for off in range(0, len(pcm16_16k), frame_bytes):
                ws.send_bytes(pcm16_16k[off : off + frame_bytes].ljust(frame_bytes, b"\x00"))
            silence = b"\x00" * frame_bytes
            for _ in range(60):
                ws.send_bytes(silence)

            turn_msg = None
            for _ in range(10):
                m = ws.receive_json()
                if m.get("type") == "TURN_COMPLETED":
                    turn_msg = m
                    break
            assert turn_msg is not None, "Expected TURN_COMPLETED after spoken PCM16 audio"
            assert "panneau" in (turn_msg.get("user_transcript") or "").lower() or "prix" in (turn_msg.get("user_transcript") or "").lower()
            assert "1800" in (turn_msg.get("agent_response") or "")
            assert turn_msg.get("audio_base64"), "Expected synthesized TTS WAV audio_base64"
            decoded_wav = base64.b64decode(turn_msg["audio_base64"])
            assert decoded_wav[:4] == b"RIFF" and len(decoded_wav) > 1000

            # 4. Barge-In interruption
            ws.send_json({"type": "BARGE_IN"})
            barge_msg = ws.receive_json()
            assert barge_msg["type"] == "BARGE_IN_CONFIRMED"

    evidence = {
        "task": "BACKEND_VOICE_WEBSOCKET_INTEGRATION",
        "classification": "BACKEND_INTEGRATION_ONLY (NOT native WebView2 GUI or Android device runtime)",
        "status": "PASS",
        "session_id": session_id,
        "invalid_token_close_code": exc_info.value.code,
        "disclosure_received": True,
        "pcm16_bytes_sent": len(pcm16_16k),
        "user_transcript": turn_msg["user_transcript"],
        "agent_response": turn_msg["agent_response"],
        "tts_wav_bytes_received": len(decoded_wav),
        "barge_in_confirmed": True,
    }
    Path("evidence/commercial/c11_native_voice_ws_e2e.json").write_text(
        json.dumps(evidence, indent=2, ensure_ascii=False), encoding="utf-8"
    )
