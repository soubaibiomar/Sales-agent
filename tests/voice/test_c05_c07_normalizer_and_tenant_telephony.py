"""
Phase C05 (Task 06) & Phase C07 (Task 11) Unit & Security Regression Tests:
1. Language-aware TTS speech normalization (FR / EN / AR) preserving exact values.
2. TenantTelephonyRouter: authoritative destination-extension routing, per-tenant
   concurrent call quota enforcement, 90-day retention cap, and business-hours check.
3. AsteriskAMIClient: fail-closed when secret is missing; blocks non-local endpoints.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from src.backend.voice.speech_normalizer import normalize_for_speech
from src.backend.voice.tenant_telephony import (
    AsteriskAMIClient,
    TenantTelephonyProfile,
    TenantTelephonyRouter,
)


def test_speech_normalizer_preserves_values_across_fr_en_ar():
    fr = normalize_for_speech("Panneau **400W** à 1800.00 MAD (remise 15%) — commande SO-778.", "fr-FR")
    assert "400 watts" in fr
    assert "1800 dirhams" in fr
    assert "15 pour cent" in fr
    assert "S O 778" in fr
    assert "MAD" not in fr and "**" not in fr

    en = normalize_for_speech("Solar 5kW kit at 1250.50 MAD (10% off).", "en-US")
    assert "5 kilowatts" in en
    assert "1250 point 50 Moroccan dirhams" in en
    assert "10 percent" in en

    ar = normalize_for_speech("السعر 1800.00 MAD بقدرة 400W وخصم 10%", "ar-MA")
    assert "1800 درهم" in ar
    assert "400 واط" in ar
    assert "10 في المائة" in ar


def test_tenant_telephony_router_isolation_quotas_and_retention_cap():
    router = TenantTelephonyRouter(
        [
            TenantTelephonyProfile(
                tenant_id="tenant-atlas",
                company_name="Atlas Solar",
                inbound_extensions=("7000",),
                max_concurrent_calls=2,
                business_hours_utc=(8, 19),
                recording_retention_days=60,
            ),
            TenantTelephonyProfile(
                tenant_id="tenant-acme",
                company_name="Acme Robotics",
                inbound_extensions=("7002",),
                max_concurrent_calls=1,
                business_hours_utc=(9, 17),
                recording_retention_days=90,
            ),
        ]
    )

    assert router.resolve_extension("7000").tenant_id == "tenant-atlas"
    assert router.resolve_extension("7002").tenant_id == "tenant-acme"
    assert router.resolve_extension("9999") is None

    # Per-tenant concurrent call admission isolation
    assert router.admit_call("tenant-acme", "c1") == (True, "ADMITTED")
    assert router.admit_call("tenant-acme", "c2") == (False, "CONCURRENT_CALL_QUOTA_EXCEEDED")
    assert router.admit_call("tenant-atlas", "a1") == (True, "ADMITTED")
    router.release_call("tenant-acme", "c1")
    assert router.admit_call("tenant-acme", "c2") == (True, "ADMITTED")

    # Business hours check
    atlas = router.get_tenant("tenant-atlas")
    assert atlas.is_within_business_hours(datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)) is True
    assert atlas.is_within_business_hours(datetime(2026, 12, 13, 22, 0, tzinfo=timezone.utc)) is False

    # Retention > 90 days rejected (Law 09-08 / GDPR)
    with pytest.raises(ValueError, match="90 days"):
        router.register(
            TenantTelephonyProfile(
                tenant_id="t-bad",
                company_name="Bad",
                inbound_extensions=("7099",),
                recording_retention_days=120,
            )
        )


@pytest.mark.asyncio
async def test_ami_client_fails_closed_and_restricts_outbound_endpoints():
    ami_no_secret = AsteriskAMIClient(secret="")
    with pytest.raises(RuntimeError, match="fail-closed"):
        await ami_no_secret.originate_local_call(endpoint="PJSIP/1002")

    ami = AsteriskAMIClient(secret="dummy-secret")
    with pytest.raises(ValueError, match="PJSIP/10xx"):
        await ami.originate_local_call(endpoint="PJSIP/+212661000000")


@pytest.mark.asyncio
async def test_distributed_call_admission_on_real_redis_multi_worker():
    """Task A4: Two independent workers share per-tenant call quotas on real Redis with duplicate-release protection."""
    import os
    import uuid
    import redis.asyncio as aioredis
    from src.backend.core.rate_limit import FAIL_CLOSED, RateLimiter
    from src.backend.voice.tenant_telephony import DistributedCallAdmission

    # The pipeline's isolated TEST Redis when it provides one, else the local development Redis.
    url = f"redis://127.0.0.1:{os.getenv('SELIA_TEST_REDIS_PORT', '6379')}/0"
    pw = os.getenv("SELIA_TEST_REDIS_PASSWORD") or "redis_dev_password"
    env = f"c07-adm-{uuid.uuid4().hex[:8]}"
    r1 = RateLimiter(redis_url=url, password=pw, environment=env, policy=FAIL_CLOSED,
                     client=aioredis.Redis.from_url(url, password=pw, socket_timeout=2))
    r2 = RateLimiter(redis_url=url, password=pw, environment=env, policy=FAIL_CLOSED,
                     client=aioredis.Redis.from_url(url, password=pw, socket_timeout=2))
    if not await r1.healthy():
        pytest.skip(f"Real Redis not reachable on {url}")

    w1 = DistributedCallAdmission(limiter=r1, lease_ttl_s=30)
    w2 = DistributedCallAdmission(limiter=r2, lease_ttl_s=30)
    t_a = f"t-adm-a-{uuid.uuid4().hex[:6]}"
    t_b = f"t-adm-b-{uuid.uuid4().hex[:6]}"

    assert await w1.acquire(t_a, "call-1", max_concurrent=2) == (True, "ADMITTED")
    assert await w2.acquire(t_a, "call-2", max_concurrent=2) == (True, "ADMITTED")
    # 3rd call across workers exceeds quota=2
    assert await w1.acquire(t_a, "call-3", max_concurrent=2) == (False, "CONCURRENT_CALL_QUOTA_EXCEEDED")
    # Tenant B is completely isolated
    assert await w2.acquire(t_b, "call-b1", max_concurrent=1) == (True, "ADMITTED")

    # Duplicate release on w1 must NOT free w2's slot!
    assert await w1.release(t_a, "call-1") is True
    assert await w1.release(t_a, "call-1") is False  # duplicate release ignored
    assert await w1.acquire(t_a, "call-3", max_concurrent=2) == (True, "ADMITTED")
    assert await w2.acquire(t_a, "call-4", max_concurrent=2) == (False, "CONCURRENT_CALL_QUOTA_EXCEEDED")

    await w1.release(t_a, "call-3")
    await w2.release(t_a, "call-2")
    await w2.release(t_b, "call-b1")

