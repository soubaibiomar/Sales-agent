"""C16: on web calls the caller's voice interrupts the reply, and a long turn neither blocks the stream nor drops the call."""
import asyncio
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.backend.core.database import get_db_session
from src.backend.main import app
from src.backend.voice.audio_pipeline import SyntheticAudioGenerator
from src.backend.voice.service import VoiceSessionService
from tests.voice.test_voice_websocket_streaming import _create_session_via_api, _ws_test_engine

pytestmark = pytest.mark.timeout(60)
FRAME = 640  # 20 ms of 16 kHz PCM16, what the web page and the app shell send
VOICE = SyntheticAudioGenerator.generate_speech_like_waveform(duration_ms=1000).pcm_bytes[5 * FRAME:]  # after its quiet start
SILENCE = b"\x00" * FRAME


class Turns:
    """Stands in for the speech and reply engines: a turn lasts until `release` is set."""

    def __init__(self):
        self.release = threading.Event()
        self.release.set()
        self.started, self.finished, self.running, self.overlapped = [], [], 0, False

    async def __call__(self, _service, tenant_id, session_id, input_text=None, audio_chunk=None, is_barge_in=False):
        self.overlapped |= self.running > 0
        self.running += 1
        self.started.append(input_text or audio_chunk)
        while not self.release.is_set():
            await asyncio.sleep(0.01)
        self.running -= 1
        self.finished.append(input_text or audio_chunk)
        return {"turn_index": len(self.finished), "user_transcript": input_text or "(audio)", "agent_response_text": "Bonjour",
                "audio_base64": "UklGRg==", "detected_language": "fr-FR"}


@pytest.fixture
def call(monkeypatch):
    engine, keeper = _ws_test_engine("c16_web_voice")
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def _db():
        async with factory() as session:
            yield session

    turns = Turns()
    app.dependency_overrides[get_db_session] = _db
    client = TestClient(app)
    session_id, token = _create_session_via_api(client, "t_c16_ws")
    monkeypatch.setattr(VoiceSessionService, "process_turn", lambda self, **kw: turns(self, **kw))
    try:
        yield client, f"/api/v1/voice/ws/{session_id}?token={token}", turns
    finally:
        turns.release.set()
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())
        keeper.close()


def say(ws, frames, pcm=VOICE):
    for i in range(frames):
        ws.send_bytes(pcm[i * FRAME:(i + 1) * FRAME] if pcm is VOICE else SILENCE)


def types_until_pong(ws):
    """Every message the server had sent before it answered this ping."""
    ws.send_json({"type": "PING"})
    seen = []
    while (m := ws.receive_json())["type"] != "PONG":
        seen.append(m["type"])
    return seen


def wait_for(condition):
    end = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


def test_voice_interrupts_the_reply_only_while_it_plays_and_the_words_are_kept(call):
    client, url, turns = call
    with client.websocket_connect(url) as ws:
        ws.receive_json()
        ws.send_json({"type": "TEXT_TURN", "text": "prix ?"})
        assert ws.receive_json()["type"] == "TURN_COMPLETED"
        ws.send_json({"type": "PLAYBACK_STARTED"})
        say(ws, 3)  # a 60 ms noise is not a caller speaking
        say(ws, 5, SILENCE)
        assert types_until_pong(ws) == []
        say(ws, 20)
        assert types_until_pong(ws).count("BARGE_IN_TRIGGERED") == 1
        say(ws, 26, SILENCE)
        assert ws.receive_json()["type"] == "VAD_SPEECH_STOP"
        assert ws.receive_json()["type"] == "TURN_COMPLETED"
        heard = turns.finished[1].pcm_bytes
        # nothing the caller said is lost: both parts, the pause between them and the closing silence
        assert heard == VOICE[:3 * FRAME] + SILENCE * 5 + VOICE[:20 * FRAME] + SILENCE * 25


def test_quiet_sounds_inside_a_sentence_reach_speech_recognition(call):
    client, url, turns = call
    quiet = (150).to_bytes(2, "little") * (FRAME // 2)  # below the speech threshold, like the end of "chaise"
    with client.websocket_connect(url) as ws:
        ws.receive_json()
        say(ws, 200, SILENCE)  # 4 s before the caller speaks: only 500 ms of it is kept
        say(ws, 10)
        for _ in range(6):
            ws.send_bytes(quiet)
        say(ws, 10)
        say(ws, 26, SILENCE)
        while ws.receive_json()["type"] != "TURN_COMPLETED":
            pass
    heard = turns.finished[0].pcm_bytes
    assert VOICE[:10 * FRAME] + quiet * 6 + VOICE[:10 * FRAME] in heard
    assert len(heard) <= 16000 + (26 + 25) * FRAME


def test_the_legal_notice_is_spoken_once_when_the_client_asks(call, monkeypatch):
    from src.backend.api import voice
    from src.backend.voice.audio_pipeline import AudioChunk
    client, url, _turns = call
    spoken, warmed = [], threading.Event()
    monkeypatch.setattr(voice.MultilingualVoiceEngine, "synthesize_speech",
                        lambda text, language, rate, **kw: (spoken.append((text, language)) or AudioChunk(SILENCE), {}))
    monkeypatch.setattr(voice.SpeechToTextEngine, "warm_up_once", warmed.set)
    with client.websocket_connect(url) as ws:
        hello = ws.receive_json()
        assert hello["disclosure_audio_available"] is True
        ws.send_json({"type": "PLAY_DISCLOSURE"})
        ws.send_json({"type": "PLAY_DISCLOSURE"})
        notice = ws.receive_json()
        assert notice["type"] == "DISCLOSURE_AUDIO" and notice["audio_base64"].startswith("UklGR")
        assert types_until_pong(ws) == []
        assert spoken == [(hello["disclosure_text"], "fr-FR")]
        assert warmed.wait(5)  # speech recognition gets ready while the notice plays


def test_without_a_voice_the_notice_stays_text_and_the_call_goes_on(call, monkeypatch):
    from src.backend.api import voice
    client, url, _turns = call

    def missing(*_a, **_kw):
        raise voice.SpeechEngineUnavailableError("no voice")
    monkeypatch.setattr(voice.MultilingualVoiceEngine, "synthesize_speech", missing)
    monkeypatch.setattr(voice.SpeechToTextEngine, "warm_up_once", lambda: None)
    with client.websocket_connect(url) as ws:
        ws.receive_json()
        ws.send_json({"type": "PLAY_DISCLOSURE"})
        assert ws.receive_json() == {"type": "DISCLOSURE_AUDIO", "audio_base64": None}
        ws.send_json({"type": "TEXT_TURN", "text": "prix ?"})
        assert ws.receive_json()["type"] == "TURN_COMPLETED"


@pytest.mark.parametrize("before", [[], ["PLAYBACK_STARTED", "PLAYBACK_ENDED"], ["PLAYBACK_STARTED", "BARGE_IN"]])
def test_speech_is_no_interruption_when_nothing_plays(call, before):
    client, url, _turns = call
    with client.websocket_connect(url) as ws:
        ws.receive_json()
        for t in before:
            ws.send_json({"type": t})
        say(ws, 20)
        seen = types_until_pong(ws)
        assert "BARGE_IN_TRIGGERED" not in seen
        assert seen.count("VAD_SPEECH_START") == 1  # was never sent for 20 ms frames


def test_stream_answers_during_a_turn_and_an_early_interruption_silences_the_reply(call):
    client, url, turns = call
    with client.websocket_connect(url) as ws:
        ws.receive_json()
        turns.release.clear()
        ws.send_json({"type": "TEXT_TURN", "text": "un"})
        ws.send_json({"type": "TEXT_TURN", "text": "deux"})
        wait_for(lambda: turns.started == ["un"])
        ws.send_json({"type": "BARGE_IN"})
        assert types_until_pong(ws) == ["BARGE_IN_CONFIRMED"]
        assert turns.finished == []
        turns.release.set()
        first, second = ws.receive_json(), ws.receive_json()
        assert (first["user_transcript"], first["agent_response"], first["audio_base64"], first["interrupted"]) == ("un", "Bonjour", None, True)
        assert (second["user_transcript"], second["audio_base64"], second["interrupted"]) == ("deux", "UklGRg==", False)
        assert not turns.overlapped  # one database session: never two turns at once


@pytest.fixture
def live(call):
    """The same app under real uvicorn, with a 1 s + 1 s keep-alive instead of 20 s + 20 s."""
    import socket

    import uvicorn
    _client, url, turns = call
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", lifespan="off", ws_ping_interval=1, ws_ping_timeout=1))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    wait_for(lambda: server.started)
    yield f"ws://127.0.0.1:{port}{url}", turns
    turns.release.set()
    server.should_exit = True
    thread.join(10)


def test_hanging_up_finishes_the_running_turn_and_drops_the_waiting_ones(live):
    from websockets.asyncio.client import connect
    url, turns = live

    async def talk():
        async with connect(url) as ws:
            await ws.recv()
            turns.release.clear()
            for text in ("un", "deux"):
                await ws.send(json.dumps({"type": "TEXT_TURN", "text": text}))
            await asyncio.to_thread(wait_for, lambda: turns.started == ["un"])

    asyncio.run(talk())
    time.sleep(0.3)
    assert turns.finished == []
    turns.release.set()
    wait_for(lambda: turns.finished == ["un"])
    time.sleep(0.3)
    assert turns.started == ["un"]


def test_a_turn_longer_than_the_keep_alive_does_not_drop_the_call(live):
    from websockets.asyncio.client import connect
    url, turns = live

    async def talk():
        async with connect(url, ping_interval=None) as ws:
            await ws.recv()
            turns.release.clear()
            await ws.send(json.dumps({"type": "TEXT_TURN", "text": "long"}))
            end = time.monotonic() + 5
            while time.monotonic() < end:  # the microphone keeps streaming
                await ws.send(SILENCE)
                await asyncio.sleep(0.01)
            turns.release.set()
            return json.loads(await asyncio.wait_for(ws.recv(), 5))

    assert asyncio.run(talk())["type"] == "TURN_COMPLETED"
