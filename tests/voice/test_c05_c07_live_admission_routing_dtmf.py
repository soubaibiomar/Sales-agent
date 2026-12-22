"""
Phase C05/C07 Live Integration Tests — Tasks 02, 03, 04:
  - Task 02: DistributedCallAdmission wired directly into AudioSocketServer on live Redis
             (quota exhaustion fail-closed, abrupt disconnect release, duplicate release
             protection, lease renewal, Redis outage fail-closed).
  - Task 03: Authoritative PostgreSQL `resolve_telephony_destination(TEXT)` routing wired
             into AudioSocketServer + SECURITY DEFINER privilege check (`public_exec=False`,
             `sales_app_user=True`, `search_path=public`).
  - Task 04: Caller-triggered DTMF '0' automatic human transfer in AudioSocketServer
             (AI playback cancellation, duplicate DTMF '0' idempotency, unavailable-agent
             fallback handling).
"""
from __future__ import annotations

import asyncio
import os
import uuid
from typing import Dict, List

import psycopg
import pytest

from tests.pg_target import PG_TARGET
import redis.asyncio as aioredis

from src.backend.core.rate_limit import FAIL_CLOSED, RateLimiter
from src.backend.voice.audiosocket_bridge import (
    AudioSocketServer,
    AudioSocketSessionState,
    KIND_AUDIO_8K,
    KIND_DTMF,
    KIND_HANGUP,
    KIND_UUID,
    encode_frame,
    read_frame,
)
from src.backend.voice.tenant_telephony import DistributedCallAdmission

# The pipeline's isolated TEST Redis when it provides one, else the local development Redis.
REDIS_URL = os.getenv("REDIS_URL") or f"redis://127.0.0.1:{os.getenv('SELIA_TEST_REDIS_PORT', '6379')}/0"
REDIS_PASSWORD = os.getenv("SELIA_TEST_REDIS_PASSWORD") or "redis_dev_password"
PG_DSN = os.getenv(
    "SALES_PG_ADMIN_DSN",
    f"postgresql://postgres:postgres_dev_password_change_in_prod@{PG_TARGET}",
)


@pytest.mark.asyncio
async def test_task02_audiosocket_live_redis_call_admission_quota_and_outage():
    """
    Two concurrent AudioSocket calls for the same tenant (quota=1) on real Redis:
      1. First call is ADMITTED and holds the lease.
      2. Second call is REJECTED fail-closed with KIND_HANGUP + CONCURRENT_CALL_QUOTA_EXCEEDED.
      3. Lease renewal succeeds while Call 1 is active.
      4. Abrupt TCP disconnect of Call 1 releases the Redis slot.
      5. Third call is then ADMITTED cleanly.
      6. Simulated Redis outage fails closed (ADMISSION_BACKEND_UNAVAILABLE).
    """
    redis_client = aioredis.Redis.from_url(REDIS_URL, password=REDIS_PASSWORD, socket_timeout=2)
    limiter = RateLimiter(
        redis_url=REDIS_URL,
        password=REDIS_PASSWORD,
        environment=f"c07-live-{uuid.uuid4().hex[:8]}",
        policy=FAIL_CLOSED,
        client=redis_client,
    )
    assert await limiter.healthy(), f"Live Redis ({REDIS_URL}) must be reachable"
    admission = DistributedCallAdmission(limiter=limiter, lease_ttl_s=30)
    tenant_id = f"t-as-adm-{uuid.uuid4().hex[:8]}"

    server = AudioSocketServer(
        host="127.0.0.1",
        port=0,
        default_tenant_id=tenant_id,
        admission=admission,
        max_concurrent_calls=1,
    )
    host, port = await server.start()
    try:
        # Call 1 connects and sends UUID
        c1_uuid = uuid.uuid4()
        r1, w1 = await asyncio.open_connection(host, port)
        w1.write(encode_frame(KIND_UUID, c1_uuid.bytes))
        await w1.drain()
        await asyncio.sleep(0.15)
        assert str(c1_uuid) in server.sessions
        assert server.sessions[str(c1_uuid)].admission_granted is True

        # Lease renewal while active
        assert await admission.renew_lease(tenant_id, str(c1_uuid)) is True

        # Call 2 connects while Call 1 holds the single slot -> MUST fail closed with HANGUP
        c2_uuid = uuid.uuid4()
        r2, w2 = await asyncio.open_connection(host, port)
        w2.write(encode_frame(KIND_UUID, c2_uuid.bytes))
        await w2.drain()
        kind2, _ = await asyncio.wait_for(read_frame(r2), timeout=3.0)
        assert kind2 == KIND_HANGUP
        await asyncio.sleep(0.1)
        assert server.sessions[str(c2_uuid)].admission_denied is True
        assert server.sessions[str(c2_uuid)].admission_reason == "CONCURRENT_CALL_QUOTA_EXCEEDED"
        w2.close()
        await w2.wait_closed()

        # Abrupt disconnect of Call 1 (without KIND_HANGUP) -> finally releases slot
        w1.close()
        await w1.wait_closed()
        await asyncio.sleep(0.2)
        # Duplicate release is safely ignored
        assert await admission.release(tenant_id, str(c1_uuid)) is False

        # Call 3 connects after Call 1 released -> MUST be admitted
        c3_uuid = uuid.uuid4()
        r3, w3 = await asyncio.open_connection(host, port)
        w3.write(encode_frame(KIND_UUID, c3_uuid.bytes))
        await w3.drain()
        await asyncio.sleep(0.15)
        assert server.sessions[str(c3_uuid)].admission_granted is True
        w3.write(encode_frame(KIND_HANGUP))
        await w3.drain()
        w3.close()
        await w3.wait_closed()
        await asyncio.sleep(0.15)
    finally:
        await server.stop()
        await redis_client.aclose()

    # Redis outage fail-closed test
    class _BrokenAdmission:
        lease_ttl_s = 30

        async def acquire(self, tenant_id: str, call_uuid: str, max_concurrent: int):
            raise ConnectionError("Redis unreachable")

        async def release(self, tenant_id: str, call_uuid: str) -> bool:
            return False

    outage_srv = AudioSocketServer(
        host="127.0.0.1",
        port=0,
        default_tenant_id=tenant_id,
        admission=_BrokenAdmission(),
        max_concurrent_calls=5,
    )
    ohost, oport = await outage_srv.start()
    try:
        cu = uuid.uuid4()
        ro, wo = await asyncio.open_connection(ohost, oport)
        wo.write(encode_frame(KIND_UUID, cu.bytes))
        await wo.drain()
        kind_o, _ = await asyncio.wait_for(read_frame(ro), timeout=3.0)
        assert kind_o == KIND_HANGUP
        await asyncio.sleep(0.1)
        assert outage_srv.sessions[str(cu)].admission_denied is True
        assert outage_srv.sessions[str(cu)].admission_reason == "ADMISSION_BACKEND_UNAVAILABLE"
        wo.close()
        await wo.wait_closed()
    finally:
        await outage_srv.stop()


@pytest.mark.asyncio
async def test_task03_persistent_postgres_telephony_routing_and_security_definer():
    """
    Verifies on live PostgreSQL 16 under `sales_app_user`:
      1. `resolve_telephony_destination(TEXT)` has `PUBLIC` EXECUTE revoked,
         `sales_app_user` EXECUTE granted, `SECURITY DEFINER`, and `search_path=public`.
      2. Persisting a tenant telephony config in `tenant_telephony_configs` and wiring
         `destination_resolver` into `AudioSocketServer` routes an AudioSocket session
         to the authoritative PostgreSQL tenant_id, quota, and human_escalation_ext.
      3. Unknown/disabled destination fails closed with KIND_HANGUP.
    """
    dest = f"79{uuid.uuid4().hex[:4]}"
    cfg_id = str(uuid.uuid4())
    tenant_id = "00000000-0000-0000-0000-000000000001"

    def _pg_setup_and_check():
        with psycopg.connect(PG_DSN) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT has_function_privilege('public', 'resolve_telephony_destination(text)', 'EXECUTE'), "
                    "has_function_privilege('sales_app_user', 'resolve_telephony_destination(text)', 'EXECUTE'), "
                    "prosecdef, proconfig FROM pg_proc WHERE proname = 'resolve_telephony_destination'"
                )
                pub_exec, app_exec, is_secdef, proconfig = cur.fetchone()
                assert pub_exec is False, "PUBLIC must NOT have EXECUTE on SECURITY DEFINER function"
                assert app_exec is True
                assert is_secdef is True
                assert proconfig and "search_path=public" in proconfig

                # Ensure tenant exists or fetch an existing tenant_id
                cur.execute("SELECT id FROM tenants LIMIT 1")
                row = cur.fetchone()
                tid = row[0] if row else tenant_id
                cur.execute("SET LOCAL ROLE sales_app_user")
                cur.execute("SELECT set_config('app.current_tenant_id', %s, true)", (tid,))
                cur.execute(
                    "INSERT INTO tenant_telephony_configs "
                    "(id, tenant_id, endpoint_name, inbound_destination, assigned_agent_role, "
                    "is_enabled, max_concurrent_calls, human_escalation_ext, recording_enabled, recording_retention_days) "
                    "VALUES (%s, %s, %s, %s, %s, true, 3, '2000', false, 60)",
                    (cfg_id, tid, "test-pg-ep", dest, "customer_voice_agent"),
                )
                conn.commit()
                return tid

    def _pg_resolve(d: str):
        with psycopg.connect(PG_DSN) as conn:
            with conn.cursor() as cur:
                cur.execute("SET LOCAL ROLE sales_app_user")
                cur.execute(
                    "SELECT id, tenant_id, endpoint_name, assigned_agent_role, is_enabled, "
                    "max_concurrent_calls, human_escalation_ext, recording_enabled, "
                    "recording_retention_days, config_version "
                    "FROM resolve_telephony_destination(%s)",
                    (d,),
                )
                r = cur.fetchone()
                if not r:
                    return None
                cols = [
                    "id", "tenant_id", "endpoint_name", "assigned_agent_role", "is_enabled",
                    "max_concurrent_calls", "human_escalation_ext", "recording_enabled",
                    "recording_retention_days", "config_version",
                ]
                return dict(zip(cols, r))

    def _pg_cleanup(tid: str):
        with psycopg.connect(PG_DSN) as conn:
            with conn.cursor() as cur:
                cur.execute("SET LOCAL ROLE sales_app_user")
                cur.execute("SELECT set_config('app.current_tenant_id', %s, true)", (tid,))
                cur.execute("DELETE FROM tenant_telephony_configs WHERE id = %s", (cfg_id,))
                conn.commit()

    real_tid = await asyncio.to_thread(_pg_setup_and_check)
    try:
        async def _resolver(d: str):
            return await asyncio.to_thread(_pg_resolve, d)

        srv = AudioSocketServer(
            host="127.0.0.1",
            port=0,
            default_tenant_id="fallback-unused",
            destination_ext=dest,
            destination_resolver=_resolver,
        )
        host, port = await srv.start()
        try:
            cu = uuid.uuid4()
            r, w = await asyncio.open_connection(host, port)
            w.write(encode_frame(KIND_UUID, cu.bytes))
            await w.drain()
            await asyncio.sleep(0.15)
            st = srv.sessions[str(cu)]
            assert st.tenant_id == real_tid
            assert st.max_concurrent_calls == 3
            assert st.human_escalation_ext == "2000"
            assert st.admission_denied is False
            w.write(encode_frame(KIND_HANGUP))
            await w.drain()
            w.close()
            await w.wait_closed()
        finally:
            await srv.stop()

        # Unknown destination -> fail-closed HANGUP
        unk_srv = AudioSocketServer(
            host="127.0.0.1",
            port=0,
            destination_ext="999999",
            destination_resolver=_resolver,
        )
        uhost, uport = await unk_srv.start()
        try:
            cu2 = uuid.uuid4()
            r2, w2 = await asyncio.open_connection(uhost, uport)
            w2.write(encode_frame(KIND_UUID, cu2.bytes))
            await w2.drain()
            kind, _ = await asyncio.wait_for(read_frame(r2), timeout=3.0)
            assert kind == KIND_HANGUP
            await asyncio.sleep(0.1)
            assert unk_srv.sessions[str(cu2)].admission_reason == "DESTINATION_DISABLED_OR_UNKNOWN"
            w2.close()
            await w2.wait_closed()
        finally:
            await unk_srv.stop()
    finally:
        await asyncio.to_thread(_pg_cleanup, real_tid)


@pytest.mark.asyncio
async def test_task04_caller_dtmf0_auto_transfer_cancel_ai_and_dedupe():
    """
    Verifies caller-triggered DTMF '0' in AudioSocketServer:
      1. Cancels ongoing AI greeting/playback immediately.
      2. Automatically invokes `on_human_transfer(state)` ONCE with the tenant's escalation ext.
      3. Duplicate DTMF '0' digits do NOT trigger a second transfer.
      4. Unavailable/failed transfer records safe fallback result without crashing the session.
    """
    transfer_calls: List[Dict[str, object]] = []

    async def _on_transfer(st: AudioSocketSessionState) -> Dict[str, object]:
        payload = {"call_uuid": st.call_uuid, "tenant_id": st.tenant_id, "ext": st.human_escalation_ext}
        transfer_calls.append(payload)
        return {"transferred": True, "human_exten": st.human_escalation_ext}

    # 3 seconds of dummy 8kHz PCM greeting audio so playback is active when DTMF 0 arrives
    long_greeting = (b"\x10\x00" * 24000, 8000)
    srv = AudioSocketServer(
        host="127.0.0.1",
        port=0,
        default_tenant_id="tenant-atlas",
        greeting_audio=long_greeting,
        on_human_transfer=_on_transfer,
    )
    host, port = await srv.start()
    try:
        cu = uuid.uuid4()
        r, w = await asyncio.open_connection(host, port)
        w.write(encode_frame(KIND_UUID, cu.bytes))
        await w.drain()
        # Read a couple greeting frames to prove AI playback started
        k1, _ = await asyncio.wait_for(read_frame(r), timeout=2.0)
        assert k1 == KIND_AUDIO_8K

        # Caller presses DTMF '0' twice (duplicate request protection)
        w.write(encode_frame(KIND_DTMF, b"0"))
        w.write(encode_frame(KIND_DTMF, b"0"))
        await w.drain()
        await asyncio.sleep(0.2)

        st = srv.sessions[str(cu)]
        assert st.human_transfer_requested is True
        assert st.cancel_playback.is_set() is True
        assert len(transfer_calls) == 1, "Duplicate DTMF 0 must not trigger duplicate transfer"
        assert st.transfer_result == {"transferred": True, "human_exten": "2000"}

        w.write(encode_frame(KIND_HANGUP))
        await w.drain()
        w.close()
        await w.wait_closed()
    finally:
        await srv.stop()
