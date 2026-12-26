"""
Open voice streams must not use up what everybody shares (audit of 2026-12-26: 29 silent streams of one user held every
database connection, and all tenants got 503):

  1. a stream that waits, listens, thinks or speaks holds no database connection;
  2. a turn that another turn overtook while the model wrote is redone, not lost;
  3. a silent stream is closed, but never during a turn;
  4. a user and a tenant can only have so many streams open, over all API processes.
"""
import asyncio
import os
import threading
import time
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.websockets import WebSocketDisconnect

import src.backend.api.voice as voice_api
import src.backend.sales_intel.responder as responder
from src.backend.core.config import settings
from src.backend.core.database import bind_tenant_per_transaction, get_db_session, release_connection
from src.backend.core.rate_limit import RateLimiter
from src.backend.main import app
from src.backend.models.entities import VoiceSession, VoiceTranscript
from src.backend.voice.audio_pipeline import AudioChunk
from src.backend.voice.multilingual_voice import MultilingualVoiceEngine
from src.backend.voice.service import VoiceSessionService
from src.backend.voice.session_tokens import issue_voice_session_token, verify_voice_session_token
from tests.sales_intel.test_ssi_postgres_reliability import APP_ASYNC, _pg_available, pg_env
from tests.voice.test_voice_websocket_streaming import _create_session_via_api, _ws_test_engine

pytestmark = pytest.mark.timeout(60)
OPEN_QUESTION = "Racontez-moi une histoire sur votre entreprise"  # no rule answers it: the model does


# ---------------------------------------------------------------- 1. connections
def test_the_steps_of_a_turn_hold_no_connection(monkeypatch):
    if not _pg_available():
        pytest.skip("PostgreSQL not reachable")
    seen = {}

    async def scenario():
        async with pg_env() as (_engine, (tenant,)):
            engine = create_async_engine(APP_ASYNC, pool_size=1, max_overflow=0, pool_timeout=2)

            def note(step):
                seen[step] = engine.sync_engine.pool.checkedout()

            async def model(*_a, **_k):
                note("model")
                return {"status": "SUCCESS", "content": '{"reply": "Bonjour, je suis Selia."}'}
            monkeypatch.setattr(responder, "_gateway_llm", model)
            monkeypatch.setattr(MultilingualVoiceEngine, "transcribe_audio_chunk",
                                lambda *_a, **_k: note("recognition") or {"text": OPEN_QUESTION})
            monkeypatch.setattr(MultilingualVoiceEngine, "synthesize_speech",
                                lambda *_a, **_k: note("synthesis") or (AudioChunk(b"\0" * 640), {}))
            try:
                async with async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)() as db:
                    bind_tenant_per_transaction(db, tenant)
                    service = VoiceSessionService(db)
                    session = await service.create_session(tenant_id=tenant)
                    await release_connection(db)
                    note("waiting")
                    for turn in (1, 2):  # the tenant is bound again after every release, or RLS would hide the session
                        done = await service.process_turn(tenant, session.session_id, audio_chunk=AudioChunk(b"\0" * 640))
                        assert done["turn_index"] == turn
                    await release_connection(db)
                    rows = (await db.execute(select(VoiceTranscript.turn_index, VoiceTranscript.raw_text)
                                             .order_by(VoiceTranscript.turn_index))).all()
                    assert rows == [(1, OPEN_QUESTION), (2, OPEN_QUESTION)]
            finally:
                await engine.dispose()
    asyncio.run(scenario(), loop_factory=asyncio.SelectorEventLoop)
    assert seen == {"waiting": 0, "recognition": 0, "model": 0, "synthesis": 0}


# ---------------------------------------------------------------- 2. overtaken turn
def test_a_turn_overtaken_during_the_model_call_is_redone_and_not_lost(monkeypatch):
    if not _pg_available():
        pytest.skip("PostgreSQL not reachable")

    async def scenario():
        async with pg_env() as (engine, (tenant,)):
            factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
            asked, thinking, answer = [], asyncio.Event(), asyncio.Event()

            async def model(*_a, **_k):
                asked.append(1)
                if len(asked) == 1:  # only the first turn has to wait
                    thinking.set()
                    await answer.wait()
                return {"status": "SUCCESS", "content": '{"reply": "Bonjour, je suis Selia."}'}
            monkeypatch.setattr(responder, "_gateway_llm", model)
            monkeypatch.setattr(MultilingualVoiceEngine, "synthesize_speech", lambda *_a, **_k: (AudioChunk(b"\0" * 640), {}))

            async def turn(text, session_id):
                async with factory() as db:
                    bind_tenant_per_transaction(db, tenant)
                    result = await VoiceSessionService(db).process_turn(tenant, session_id, input_text=text)
                    await release_connection(db)
                    return result["turn_index"]
            async with factory() as db:
                bind_tenant_per_transaction(db, tenant)
                session_id = (await VoiceSessionService(db).create_session(tenant_id=tenant)).session_id
                await release_connection(db)
            slow = asyncio.create_task(turn(OPEN_QUESTION, session_id))
            await asyncio.wait_for(thinking.wait(), 10)
            # The row lock is free while the model writes, so this one does not wait for it.
            assert await asyncio.wait_for(turn("Mon budget est de 2000 dirhams.", session_id), 10) == 1
            answer.set()
            assert await asyncio.wait_for(slow, 10) == 2
            async with factory() as db:
                bind_tenant_per_transaction(db, tenant)
                row = (await db.execute(select(VoiceSession).where(VoiceSession.session_id == session_id))).scalar_one()
                state = row.metadata_json["sales_state"]
                assert (row.turns_count, state["turn"], state["slots"]["budget"]["status"]) == (2, 2, "EXPLICIT")
            assert len(asked) == 2  # once per turn: the redone turn keeps the reply it had
    asyncio.run(scenario(), loop_factory=asyncio.SelectorEventLoop)


# ---------------------------------------------------------------- streams over the real endpoint
class NoRedis:
    async def eval(self, *_a):
        raise ConnectionError("no redis here")

    zrem = eval


class Streams:
    def __init__(self, monkeypatch):
        self.engine, self.keeper = _ws_test_engine("c16_streams")
        self.connections = 0
        event.listen(self.engine.sync_engine, "checkout", lambda *_a: self._count(1))
        event.listen(self.engine.sync_engine, "checkin", lambda *_a: self._count(-1))
        factory = async_sessionmaker(self.engine, expire_on_commit=False, class_=AsyncSession)

        async def _db():
            async with factory() as session:
                yield session
        app.dependency_overrides[get_db_session] = _db
        self.client = TestClient(app)
        self.limiter = RateLimiter(client=NoRedis(), policy="local_strict", local_processes=1)
        monkeypatch.setattr(voice_api, "get_rate_limiter", lambda: self.limiter)
        self.release = threading.Event()
        self.release.set()

        async def turn(_service, **kw):
            while not self.release.is_set():
                await asyncio.sleep(0.01)
            return {"turn_index": 1, "user_transcript": kw.get("input_text"), "agent_response_text": "Bonjour"}
        monkeypatch.setattr(VoiceSessionService, "process_turn", turn)

    def _count(self, n):
        self.connections += n

    def session(self, tenant="t_streams"):
        return _create_session_via_api(self.client, tenant)

    def open(self, session, user=None, tenant="t_streams"):
        session_id, token = session
        if user:
            token = issue_voice_session_token(tenant, session_id, user_id=user)
        return self.client.websocket_connect(f"/api/v1/voice/ws/{session_id}?token={token}")

    def refused(self, *args, **kw):
        with pytest.raises(WebSocketDisconnect) as refusal:
            with self.open(*args, **kw) as ws:
                ws.receive_json()
        return refusal.value.code


@pytest.fixture
def streams(monkeypatch):
    s = Streams(monkeypatch)
    yield s
    s.release.set()
    app.dependency_overrides.clear()
    asyncio.run(s.engine.dispose())
    s.keeper.close()


def closed_with(ws):
    while True:
        message = ws.receive()
        if message["type"] == "websocket.close":
            return message["code"]


def test_an_open_stream_holds_no_connection_between_messages(streams):
    with streams.open(streams.session()) as ws:
        assert ws.receive_json()["type"] == "SESSION_INITIALIZED"
        assert streams.connections == 0
        for sent, answered in (({"type": "TEXT_TURN", "text": "prix ?"}, "TURN_COMPLETED"),
                               ({"type": "REQUEST_OTP"}, "OTP_UNAVAILABLE"),
                               ({"type": "VERIFY_CALLER", "otp_code": "000000"}, "CALLER_VERIFIED")):
            ws.send_json(sent)
            assert ws.receive_json()["type"] == answered
            ws.send_json({"type": "PING"})
            assert ws.receive_json()["type"] == "PONG"
            end = time.monotonic() + 5  # the release follows the answer
            while streams.connections and time.monotonic() < end:
                time.sleep(0.01)
            assert streams.connections == 0, sent


# ---------------------------------------------------------------- 3. idle streams
def test_a_silent_stream_is_closed_but_not_during_a_turn(streams, monkeypatch):
    monkeypatch.setattr(settings, "voice_ws_idle_timeout_seconds", 0.4)
    session = streams.session()
    with streams.open(session) as ws:
        ws.receive_json()
        for _ in range(4):  # 0.8 s in all: any message keeps the stream open
            time.sleep(0.2)
            ws.send_json({"type": "PING"})
            assert ws.receive_json()["type"] == "PONG"
        streams.release.clear()
        ws.send_json({"type": "TEXT_TURN", "text": "une longue question"})
        time.sleep(1.2)  # three times the limit
        streams.release.set()
        assert ws.receive_json()["type"] == "TURN_COMPLETED"
        started = time.monotonic()
        assert closed_with(ws) == 1008
        assert time.monotonic() - started < 3
    assert not streams.limiter._local_leases  # and its places are free again


def test_the_default_limit_is_longer_than_a_pause_and_the_longest_turn():
    assert type(settings).model_fields["voice_ws_idle_timeout_seconds"].default >= 120


# ---------------------------------------------------------------- 4. how many streams
def test_a_user_has_a_limited_number_of_streams(streams, monkeypatch):
    monkeypatch.setattr(settings, "voice_ws_max_per_user", 2)
    monkeypatch.setattr(settings, "voice_ws_max_per_tenant", 3)
    session, other = streams.session(), streams.session("t_other")
    with streams.open(session, "amina") as first, streams.open(session, "amina") as second:
        first.receive_json(), second.receive_json()
        for _ in range(3):
            assert streams.refused(session, "amina") == 4429
        with streams.open(session, "bilal") as third:  # refused attempts used none of the tenant's places
            third.receive_json()
            assert streams.refused(session, "carim") == 4429  # the tenant is full
            with streams.open(other, "amina", tenant="t_other") as elsewhere:
                assert elsewhere.receive_json()["type"] == "SESSION_INITIALIZED"
        first.close()
        end = time.monotonic() + 5
        while sum(map(len, streams.limiter._local_leases.values())) > 2 and time.monotonic() < end:
            time.sleep(0.01)
        with streams.open(session, "amina") as again:
            assert again.receive_json()["type"] == "SESSION_INITIALIZED"
    assert not streams.limiter._local_leases


def test_the_session_token_names_the_user_who_opened_it(streams):
    _session_id, token = streams.session()
    assert verify_voice_session_token(token).user_id == "u_ws_staff"


def test_without_redis_no_stream_is_let_in_unmetered(streams):
    streams.limiter.policy = "fail_closed"
    assert streams.refused(streams.session()) == 1013


def test_places_are_shared_by_processes_renewed_and_freed_after_a_crash():
    """Real Redis, two limiters = two API processes."""
    import redis.asyncio as aioredis
    url = f"redis://127.0.0.1:{os.environ.get('SELIA_TEST_REDIS_PORT', '6379')}/0"
    password = os.environ.get("SELIA_TEST_REDIS_PASSWORD") or os.environ.get("REDIS_PASSWORD") or "redis_dev_password"

    async def scenario():
        clients = [aioredis.Redis.from_url(url, password=password, socket_timeout=2) for _ in range(2)]
        try:
            await clients[0].ping()
        except Exception:  # noqa: BLE001
            return "no redis"
        one, two = (RateLimiter(client=c, policy="fail_closed", environment=f"test-{uuid.uuid4().hex[:8]}") for c in clients)
        two._env = one._env
        key = one.key("voice-ws-user", "amina", "t1")
        try:
            taken = await asyncio.gather(*[limiter.acquire_lease(key, f"{i}-{n}", 5, 60)
                                           for n, limiter in enumerate((one, two)) for i in range(10)])
            assert taken.count(True) == 5
            held = (await clients[0].zrange(key, 0, -1))[0].decode()
            assert await two.acquire_lease(key, held, 5, 60)  # renewing works when full
            await one.release_lease(key, held)
            assert await two.acquire_lease(key, "new", 5, 60) and not await one.acquire_lease(key, "newer", 5, 60)
            await clients[0].delete(key)
            assert await one.acquire_lease(key, "crashed", 2, 1)
            attempts = 0
            while not (await one.acquire_lease(key, "alive", 2, 60) and await two.acquire_lease(key, "next", 2, 1)):
                attempts += 1  # neither asking again nor a stream that goes on may keep the dead one's place
                assert attempts < 30
                await asyncio.sleep(0.1)
            assert attempts
        finally:
            await clients[0].delete(key)
            for c in clients:
                await c.aclose()
    if asyncio.run(scenario()) == "no redis":
        pytest.skip("Redis not reachable")
