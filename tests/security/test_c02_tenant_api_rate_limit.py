"""
Phase C02 — Per-Tenant General API Rate Limiting Tests (F-29 completion).

Verifies:
1. Authenticated requests on `/api/v1/*` are metered per cryptographically verified
   tenant_id and return `X-RateLimit-Limit` and `X-RateLimit-Remaining`.
2. Exceeding the tenant's per-window quota returns HTTP 429 with `Retry-After`
   and preserves SecurityHeadersMiddleware headers (CSP, X-Frame-Options, HSTS).
3. Tenant A hitting its quota does NOT throttle Tenant B.
4. Client-supplied `X-Tenant-ID` cannot evade Tenant A's quota or consume Tenant B's quota.
5. Under `fail_closed` policy, a Redis outage returns HTTP 503 + `Retry-After`.
"""
from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from src.backend.core.config import settings
from src.backend.core.database import AsyncSessionLocal, init_db
from src.backend.core.rate_limit import FAIL_CLOSED, LOCAL_STRICT, RateLimiter, reset_rate_limiter_for_tests
from src.backend.core.security import SecurityService
from src.backend.main import app
from src.backend.models.entities import Tenant, User


class _AlwaysFailRedis:
    async def eval(self, *args, **kwargs):
        raise ConnectionError("redis down")

    async def get(self, *args, **kwargs):
        raise ConnectionError("redis down")


async def _seed_user(tenant_id: str, user_id: str) -> None:
    async with AsyncSessionLocal() as session:
        if not await session.get(Tenant, tenant_id):
            session.add(
                Tenant(
                    id=tenant_id,
                    name=f"Tenant {tenant_id}",
                    slug=f"slug-{tenant_id}-{uuid.uuid4().hex[:6]}",
                    is_active=True,
                )
            )
        if not await session.get(User, user_id):
            session.add(
                User(
                    id=user_id,
                    tenant_id=tenant_id,
                    email=f"{user_id}@example.test",
                    hashed_password="pbkdf2_sha256$600000$00$00",
                    full_name=f"User {user_id}",
                    is_active=True,
                    mfa_enabled=False,
                )
            )
        await session.commit()


def _token(tenant_id: str, user_id: str) -> str:
    tok, _jti, _exp = SecurityService.create_access_token(
        user_id=user_id,
        tenant_id=tenant_id,
        email=f"{user_id}@example.test",
        roles=["sales_rep"],
        permissions=[],
        mfa_verified=False,
    )
    return tok


@pytest_asyncio.fixture(autouse=True)
async def _setup_db():
    await init_db()


@pytest.mark.asyncio
async def test_per_tenant_api_rate_limit_enforces_429_and_isolates_tenants(monkeypatch):
    t_a = f"rl-a-{uuid.uuid4().hex[:8]}"
    u_a = f"u-a-{uuid.uuid4().hex[:8]}"
    t_b = f"rl-b-{uuid.uuid4().hex[:8]}"
    u_b = f"u-b-{uuid.uuid4().hex[:8]}"
    await _seed_user(t_a, u_a)
    await _seed_user(t_b, u_b)

    limiter = RateLimiter(client=_AlwaysFailRedis(), policy=LOCAL_STRICT, local_processes=1)
    reset_rate_limiter_for_tests(limiter)
    monkeypatch.setattr(settings, "api_rate_limit_per_tenant_per_minute", 3)
    monkeypatch.setattr(settings, "api_rate_limit_window_seconds", 60)

    tok_a = _token(t_a, u_a)
    tok_b = _token(t_b, u_b)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for expected_rem in ("2", "1", "0"):
            r = await client.get("/api/v1/mlops/overview", headers={"Authorization": f"Bearer {tok_a}"})
            assert r.status_code != 429
            assert r.headers.get("x-ratelimit-limit") == "3"
            assert r.headers.get("x-ratelimit-remaining") == expected_rem

        # 4th request for Tenant A -> 429 with Retry-After and security headers
        r4 = await client.get("/api/v1/mlops/overview", headers={"Authorization": f"Bearer {tok_a}"})
        assert r4.status_code == 429
        assert r4.headers.get("retry-after") == "60"
        assert r4.headers.get("x-frame-options") == "DENY"
        assert "content-security-policy" in r4.headers

        # Tenant A attempting to spoof X-Tenant-ID=t_b STILL gets 429 (keyed by verified JWT tenant)
        r_spoof = await client.get(
            "/api/v1/mlops/overview",
            headers={"Authorization": f"Bearer {tok_a}", "X-Tenant-ID": t_b},
        )
        assert r_spoof.status_code == 429

        # Tenant B is completely unaffected
        r_b = await client.get("/api/v1/mlops/overview", headers={"Authorization": f"Bearer {tok_b}"})
        assert r_b.status_code != 429
        assert r_b.headers.get("x-ratelimit-remaining") == "2"


@pytest.mark.asyncio
async def test_per_tenant_api_rate_limit_fails_closed_when_redis_down(monkeypatch):
    t_fc = f"rl-fc-{uuid.uuid4().hex[:8]}"
    u_fc = f"u-fc-{uuid.uuid4().hex[:8]}"
    await _seed_user(t_fc, u_fc)

    limiter = RateLimiter(client=_AlwaysFailRedis(), policy=FAIL_CLOSED, local_processes=1)
    reset_rate_limiter_for_tests(limiter)
    monkeypatch.setattr(settings, "api_rate_limit_per_tenant_per_minute", 10)

    tok = _token(t_fc, u_fc)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/api/v1/mlops/overview", headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 503
        assert r.headers.get("retry-after") == "30"
        assert r.headers.get("x-frame-options") == "DENY"


def _live_redis_pair():
    import os
    import redis.asyncio as aioredis
    port = os.environ.get("SELIA_TEST_REDIS_PORT", "6379")
    pw = os.environ.get("SELIA_TEST_REDIS_PASSWORD") or os.environ.get("REDIS_PASSWORD") or "redis_dev_password"
    url = f"redis://127.0.0.1:{port}/0"
    env = f"c02-live-{uuid.uuid4().hex[:8]}"
    return (
        RateLimiter(redis_url=url, password=pw, environment=env, policy=FAIL_CLOSED,
                    client=aioredis.Redis.from_url(url, password=pw, socket_timeout=2)),
        RateLimiter(redis_url=url, password=pw, environment=env, policy=FAIL_CLOSED,
                    client=aioredis.Redis.from_url(url, password=pw, socket_timeout=2)),
    )


@pytest.mark.asyncio
async def test_real_redis_multi_worker_concurrency_window_expiry_and_unauth_isolation(monkeypatch):
    """
    Task 01 real Redis runtime verification:
    - Two independent worker RateLimiter instances sharing real Redis
    - Concurrent request bursts (10 parallel requests against limit=6 -> 6 allowed, 4x 429)
    - Unauthenticated / invalid-token requests do NOT consume any tenant's quota
    - Tenant A exhaustion does NOT affect Tenant B
    - Window expiration (TTL=2s) resets the quota cleanly
    """
    import asyncio
    w1, w2 = _live_redis_pair()
    if not await w1.healthy():
        pytest.skip("Real Redis not reachable on SELIA_TEST_REDIS_PORT")

    t_a = f"rl-live-a-{uuid.uuid4().hex[:8]}"
    u_a = f"u-live-a-{uuid.uuid4().hex[:8]}"
    t_b = f"rl-live-b-{uuid.uuid4().hex[:8]}"
    u_b = f"u-live-b-{uuid.uuid4().hex[:8]}"
    await _seed_user(t_a, u_a)
    await _seed_user(t_b, u_b)

    tok_a = _token(t_a, u_a)
    tok_b = _token(t_b, u_b)

    monkeypatch.setattr(settings, "api_rate_limit_per_tenant_per_minute", 6)
    monkeypatch.setattr(settings, "api_rate_limit_window_seconds", 2)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Unauthenticated and forged-token requests must NOT consume Tenant A's quota
        reset_rate_limiter_for_tests(w1)
        for _ in range(5):
            r_unauth = await client.get("/api/v1/mlops/overview", headers={"X-Tenant-ID": t_a})
            assert r_unauth.status_code == 401
            r_bad = await client.get(
                "/api/v1/mlops/overview",
                headers={"Authorization": "Bearer not.a.valid.jwt", "X-Tenant-ID": t_a},
            )
            assert r_bad.status_code == 401

        # 2. Worker 1 consumes 3 of 6, Worker 2 consumes 3 of 6 -> shared across real Redis
        reset_rate_limiter_for_tests(w1)
        for expected in ("5", "4", "3"):
            r = await client.get("/api/v1/mlops/overview", headers={"Authorization": f"Bearer {tok_a}"})
            assert r.status_code != 429
            assert r.headers.get("x-ratelimit-remaining") == expected

        reset_rate_limiter_for_tests(w2)
        for expected in ("2", "1", "0"):
            r = await client.get("/api/v1/mlops/overview", headers={"Authorization": f"Bearer {tok_a}"})
            assert r.status_code != 429
            assert r.headers.get("x-ratelimit-remaining") == expected

        # 7th request via Worker 1 -> 429 with Retry-After=2 and security headers
        reset_rate_limiter_for_tests(w1)
        r7 = await client.get("/api/v1/mlops/overview", headers={"Authorization": f"Bearer {tok_a}"})
        assert r7.status_code == 429
        assert r7.headers.get("retry-after") == "2"
        assert r7.headers.get("x-frame-options") == "DENY"
        assert "strict-transport-security" in r7.headers

        # Tenant B is completely unaffected in real Redis
        r_b = await client.get("/api/v1/mlops/overview", headers={"Authorization": f"Bearer {tok_b}"})
        assert r_b.status_code != 429
        assert r_b.headers.get("x-ratelimit-remaining") == "5"

        # 3. Wait for real 2-second Redis TTL expiration -> Tenant A quota resets!
        await asyncio.sleep(2.3)

        # 4. Concurrent burst of 10 parallel requests against limit=6 -> exactly 6 non-429, 4x 429
        resps = await asyncio.gather(
            *[
                client.get("/api/v1/mlops/overview", headers={"Authorization": f"Bearer {tok_a}"})
                for _ in range(10)
            ]
        )
        codes = [r.status_code for r in resps]
        assert codes.count(429) == 4, f"Expected exactly 4 throttled in 10-way burst (limit=6), got {codes}"
        assert sum(1 for c in codes if c != 429) == 6

