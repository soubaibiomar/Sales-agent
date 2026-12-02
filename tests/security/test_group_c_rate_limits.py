"""
Group C follow-up (F-29): shared, tenant-namespaced rate limits.

Report 15 left F-29 open: the voice call-flood limiter was a per-process dictionary (N API
workers = N times the limit) and nothing limited failed authentication per client.
"""
import os
import uuid

import pytest
from fastapi.testclient import TestClient

from src.backend.core.rate_limit import AUTH_FAILURES_PER_IP, RateLimiter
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


@asyncio_test
async def test_redis_down_degrades_to_process_counters():
    class Down:
        def __getattr__(self, name):
            raise ConnectionError("down")
    rl = RateLimiter(client=Down())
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


def test_failed_logins_per_ip_are_capped_and_successes_do_not_count():
    client = TestClient(_auth_app(RateLimiter(client=_Down())))
    ok = {"email": "a@example.com", "password": "right-password"}
    assert all(client.post("/api/v1/auth/login", json=ok).status_code == 200 for _ in range(AUTH_FAILURES_PER_IP + 5))
    bad = {"email": "a@example.com", "password": "wrong"}
    codes = [client.post("/api/v1/auth/login", json=bad).status_code for _ in range(AUTH_FAILURES_PER_IP)]
    assert set(codes) == {401}
    r = client.post("/api/v1/auth/login", json=ok)        # capped: even a correct password waits
    assert r.status_code == 429 and r.headers.get("retry-after") == "300"
    assert client.get("/health").status_code == 200       # other paths unaffected


def test_main_app_registers_the_limiter_inside_security_headers():
    from src.backend.main import app
    from src.backend.core.rate_limit import AuthFailureLimitMiddleware
    names = [m.cls.__name__ for m in app.user_middleware]
    # user_middleware lists the outermost first: headers must wrap the limiter's 429.
    assert names.index("SecurityHeadersMiddleware") < names.index(AuthFailureLimitMiddleware.__name__)
