"""
Group C follow-up (F-29): shared, tenant-namespaced rate limits.

Report 15 left F-29 open: the voice call-flood limiter was a per-process dictionary (N API
workers = N times the limit) and nothing limited failed authentication per client.
"""
import os
import uuid

import pytest
from fastapi.testclient import TestClient

from src.backend.core.rate_limit import (AUTH_FAILURES_PER_IP, AUTH_FAILURES_PER_IP_SUBJECT, RateLimiter,
                                         RateLimitUnavailable)
from src.backend.voice.telephony import CallRateLimitExceededError, VoiceCallRateLimiter

asyncio_test = pytest.mark.asyncio


def _real_redis_limiter():
    """Two RateLimiter instances on the isolated TEST stack's Redis = two API workers."""
    import redis.asyncio as aioredis
    port = os.environ.get("SELIA_TEST_REDIS_PORT", "6379")
    pw = os.environ.get("SELIA_TEST_REDIS_PASSWORD") or os.environ.get("REDIS_PASSWORD") or "redis_dev_password"
    url = f"redis://127.0.0.1:{port}/0"
    env = f"test-{uuid.uuid4().hex[:8]}"
    return [RateLimiter(redis_url=url, password=pw, environment=env,
                        client=aioredis.Redis.from_url(url, password=pw, socket_timeout=2)) for _ in range(2)]


@asyncio_test
async def test_counters_are_shared_across_workers_in_real_redis():
    w1, w2 = _real_redis_limiter()
    key = w1.key("unit", "caller-1", "tenant-a")
    assert key == w2.key("unit", "caller-1", "tenant-a")
    assert await w1.hit(key, 60) == 1
    assert await w2.hit(key, 60) == 2          # the second worker sees the first one's hit
    assert await w1.count(key) == 2
    ttl = await w1._redis().ttl(key)
    assert 0 < ttl <= 60                       # windows expire: Redis stays ephemeral
    assert await w1.acquire_slot(w1.key("slot", "c"), 1, 60) is True
    assert await w2.acquire_slot(w1.key("slot", "c"), 1, 60) is False
    await w1.release_slot(w1.key("slot", "c"))
    assert await w2.acquire_slot(w1.key("slot", "c"), 1, 60) is True
    await w1._redis().delete(key, w1.key("slot", "c"))


def test_keys_are_namespaced_and_never_contain_the_identifier():
    rl = RateLimiter(environment="production", client=object())
    k = rl.key("voice-calls-per-min", "+212600000000", "tenant-a")
    assert k.startswith("selia:rl:production:voice-calls-per-min:tenant-a:")
    assert "212600000000" not in k
    assert rl.key("x", "+212600000000", "tenant-b") != rl.key("x", "+212600000000", "tenant-a")


@asyncio_test
async def test_call_flood_limit_is_shared_per_tenant():
    w1, w2 = _real_redis_limiter()
    lim = VoiceCallRateLimiter(max_concurrent=2, max_calls_per_minute=3)
    await lim.acquire_call_slot_shared("t1", "+212611111111", w1)
    await lim.acquire_call_slot_shared("t1", "+212611111111", w2)
    with pytest.raises(CallRateLimitExceededError, match="Concurrent"):
        await lim.acquire_call_slot_shared("t1", "+212611111111", w1)  # 2 active across workers
    await lim.release_call_slot_shared("t1", "+212611111111", w2)
    with pytest.raises(CallRateLimitExceededError, match="per|minute"):
        await lim.acquire_call_slot_shared("t1", "+212611111111", w1)  # 4th call this minute
    # another tenant's counters are independent
    await lim.acquire_call_slot_shared("t2", "+212611111111", w1)
    # leave the shared dev Redis as found: active-call slots otherwise live for hours
    r = w1._redis()
    stale = [k async for k in r.scan_iter(match=f"selia:rl:{w1._env}:*")]
    if stale:
        await r.delete(*stale)


@asyncio_test
async def test_redis_down_degrades_to_process_counters():
    class Down:
        def __getattr__(self, name):
            raise ConnectionError("down")
    rl = RateLimiter(client=Down(), policy="local_strict", local_processes=1)
    k = rl.key("x", "y")
    assert [await rl.hit(k, 60) for _ in range(3)] == [1, 2, 3]
    assert await rl.acquire_slot(k + "s", 1) is True and await rl.acquire_slot(k + "s", 1) is False


def _auth_app(limiter):
    from fastapi import FastAPI, HTTPException
    from src.backend.core.rate_limit import AuthFailureLimitMiddleware
    app = FastAPI()

    @app.post("/api/v1/auth/login")
    async def login(body: dict):
        if body.get("password") != "right-password":
            raise HTTPException(status_code=401, detail="Invalid email or password")
        return {"access_token": "t"}

    @app.get("/health")
    async def health():
        return {"status": "ALIVE"}
    app.add_middleware(AuthFailureLimitMiddleware, limiter=limiter)
    return app


class _Down:
    def __getattr__(self, name):
        raise ConnectionError("down")


def test_failed_logins_per_ip_and_account_are_capped_and_successes_do_not_count():
    client = TestClient(_auth_app(RateLimiter(client=_Down(), policy="local_strict")))
    ok = {"email": "a@example.com", "password": "right-password"}
    assert all(client.post("/api/v1/auth/login", json=ok).status_code == 200 for _ in range(AUTH_FAILURES_PER_IP + 5))
    bad = {"email": "a@example.com", "password": "wrong"}
    codes = [client.post("/api/v1/auth/login", json=bad).status_code for _ in range(AUTH_FAILURES_PER_IP_SUBJECT)]
    assert set(codes) == {401}
    r = client.post("/api/v1/auth/login", json=ok)        # capped: even a correct password waits
    assert r.status_code == 429 and r.headers.get("retry-after") == "300"
    assert client.get("/health").status_code == 200       # other paths unaffected


def test_shared_network_colleague_is_not_locked_out_by_one_guessed_account():
    """Same client IP (office NAT): guessing one account caps that account from this IP only."""
    client = TestClient(_auth_app(RateLimiter(client=_Down(), policy="local_strict")))
    for _ in range(AUTH_FAILURES_PER_IP_SUBJECT):
        client.post("/api/v1/auth/login", json={"email": "victim@example.com", "password": "guess"})
    assert client.post("/api/v1/auth/login", json={"email": "victim@example.com", "password": "right-password"}).status_code == 429
    r = client.post("/api/v1/auth/login", json={"email": "colleague@example.com", "password": "right-password"})
    assert r.status_code == 200


def test_password_spraying_from_one_ip_hits_the_ip_cap():
    client = TestClient(_auth_app(RateLimiter(client=_Down(), policy="local_strict")))
    codes = [client.post("/api/v1/auth/login", json={"email": f"user{i}@example.com", "password": "Spring2026!"}).status_code
             for i in range(AUTH_FAILURES_PER_IP)]
    assert set(codes) == {401}
    r = client.post("/api/v1/auth/login", json={"email": "fresh@example.com", "password": "right-password"})
    assert r.status_code == 429


def test_body_is_replayed_intact_to_the_endpoint():
    client = TestClient(_auth_app(RateLimiter(client=_Down(), policy="local_strict")))
    assert client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": "right-password"}).json() == {"access_token": "t"}


def test_fail_closed_refuses_authentication_with_503_when_redis_is_down():
    client = TestClient(_auth_app(RateLimiter(client=_Down(), policy="fail_closed")))
    r = client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": "right-password"})
    assert r.status_code == 503 and r.headers.get("retry-after") == "30"
    assert client.get("/health").status_code == 200


@asyncio_test
async def test_fail_closed_refuses_call_admission_and_never_counts_locally():
    rl = RateLimiter(client=_Down(), policy="fail_closed")
    lim = VoiceCallRateLimiter(max_concurrent=5, max_calls_per_minute=20)
    with pytest.raises(RateLimitUnavailable):
        await lim.acquire_call_slot_shared("t1", "+212600000001", rl)
    await lim.release_call_slot_shared("t1", "+212600000001", rl)   # release never raises
    assert rl.degraded_events >= 2 and rl._local_hits == {} and rl._local_slots == {}


def test_production_and_staging_default_to_fail_closed():
    from src.backend.core.config import Settings
    assert Settings(environment="test").effective_rate_limit_policy == "local_strict"
    s = Settings.model_construct(environment="production", rate_limit_redis_failure_policy="")
    assert Settings.effective_rate_limit_policy.fget(s) == "fail_closed"
    s = Settings.model_construct(environment="staging", rate_limit_redis_failure_policy="fail_open")
    assert Settings.effective_rate_limit_policy.fget(s) == "fail_closed"   # unknown values never open


@asyncio_test
async def test_local_strict_divides_every_limit_across_processes():
    rl = RateLimiter(client=_Down(), policy="local_strict", local_processes=4)
    lim = VoiceCallRateLimiter(max_concurrent=8, max_calls_per_minute=20)
    admitted = 0
    for _ in range(10):
        try:
            await lim.acquire_call_slot_shared("t1", "+212600000009", rl)
            admitted += 1
        except CallRateLimitExceededError:
            break
    # 20 calls/min over 4 processes -> 5 per process; 8 concurrent over 4 -> 2 per process
    assert admitted == 2
    assert await rl.acquire_slot(rl.key("s", "x"), 8) is True and await rl.acquire_slot(rl.key("s", "x"), 8) is True
    assert await rl.acquire_slot(rl.key("s", "x"), 8) is False
    k = rl.key("w", "y")
    assert [await rl.hit(k, 60) for _ in range(5)] == [4, 8, 12, 16, 20]


class _Flaky:
    """A Redis client that can be taken down and brought back (restart)."""
    def __init__(self, real):
        self.real, self.up = real, True

    def __getattr__(self, name):
        if not self.up:
            raise ConnectionError("redis restarting")
        return getattr(self.real, name)


@asyncio_test
async def test_recovers_shared_counting_after_redis_restart():
    w1, _ = _real_redis_limiter()
    flaky = _Flaky(w1._redis())
    rl = RateLimiter(redis_url=w1._url, password=w1._password, environment=w1._env, client=flaky, policy="fail_closed")
    k = rl.key("restart", "c")
    assert await rl.hit(k, 60) == 1
    flaky.up = False
    with pytest.raises(RateLimitUnavailable):
        await rl.hit(k, 60)
    flaky.up = True
    assert await rl.hit(k, 60) == 2 and rl._degraded_logged is False
    await w1._redis().delete(k)


def test_main_app_registers_the_limiter_inside_security_headers():
    from src.backend.main import app
    from src.backend.core.rate_limit import AuthFailureLimitMiddleware
    names = [m.cls.__name__ for m in app.user_middleware]
    # user_middleware lists the outermost first: headers must wrap the limiter's 429.
    assert names.index("SecurityHeadersMiddleware") < names.index(AuthFailureLimitMiddleware.__name__)
