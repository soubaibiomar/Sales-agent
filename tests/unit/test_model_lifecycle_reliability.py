"""
Model lifecycle reliability (local pipeline follow-up, 2026-12-02).

Deterministic tests with a scripted Ollama (httpx.MockTransport): every failure path must
release its lease, no stale reservation may block the next request, model preparation goes
through the same lease/mutual-exclusion path as generation, and the load phase is timed
separately from generation. Real-GPU timings are measured by scripts/local/checks/ollama_probe.py.
"""
import asyncio
import json
import time

import httpx
import pytest

import src.ai.providers.ollama_provider as op
from src.ai.model_lifecycle import ModelLifecycleManager, VRAMEvictionConflictError, VoiceModelSafetyError

M4, M9 = "qwen3.5:4b", "qwen3.5:9b-q4_K_M"
pytestmark = pytest.mark.filterwarnings("ignore::pytest.PytestWarning")
asyncio_test = pytest.mark.asyncio


class FakeOllama:
    """Scripted Ollama: tracks residency like the real one, with injectable delays/failures."""

    def __init__(self):
        self.resident = set()
        self.load_delay = 0.0
        self.gen_delay = 0.0
        self.down = False
        self.fail_load = False
        self.stream_tokens = ["Bon", "jour", "."]
        self.token_delay = 0.0
        self.calls = []
        self.max_coresident = 0

    async def handler(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        path = request.url.path
        if path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": m, "size": 100, "size_vram": 100} for m in self.resident]})
        body = json.loads(request.content or b"{}")
        model = body.get("model")
        self.calls.append((path, model, body.get("prompt"), body.get("keep_alive")))
        if path == "/api/generate" and body.get("keep_alive") == 0 and "prompt" not in body:
            self.resident.discard(model)
            return httpx.Response(200, json={"done": True})
        if model not in self.resident:  # load
            if self.fail_load:
                return httpx.Response(500, json={"error": "model load failed: out of memory"})
            await asyncio.sleep(self.load_delay)
            self.resident.add(model)
            self.max_coresident = max(self.max_coresident, len({m for m in self.resident if m in (M4, M9)}))
        if body.get("prompt") == "":
            return httpx.Response(200, json={"done": True, "load_duration": int(self.load_delay * 1e9)})
        await asyncio.sleep(self.gen_delay)
        if body.get("stream"):
            async def gen():
                for t in self.stream_tokens:
                    await asyncio.sleep(self.token_delay)
                    yield (json.dumps({"response": t, "done": False}) + "\n").encode()
                yield (json.dumps({"response": "", "done": True}) + "\n").encode()
            return httpx.Response(200, content=gen())
        if path == "/api/chat":
            return httpx.Response(200, json={"message": {"tool_calls": []}})
        return httpx.Response(200, json={"response": "Rabat.", "eval_count": 2, "done": True})


@pytest.fixture
def env(monkeypatch, tmp_path):
    fake = FakeOllama()
    mgr = ModelLifecycleManager(ollama_url="http://ollama.test", lock_path=str(tmp_path / "vram.lock"))
    mgr._lease_file = str(tmp_path / "leases.json")
    # Synchronous lifecycle calls (/api/ps, keep_alive 0) see the same fake state.
    monkeypatch.setattr(mgr, "get_running_ollama_models",
                        lambda: [{"name": m, "size": 100, "size_vram": 100} for m in fake.resident])

    def evict(model_name, verify=True, force=False):
        if mgr.get_active_lease_count(model_name) > 0 and not force:
            raise VRAMEvictionConflictError(f"{model_name} leased")
        fake.resident.discard(model_name)
        if mgr.active_gpu_model == model_name:
            mgr.active_gpu_model = None
        return True
    monkeypatch.setattr(mgr, "evict_gpu_model", evict)
    monkeypatch.setattr(op, "lifecycle_manager", mgr)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(op.httpx, "AsyncClient",
                        lambda *a, **kw: real_client(*a, transport=httpx.MockTransport(fake.handler), **kw))
    return fake, mgr, op.OllamaProvider(base_url="http://ollama.test")


def no_leases(mgr):
    return mgr.get_active_lease_count(M4) == 0 and mgr.get_active_lease_count(M9) == 0


# 1 + 2: cold start loads explicitly, measured apart from generation
@asyncio_test
async def test_cold_4b_load_is_explicit_and_measured(env):
    fake, mgr, p = env
    fake.load_delay = 0.2
    r = await p.generate("capitale ?", model=M4)
    assert r["metrics"]["cold_load"] is True and r["metrics"]["load_ms"] >= 150
    assert fake.calls[0][2] == ""  # first call is the empty-prompt load, not the generation
    assert no_leases(mgr)


# 3: warm generation skips the load
@asyncio_test
async def test_warm_4b_generation_has_no_load(env):
    fake, mgr, p = env
    fake.resident.add(M4)
    r = await p.generate("capitale ?", model=M4)
    assert r["metrics"]["cold_load"] is False and r["metrics"]["load_ms"] == 0
    assert [c[2] for c in fake.calls] == ["capitale ?"]


# 4 + 5: 4B -> 9B -> 4B, never co-resident, 9B evicted after its task
@asyncio_test
async def test_4b_9b_4b_transition_never_coresident(env):
    fake, mgr, p = env
    await p.generate("a", model=M4)
    await p.generate("b", model=M9)
    assert M9 not in fake.resident
    await p.generate("c", model=M4)
    assert fake.max_coresident == 1 and fake.resident == {M4} and no_leases(mgr)


# 6: streaming interruption releases the lease
@asyncio_test
async def test_stream_interrupted_by_consumer_releases_lease(env):
    fake, mgr, p = env
    fake.resident.add(M4)
    gen = p.stream("hi", model=M4)
    assert await gen.__anext__() == "Bon"
    assert mgr.get_active_lease_count(M4) == 1
    await gen.aclose()  # caller hangs up / barge-in
    assert no_leases(mgr)


# 7: inference timeout (end-to-end deadline, not only per-read) releases the lease
@asyncio_test
async def test_generation_timeout_releases_lease(env):
    fake, mgr, p = env
    fake.resident.add(M4)
    fake.gen_delay = 2.0
    t0 = time.monotonic()
    with pytest.raises(op.ModelUnavailableError):
        await p.generate("x", model=M4, timeout=0.3)
    assert time.monotonic() - t0 < 1.5 and no_leases(mgr)


@asyncio_test
async def test_trickling_stream_hits_end_to_end_deadline(env):
    fake, mgr, p = env
    fake.resident.add(M4)
    fake.stream_tokens = ["a"] * 50
    fake.token_delay = 0.05  # each chunk is within the read timeout; the whole is not
    with pytest.raises(op.ModelUnavailableError, match="end-to-end deadline"):
        async for _ in p.stream("x", model=M4, timeout=0.5):
            pass
    assert no_leases(mgr)


# 8: Ollama down fails fast and leaves nothing behind
@asyncio_test
async def test_ollama_unavailable_fails_fast(env):
    fake, mgr, p = env
    fake.down = True
    t0 = time.monotonic()
    with pytest.raises(op.ModelUnavailableError, match="unreachable"):
        await p.generate("x", model=M4)
    assert time.monotonic() - t0 < 5 and no_leases(mgr)
    assert await p.warm_up() is False and no_leases(mgr)


# 9: model load failure is reported as a load failure
@asyncio_test
async def test_model_load_failure(env):
    fake, mgr, p = env
    fake.fail_load = True
    with pytest.raises(op.ModelUnavailableError, match="Loading qwen3.5:4b failed"):
        await p.generate("x", model=M4)
    assert no_leases(mgr) and M4 not in fake.resident


# 10: concurrent interactive requests share the resident 4B; all leases released
@asyncio_test
async def test_concurrent_requests(env):
    fake, mgr, p = env
    fake.gen_delay = 0.05
    results = await asyncio.gather(*[p.generate(f"q{i}", model=M4) for i in range(8)])
    assert len(results) == 8 and no_leases(mgr) and fake.max_coresident == 1


# 11: voice during background 9B: refused at once (never waits behind 9B), 9B unharmed
@asyncio_test
async def test_voice_turn_during_background_9b_fails_fast(env):
    fake, mgr, p = env
    fake.gen_delay = 0.5
    bg = asyncio.create_task(p.generate("long analysis", model=M9))
    await asyncio.sleep(0.1)
    assert mgr.get_active_lease_count(M9) == 1
    t0 = time.monotonic()
    with pytest.raises(VRAMEvictionConflictError):
        await p.generate("bonjour", model=M4, channel="voice")
    assert time.monotonic() - t0 < 1.0
    with pytest.raises(VoiceModelSafetyError):
        await p.generate("x", model=M9, channel="voice")
    r = await bg
    assert r["content"] and no_leases(mgr)


# 12: recovery after a failure: the next request succeeds normally
@asyncio_test
async def test_recovery_after_failure(env):
    fake, mgr, p = env
    fake.down = True
    with pytest.raises(op.ModelUnavailableError):
        await p.generate("x", model=M4)
    fake.down = False
    r = await p.generate("x", model=M4)
    assert r["content"] == "Rabat." and no_leases(mgr)


# Warm-up must not bypass mutual exclusion or leases
@asyncio_test
async def test_warm_up_cannot_load_4b_while_9b_is_leased(env):
    fake, mgr, p = env
    fake.resident.add(M9)
    with mgr.generation_lease(M9, ttl_s=300):
        assert await p.warm_up() is False
        assert M4 not in fake.resident and M9 in fake.resident
    assert await p.warm_up() is True
    assert fake.resident == {M4} and no_leases(mgr)


# Cross-process lease lifetime covers the request deadline (was a fixed 60 s)
def test_long_9b_lease_is_not_treated_as_expired(tmp_path, monkeypatch):
    mgr = ModelLifecycleManager(lock_path=str(tmp_path / "l.lock"))
    mgr._lease_file = str(tmp_path / "leases.json")
    other = ModelLifecycleManager(lock_path=str(tmp_path / "l.lock"))  # another process' view
    other._lease_file = mgr._lease_file
    mgr.acquire_inference_lease(M9, ttl_s=300)
    later = time.time() + 120  # 2 minutes into a 9B generation
    monkeypatch.setattr(time, "time", lambda: later)
    assert other.get_active_lease_count(M9) == 1
    monkeypatch.setattr(time, "time", lambda: later + 400)  # crashed holder: expires on its own
    assert other.get_active_lease_count(M9) == 0


def test_prepare_and_lease_are_one_step(tmp_path, monkeypatch):
    """No window between preparing a model and leasing it: inside the slot the lease exists."""
    mgr = ModelLifecycleManager(lock_path=str(tmp_path / "l.lock"))
    mgr._lease_file = str(tmp_path / "leases.json")
    monkeypatch.setattr(mgr, "get_running_ollama_models", lambda: [])
    with mgr.inference_slot(M4, ttl_s=60) as actual:
        assert actual == M4 and mgr.get_active_lease_count(M4) == 1
    assert mgr.get_active_lease_count(M4) == 0


# 13: interactive priority without unsafe eviction: background 9B is not admitted while
# interactive traffic is recent; nothing resident is evicted to make room.
@asyncio_test
async def test_background_9b_deferred_behind_recent_interactive_turn(env, monkeypatch):
    from src.ai.model_lifecycle import ReasoningDeferredError
    fake, mgr, p = env
    monkeypatch.setenv("SALES_AI_INTERACTIVE_GRACE_S", "30")
    await p.generate("bonjour", model=M4, channel="voice")
    assert M4 in fake.resident
    with pytest.raises(ReasoningDeferredError):
        await p.generate("long analysis", model=M9, channel="background")
    assert fake.resident == {M4} and no_leases(mgr)          # 4B kept, nothing loaded
    monkeypatch.setenv("SALES_AI_INTERACTIVE_GRACE_S", "0")
    r = await p.generate("long analysis", model=M9, channel="background")
    assert r["model"] == M9 and M9 not in fake.resident and no_leases(mgr)   # evicted after use


@asyncio_test
async def test_background_9b_deferred_while_interactive_lease_in_flight(env, monkeypatch):
    from src.ai.model_lifecycle import ReasoningDeferredError
    fake, mgr, p = env
    monkeypatch.setenv("SALES_AI_INTERACTIVE_GRACE_S", "0")
    fake.gen_delay = 0.4
    fg = asyncio.create_task(p.generate("bonjour", model=M4, channel="voice"))
    await asyncio.sleep(0.1)
    with pytest.raises(ReasoningDeferredError):
        await p.generate("analysis", model=M9, channel="background")
    assert (await fg)["content"] and no_leases(mgr)


# 14: through the gateway, a voice turn during 9B is a controlled BUSY answer, not a
# success, not a fabricated reply and not a cloud fallback.
@asyncio_test
async def test_gateway_reports_busy_for_voice_turn_during_9b(env, monkeypatch):
    from src.ai.model_gateway import ModelGateway, ModelGatewayRequest
    fake, mgr, p = env
    gw = ModelGateway()
    gw.local_provider = p

    class NoFallback:
        async def generate(self, **kw):
            raise AssertionError("fallback must not be used for GPU contention")
    gw.fallback_provider = NoFallback()
    fake.gen_delay = 0.5
    bg = asyncio.create_task(p.generate("long analysis", model=M9))
    await asyncio.sleep(0.1)
    res = await gw.generate(ModelGatewayRequest(tenant_id="t1", prompt="bonjour", model=M4, channel="voice"))
    assert res.status == "BUSY" and res.completion_tokens == 0 and "instant" in res.content
    assert (await bg)["content"] and no_leases(mgr)
    monkeypatch.setenv("SALES_AI_INTERACTIVE_GRACE_S", "30")
    mgr.mark_interactive_activity()
    deferred = await gw.generate(ModelGatewayRequest(tenant_id="t1", prompt="x", model=M9, channel="background"))
    assert deferred.status == "DEFERRED" and deferred.content == "" and no_leases(mgr)


def test_gateway_forwards_channel_to_the_provider():
    from src.ai.model_gateway import ModelGatewayRequest
    assert ModelGatewayRequest(tenant_id="t", prompt="p", channel="voice").channel == "voice"
