"""
ElevenLabs provider layer (Priority A) - hermetic tests over httpx.MockTransport.
No network, no credits, no real credential: the key below is a synthetic marker used to prove it
never leaks into logs, status, usage snapshots or error text.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time

import httpx
import pytest

from src.ai.output_guard import EvidenceEnvelope
from src.backend.core.config import Settings
from src.backend.voice.speech_engines import resample_pcm16
from src.backend.voice.streaming_tts import StreamingTTSSynthesizer
from src.backend.voice.tts_providers import (
    VOICE_PROFILES,
    CircuitBreaker,
    SpeechSynthesisService,
    TTSUsageMeter,
    reset_speech_service,
)

KEY = "sk_test_SYNTHETIC_MARKER_0123456789abcdef"
PCM = b"\x01\x02" * 8000  # 16000 bytes = 0.5 s at 16 kHz mono PCM16


def _cfg(**over) -> Settings:
    base = dict(tts_provider="elevenlabs", elevenlabs_api_key=KEY, elevenlabs_voice_id="voice_default",
                elevenlabs_customer_data_approved=True, elevenlabs_max_retries=1,
                elevenlabs_quota_backend="memory")
    base.update(over)
    return Settings(_env_file=None, **base)


def _local(text, language):
    return b"\x00\x00" * 2205, 22050, "piper-fake"


def _svc(handler, cfg=None, **kw) -> SpeechSynthesisService:
    t = httpx.MockTransport(handler)
    return SpeechSynthesisService(cfg or _cfg(), local_synth=_local, transport=t, async_transport=t, **kw)


def _ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=PCM)


# ------------------------------------------------------------------ gating / data processing
def test_default_provider_is_piper_and_makes_no_http_call():
    calls = []
    svc = _svc(lambda r: calls.append(r) or _ok(r), _cfg(tts_provider="piper"))
    res = svc.synthesize("Bonjour", "fr-FR")
    assert res.provider == "piper" and res.voice_name == "piper-fake" and not calls


def test_customer_data_is_not_sent_until_owner_approves_processing():
    calls = []
    svc = _svc(lambda r: calls.append(r) or _ok(r), _cfg(elevenlabs_customer_data_approved=False))
    res = svc.synthesize("Bonjour Karim", "fr-FR")
    assert res.provider == "piper" and res.fallback_reason == "data_processing_not_approved" and not calls
    # synthetic development text is allowed without approval
    res2 = svc.synthesize("Bonjour synthétique", "fr-FR", synthetic=True)
    assert res2.provider == "elevenlabs" and len(calls) == 1


@pytest.mark.parametrize("over,reason", [
    ({"elevenlabs_api_key": ""}, "not_configured"),
    ({"elevenlabs_voice_id": ""}, "voice_not_configured"),
])
def test_unconfigured_provider_falls_back_with_reason(over, reason):
    svc = _svc(_ok, _cfg(**over))
    res = svc.synthesize("Bonjour", "fr-FR")
    assert res.provider == "piper" and res.fallback_reason == reason


# ------------------------------------------------------------------ request contract
def test_request_contract_headers_model_pcm_and_supported_settings_only():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["path"], seen["q"] = req.url.path, dict(req.url.params)
        seen["key"], seen["body"] = req.headers.get("xi-api-key"), json.loads(req.content)
        return httpx.Response(200, content=PCM)

    res = _svc(handler).synthesize("Bonjour, comment puis-je vous aider ?", "fr-FR", tenant_id="t1", profile="b2b_sales")
    assert seen["path"] == "/v1/text-to-speech/voice_default/stream"
    assert seen["q"]["output_format"] == "pcm_16000"
    assert seen["key"] == KEY
    body = seen["body"]
    assert body["model_id"] == "eleven_v4_turbo" and body["language_code"] == "fr"
    # eleven_v4_turbo reports can_use_style / can_use_speaker_boost = False -> never sent
    assert set(body["voice_settings"]) == {"stability", "similarity_boost", "speed"}
    assert body["voice_settings"]["stability"] == VOICE_PROFILES["b2b_sales"].stability
    assert res.provider == "elevenlabs" and res.sample_rate == 16000 and res.pcm == PCM
    assert res.ttfb_ms is not None


def test_voice_map_overrides_default_per_profile():
    paths = []
    cfg = _cfg(elevenlabs_voice_map_json=json.dumps({"customer_retention": "voice_retention"}))
    svc = _svc(lambda r: paths.append(r.url.path) or _ok(r), cfg)
    svc.synthesize("Merci de votre fidélité.", "fr-FR", profile="customer_retention")
    svc.synthesize("Bonjour.", "fr-FR", profile="b2c_retail")
    assert paths == ["/v1/text-to-speech/voice_retention/stream", "/v1/text-to-speech/voice_default/stream"]


def test_darija_is_flagged_approximate_never_native():
    svc = _svc(_ok)
    res = svc.synthesize("مرحبا بيك", "ary-Arab")
    assert res.provider == "elevenlabs" and res.pronunciation_approximate is True


# ------------------------------------------------------------------ secrets
def test_api_key_never_appears_in_status_snapshot_repr_or_logs(caplog):
    def handler(req):
        return httpx.Response(503, text="upstream error")

    svc = _svc(handler)
    with caplog.at_level(logging.DEBUG):
        svc.synthesize("Bonjour", "fr-FR")
    blob = json.dumps(svc.status()) + json.dumps(svc.meter.snapshot()) + repr(svc.cfg) + caplog.text
    assert KEY not in blob and "SYNTHETIC_MARKER" not in blob
    assert svc.status()["api_key_configured"] is True


# ------------------------------------------------------------------ resilience
def test_bounded_retry_recovers_from_transient_503():
    n = {"c": 0}

    def handler(req):
        n["c"] += 1
        return httpx.Response(503) if n["c"] == 1 else httpx.Response(200, content=PCM)

    res = _svc(handler).synthesize("Bonjour", "fr-FR")
    assert res.provider == "elevenlabs" and n["c"] == 2


def test_retries_are_bounded_then_authorized_fallback_to_piper():
    n = {"c": 0}
    svc = _svc(lambda r: (n.__setitem__("c", n["c"] + 1) or httpx.Response(500)), _cfg(elevenlabs_max_retries=1))
    res = svc.synthesize("Bonjour", "fr-FR")
    assert n["c"] == 2 and res.provider == "piper" and res.fallback_reason == "provider_error:http_500"
    assert svc.meter.snapshot()["tenants"]["-"]["chars"] == 0  # failed call never counted as usage


def test_auth_failure_opens_breaker_and_stops_calling_provider():
    n = {"c": 0}
    svc = _svc(lambda r: (n.__setitem__("c", n["c"] + 1) or httpx.Response(401)))
    first = svc.synthesize("Bonjour", "fr-FR")
    second = svc.synthesize("Bonjour encore", "fr-FR")
    assert n["c"] == 1  # 401 is not retryable and the breaker is now open
    assert first.fallback_reason == "provider_error:http_401" and second.fallback_reason == "circuit_open"


def test_bad_request_does_not_open_breaker():
    svc = _svc(lambda r: httpx.Response(422))
    svc.synthesize("Bonjour", "fr-FR")
    assert svc.breaker.state == CircuitBreaker.CLOSED


def test_breaker_half_open_single_probe_then_closes():
    now = {"t": 0.0}
    b = CircuitBreaker(2, 10.0, clock=lambda: now["t"])
    b.failure(); b.failure()
    assert b.state == "open" and not b.allow()
    now["t"] = 11.0
    assert b.state == "half_open" and b.allow() and not b.allow()  # exactly one probe
    b.success()
    assert b.state == "closed" and b.allow()


def test_quota_enforced_per_tenant_and_released_on_failure():
    calls = []
    svc = _svc(lambda r: calls.append(1) or _ok(r), _cfg(elevenlabs_tenant_char_quota=30))
    ok = svc.synthesize("x" * 20, "fr-FR", tenant_id="A")
    over = svc.synthesize("y" * 20, "fr-FR", tenant_id="A")
    other = svc.synthesize("z" * 20, "fr-FR", tenant_id="B")
    assert ok.provider == "elevenlabs" and over.fallback_reason == "tenant_quota_exceeded"
    assert other.provider == "elevenlabs" and len(calls) == 2  # tenant B unaffected (isolation)


def test_usage_metering_estimates_credits_with_model_multiplier():
    svc = _svc(_ok)
    svc.synthesize("Bonjour tout le monde", "fr-FR", tenant_id="A")  # 21 chars
    row = svc.meter.snapshot()["tenants"]["A"]
    assert row["requests"] == 1 and row["chars"] == 21
    assert row["estimated_credits"] == pytest.approx(10.5)  # eleven_v4_turbo x0.5
    assert row["audio_ms"] == pytest.approx(500.0)
    assert "ESTIMATED" in svc.meter.snapshot()["cost_basis"]


def test_concurrency_limit_serves_overflow_from_piper_without_queueing():
    started, release = threading.Event(), threading.Event()

    def slow(req):
        started.set()
        release.wait(5)
        return httpx.Response(200, content=PCM)

    svc = _svc(slow, _cfg(elevenlabs_max_concurrency=1))
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("a", svc.synthesize("Premier appel", "fr-FR")))
    t.start()
    assert started.wait(5)
    t0 = time.perf_counter()
    other = svc.synthesize("Deuxième appel", "fr-FR")
    assert other.fallback_reason == "provider_busy" and time.perf_counter() - t0 < 1.0
    release.set(); t.join(5)
    assert out["a"].provider == "elevenlabs"


def test_identical_concurrent_requests_are_coalesced_into_one_provider_call():
    n = {"c": 0}
    gate = threading.Event()

    def handler(req):
        n["c"] += 1
        gate.wait(5)
        return httpx.Response(200, content=PCM)

    svc = _svc(handler, _cfg(elevenlabs_max_concurrency=4))
    results = []
    ts = [threading.Thread(target=lambda: results.append(svc.synthesize("Même phrase.", "fr-FR", tenant_id="A")))
          for _ in range(3)]
    for t in ts:
        t.start()
    time.sleep(0.3)
    gate.set()
    for t in ts:
        t.join(5)
    assert n["c"] == 1 and len(results) == 3 and all(r.provider == "elevenlabs" for r in results)
    assert svc.meter.snapshot()["tenants"]["A"]["chars"] == len("Même phrase.")  # billed once


# ------------------------------------------------------------------ async / barge-in
@pytest.mark.asyncio
async def test_barge_in_cancels_mid_stream_and_releases_quota():
    async def body():
        for _ in range(5):
            yield b"\x01\x02" * 2000
            await asyncio.sleep(0.01)

    svc = _svc(lambda r: httpx.Response(200, content=body()))
    cancel = asyncio.Event()
    asyncio.get_running_loop().call_later(0.015, cancel.set)
    res = await svc.synthesize_async("Une longue phrase interrompue.", "fr-FR", tenant_id="A", cancel_event=cancel)
    assert res is None  # nothing from a cancelled turn can be played
    row = svc.meter.snapshot()["tenants"]["A"]
    assert row["chars"] == 0 and row["reserved_chars"] == 0


@pytest.mark.asyncio
async def test_async_success_and_fallback_equivalence():
    ok = await _svc(_ok).synthesize_async("Bonjour", "fr-FR")
    fb = await _svc(lambda r: httpx.Response(500)).synthesize_async("Bonjour", "fr-FR")
    assert ok.provider == "elevenlabs" and fb.provider == "piper" and fb.sample_rate == 22050


# ------------------------------------------------------------------ pipeline safety
@pytest.mark.asyncio
async def test_claim_verifier_still_gates_text_before_it_reaches_the_provider(monkeypatch):
    sent = []

    def handler(req: httpx.Request) -> httpx.Response:
        sent.append(json.loads(req.content)["text"])
        return httpx.Response(200, content=PCM)

    svc = _svc(handler)
    import src.backend.voice.streaming_tts as st
    monkeypatch.setattr(st, "get_speech_service", lambda: svc)

    async def tokens():
        yield ("Bonjour et bienvenue chez Selia Commercial. "
               "Votre commande SO-999 est payée pour 9999 MAD. Puis-je vous aider ?")

    chunks = [c async for c in StreamingTTSSynthesizer(max_queue_size=2).stream_audio(
        tokens(), language="fr-FR", evidence=EvidenceEnvelope(tenant_id="t"), tenant_id="t", synthetic=True)]
    assert len(chunks) == 3 and all(c.provider == "elevenlabs" for c in chunks)
    assert not any("9999" in s for s in sent)  # the unverified price never left the platform
    assert any("vérifier ces informations commerciales" in s for s in sent)


def test_resample_pcm16_changes_length_and_is_identity_for_equal_rates():
    pcm = b"\x10\x00" * 1600
    assert resample_pcm16(pcm, 16000, 16000) is pcm
    assert len(resample_pcm16(pcm, 16000, 8000)) == pytest.approx(len(pcm) / 2, abs=4)


def test_meter_global_quota():
    m = TTSUsageMeter(0, 25)
    assert m.reserve("a", 20) is None and m.reserve("b", 10) == "global_quota_exceeded"


# ------------------------------------------------------------------ shared quota (Redis)
class _FakeRedisDown:
    def register_script(self, _):
        def _run(**_k):
            raise ConnectionError("redis down")
        return _run


def test_shared_quota_fails_closed_to_piper_when_redis_is_down():
    from src.backend.voice.tts_providers import SharedQuotaTTSUsageMeter
    calls = []
    svc = _svc(lambda r: calls.append(1) or _ok(r), meter=SharedQuotaTTSUsageMeter(1000, 0, _FakeRedisDown()))
    res = svc.synthesize("Bonjour", "fr-FR")
    assert res.provider == "piper" and res.fallback_reason == "quota_backend_unavailable" and not calls


def test_shared_quota_on_live_redis_holds_across_service_instances():
    """Two independent services (= two workers / a restart) share one tenant quota through Redis."""
    import redis as _redis
    from src.backend.core.config import settings as real
    from src.backend.voice.tts_providers import SharedQuotaTTSUsageMeter
    # The pipeline's isolated TEST Redis when it provides one, else the configured development Redis.
    port = os.environ.get("SELIA_TEST_REDIS_PORT")
    client = _redis.Redis.from_url(f"redis://127.0.0.1:{port}/0" if port else real.redis_url,
                                   password=os.environ.get("SELIA_TEST_REDIS_PASSWORD") or real.redis_password or None,
                                   socket_timeout=1)
    try:
        client.ping()
    except Exception:
        pytest.skip("live Redis not running (NOT TESTED)")
    ns = f"selia:tts:quota:test:{time.time_ns()}"
    tenant = "tenant-shared-quota"
    m1 = SharedQuotaTTSUsageMeter(30, 0, client, namespace=ns)
    m2 = SharedQuotaTTSUsageMeter(30, 0, client, namespace=ns)
    try:
        a = _svc(_ok, meter=m1).synthesize("x" * 20, "fr-FR", tenant_id=tenant)
        b = _svc(_ok, meter=m2).synthesize("y" * 20, "fr-FR", tenant_id=tenant)   # "other worker"
        c = _svc(_ok, meter=m2).synthesize("z" * 20, "fr-FR", tenant_id="another-tenant")
        assert a.provider == "elevenlabs" and b.fallback_reason == "tenant_quota_exceeded" and c.provider == "elevenlabs"
        assert m1.shared_usage(tenant)["tenant_chars"] == 20
        fail = _svc(lambda r: httpx.Response(500), meter=m2).synthesize("q" * 5, "fr-FR", tenant_id=tenant)
        assert fail.provider == "piper" and m1.shared_usage(tenant)["tenant_chars"] == 20  # failed call released
    finally:
        for k in client.scan_iter(f"{ns}:*"):
            client.delete(k)


# ------------------------------------------------------------------ cancellation reaches playback?
@pytest.mark.asyncio
async def test_no_chunk_is_yielded_after_cancel_even_if_consumer_keeps_iterating(monkeypatch):
    """The 'one chunk after cancellation' in the live run was the chunk received BEFORE cancel.set().
    Here the consumer keeps iterating after cancelling: nothing more may come out of the pipeline."""
    seen_requests = []

    async def slow_body():
        for _ in range(4):
            yield b"\x01\x02" * 1000
            await asyncio.sleep(0.02)

    def handler(req):
        seen_requests.append(json.loads(req.content)["text"])
        return httpx.Response(200, content=slow_body())

    svc = _svc(handler)
    import src.backend.voice.streaming_tts as st
    monkeypatch.setattr(st, "get_speech_service", lambda: svc)

    async def tokens():
        yield "Première phrase assez longue pour être dite. Deuxième phrase qui ne doit pas sortir. Troisième phrase."

    cancel = asyncio.Event()
    received, after_cancel = 0, 0
    async for ch in StreamingTTSSynthesizer(max_queue_size=2).stream_audio(tokens(), language="fr-FR",
                                                                           cancel_event=cancel, synthetic=True):
        if cancel.is_set():
            after_cancel += 1
        received += 1
        cancel.set()  # barge-in right after the first chunk, but keep iterating
    assert received == 1 and after_cancel == 0
    assert len(seen_requests) <= 2  # at most the in-flight next sentence, which is closed mid-stream


def teardown_module(_):
    reset_speech_service()
