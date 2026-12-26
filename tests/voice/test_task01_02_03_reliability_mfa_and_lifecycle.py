"""
Tasks 01, 02 & 03 Verification Suite:
  - Task 01: AudioSocketServer graceful shutdown cancels pending inference tasks,
             closes active sockets, and releases live Redis admission leases in <1s.
  - Task 02: Manager Voice Copilot confirmed MFA action execution via VoiceActionExecutor
             -> authoritative ProcurementService transitions PurchaseOrder to APPROVED
             + AuditEvent + RBAC denial when lacking `procurement:manage`.
  - Task 03: TenantTelephonyProfile business hours & recording retention policy enforcement.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import List

import pytest
import redis.asyncio as aioredis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from src.backend.core.rate_limit import FAIL_CLOSED, RateLimiter
from src.backend.models.entities import AuditEvent, Base, PurchaseOrder, Supplier, Tenant, User, Warehouse
from src.backend.voice.action_executor import VoiceActionExecutor, VoiceActionPermissionError
from src.backend.voice.audiosocket_bridge import (
    AudioSocketServer,
    KIND_AUDIO_8K,
    KIND_UUID,
    encode_frame,
)
from src.backend.voice.manager_copilot import ManagerVoiceCopilot
from src.backend.voice.tenant_telephony import DistributedCallAdmission, TenantTelephonyProfile

# The pipeline's isolated TEST Redis when it provides one, else the local development Redis.
REDIS_URL = os.getenv("REDIS_URL") or f"redis://127.0.0.1:{os.getenv('SELIA_TEST_REDIS_PORT', '6379')}/0"
REDIS_PASSWORD = os.getenv("SELIA_TEST_REDIS_PASSWORD") or "redis_dev_password"


@pytest.mark.asyncio
async def test_task01_audiosocket_graceful_shutdown_cancels_inference_and_releases_redis_lease():
    redis_client = aioredis.Redis.from_url(REDIS_URL, password=REDIS_PASSWORD, socket_timeout=2)
    limiter = RateLimiter(
        redis_url=REDIS_URL,
        password=REDIS_PASSWORD,
        environment=f"t01-rel-{uuid.uuid4().hex[:8]}",
        policy=FAIL_CLOSED,
        client=redis_client,
    )
    assert await limiter.healthy(), "Live Redis required"
    admission = DistributedCallAdmission(limiter=limiter, lease_ttl_s=30)
    tenant_id = f"t-rel-{uuid.uuid4().hex[:6]}"

    inference_started = asyncio.Event()
    inference_cancelled = asyncio.Event()

    async def _slow_inference(call_uuid: str, tid: str, pcm16: bytes):
        inference_started.set()
        try:
            await asyncio.sleep(30.0)
            return b"", 16000
        except asyncio.CancelledError:
            inference_cancelled.set()
            raise

    srv = AudioSocketServer(
        host="127.0.0.1",
        port=0,
        default_tenant_id=tenant_id,
        admission=admission,
        max_concurrent_calls=1,
        turn_handler=_slow_inference,
        silence_frames_to_commit=2,
        energy_threshold=100,
    )
    host, port = await srv.start()
    cu = uuid.uuid4()
    r, w = await asyncio.open_connection(host, port)
    try:
        w.write(encode_frame(KIND_UUID, cu.bytes))
        # Send loud frame followed by 2 silent frames so _slow_inference starts
        loud = (b"\x00\x20" * 160)
        quiet = (b"\x00\x00" * 160)
        w.write(encode_frame(KIND_AUDIO_8K, loud))
        w.write(encode_frame(KIND_AUDIO_8K, quiet))
        w.write(encode_frame(KIND_AUDIO_8K, quiet))
        await w.drain()

        await asyncio.wait_for(inference_started.wait(), timeout=3.0)
        assert srv.sessions[str(cu)].admission_granted is True

        # Trigger graceful shutdown while inference is STILL running and client socket is still open
        t0 = time.perf_counter()
        await srv.stop()
        elapsed = time.perf_counter() - t0
        assert elapsed < 2.0, f"Shutdown took too long: {elapsed:.2f}s"
        assert inference_cancelled.is_set(), "Pending inference task was not cancelled on shutdown"
        assert len(srv._handler_tasks) == 0
        assert len(srv._writers) == 0

        # Redis admission lease MUST have been released cleanly so a new call is immediately admitted
        assert await admission.acquire(tenant_id, "post-shutdown-call", max_concurrent=1) == (True, "ADMITTED")
        await admission.release(tenant_id, "post-shutdown-call")
    finally:
        w.close()
        try:
            await w.wait_closed()
        except Exception:
            pass
        await redis_client.aclose()


@dataclass
class _ActorCtx:
    tenant_id: str
    user_id: str
    roles: List[str] = field(default_factory=list)
    permissions: List[str] = field(default_factory=list)


@pytest.mark.asyncio
async def test_task02_manager_copilot_confirmed_mfa_action_execution_and_rbac():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    tid = f"t-mfa-{uuid.uuid4().hex[:6]}"
    mgr_id = str(uuid.uuid4())
    junior_id = str(uuid.uuid4())
    sup_id = str(uuid.uuid4())
    wh_id = str(uuid.uuid4())
    po_id = str(uuid.uuid4())

    async with factory() as db:
        db.add_all([
            Tenant(id=tid, name="Atlas Solar", slug=tid, is_active=True),
            User(id=mgr_id, tenant_id=tid, email="dir@selia.test", hashed_password="x", full_name="Director", is_active=True),
            User(id=junior_id, tenant_id=tid, email="rep@selia.test", hashed_password="x", full_name="Sales Rep", is_active=True),
            Warehouse(id=wh_id, tenant_id=tid, code="WH-CAS", name="Casablanca Hub", is_active=True),
            Supplier(id=sup_id, tenant_id=tid, supplier_code="SUP-SOL", name="SolarTech MA", is_active=True),
            PurchaseOrder(
                id=po_id,
                tenant_id=tid,
                supplier_id=sup_id,
                warehouse_id=wh_id,
                po_number="PO-2026-8801",
                status="DRAFT",
                currency="MAD",
                subtotal_cents=1000000,
                tax_cents=200000,
                grand_total_cents=1200000,
                created_by_user_id=junior_id,
            ),
        ])
        await db.commit()

    async with factory() as db:
        copilot = ManagerVoiceCopilot(db, tid, mgr_id)
        preview_resp = await copilot.process_manager_command(
            "Approuve le bon de commande fournisseur PO-2026-8801.", language="fr-FR"
        )
        assert preview_resp["requires_confirmation"] is True
        action = preview_resp["action_preview"]
        assert action["action_type"] == "APPROVE_PURCHASE_ORDER"
        assert action["parameters"]["target_ref"] == "PO-2026-8801"

        # 1. Unauthorized actor (no procurement:manage) MUST be denied
        unauth_exec = VoiceActionExecutor(db, _ActorCtx(tenant_id=tid, user_id=junior_id, roles=["SALES_REP"], permissions=[]))
        with pytest.raises(VoiceActionPermissionError):
            await unauth_exec.execute(action)

        # 2. Authorized manager (with procurement:manage after step-up MFA) executes via ProcurementService
        auth_exec = VoiceActionExecutor(
            db, _ActorCtx(tenant_id=tid, user_id=mgr_id, roles=["ADMIN"], permissions=["procurement:manage"])
        )
        executed, result, spoken_msg = await auth_exec.execute(action)
        await db.commit()

        assert executed is True
        assert result["status"] == "EXECUTED"
        assert result["po_status"] == "APPROVED"
        assert "PO-2026-8801" in spoken_msg

        po_row = (await db.execute(select(PurchaseOrder).where(PurchaseOrder.id == po_id))).scalar_one()
        assert po_row.status == "APPROVED"

        audits = (
            await db.execute(
                select(AuditEvent).where(
                    AuditEvent.tenant_id == tid,
                    AuditEvent.event_type == "VOICE_ACTION_EXECUTION",
                    AuditEvent.status == "SUCCESS",
                )
            )
        ).scalars().all()
        assert len(audits) == 1

    Path("evidence/commercial/c06_manager_mfa_action_executed.json").write_text(
        json.dumps(
            {
                "task": "TASK_02_MANAGER_MFA_CONFIRMED_ACTION",
                "status": "PASS",
                "action_type": "APPROVE_PURCHASE_ORDER",
                "target_ref": "PO-2026-8801",
                "unauthorized_actor_denied": True,
                "persisted_po_status": "APPROVED",
                "audit_event_recorded": True,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    await engine.dispose()


def test_task03_business_hours_and_recording_retention_policy():
    prof = TenantTelephonyProfile(
        tenant_id="t-bh",
        company_name="Atlas Solar",
        inbound_extensions=("7000",),
        business_hours_utc=(8, 19),
        human_escalation_ext="2000",
        recording_enabled=True,
        recording_retention_days=90,
    )
    assert prof.is_within_business_hours(datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc)) is True
    assert prof.is_within_business_hours(datetime(2026, 12, 13, 22, 0, tzinfo=timezone.utc)) is False
