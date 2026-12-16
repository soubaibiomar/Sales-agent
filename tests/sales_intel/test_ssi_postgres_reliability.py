"""
SSI-05/06 reliability on the REAL PostgreSQL 16 dev database (not in-memory SQLite), connected as the
least-privileged `sales_app_user` with RLS active (app.current_tenant_id per session).

Covers: concurrent turns on one call (no lost dialogue-state update), duplicate post-call delivery,
concurrent call ends of the same caller (one lead), worker-crash recovery sweep, opt-out keeping
established intent while blocking follow-up, and tenant isolation of sessions/leads.
"""
from __future__ import annotations

import asyncio
import json
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta

import psycopg
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

if sys.platform == "win32":  # psycopg async needs a selector loop on Windows
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from src.backend.models.entities import Activity, Lead, VoiceSession, WorkflowExecution
from src.backend.sales_intel.post_call import _utc, recover_unanalysed_calls, run_post_call
from tests.pg_target import PG_TARGET
from tests.sales_intel.test_ssi_agent_scenarios import PRODUCTS, Call

ADMIN = f"postgresql://postgres:postgres_dev_password_change_in_prod@{PG_TARGET}"
APP_ASYNC = f"postgresql+psycopg://sales_app_user:sales_app_dev_password@{PG_TARGET}"


def _pg_available() -> bool:
    try:
        with psycopg.connect(ADMIN, connect_timeout=3) as c:
            return c.execute("SELECT to_regclass('tenant_sales_playbooks')").fetchone()[0] is not None
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _pg_available(), reason="dev PostgreSQL with migration 025 not reachable")


@asynccontextmanager
async def pg_env(n_tenants: int = 1):
    tenants = [f"t-pgssi-{uuid.uuid4().hex[:8]}" for _ in range(n_tenants)]
    with psycopg.connect(ADMIN, autocommit=True) as c:
        for t in tenants:
            c.execute("INSERT INTO tenants (id, name, slug, is_active, created_at, updated_at) VALUES (%s,%s,%s,true,now(),now())",
                      (t, "Atlas Solar", t))
            for pid, sku, name, cat, price in PRODUCTS:
                c.execute("INSERT INTO products (id, tenant_id, sku, name, category, base_price_cents, currency, is_active, "
                          "created_at, updated_at) VALUES (%s,%s,%s,%s,%s,%s,'MAD',true,now(),now())",
                          (f"{t}-{pid}", t, sku, name, cat, price))
    engine = create_async_engine(APP_ASYNC, poolclass=NullPool)
    try:
        yield engine, tenants
    finally:
        await engine.dispose()
        with psycopg.connect(ADMIN, autocommit=True) as c:
            for t in tenants:
                c.execute("DELETE FROM tenants WHERE id = %s", (t,))


def factory_for(engine, tenant):
    maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    @asynccontextmanager
    async def f():
        async with maker() as s:
            await s.execute(text("SELECT set_config('app.current_tenant_id', :t, false)"), {"t": tenant})
            yield s
    return f


@pytest.mark.asyncio
async def test_concurrent_turns_do_not_lose_dialogue_state():
    async with pg_env() as (engine, (t,)):
        f = factory_for(engine, t)
        c = await Call(f, t).start()
        await asyncio.gather(c.say("Je cherche un panneau solaire pour ma maison."),
                             c.say("Mon budget est de 2000 dirhams."))
        st = await c.state()
        assert st["turn"] == 2, "a concurrent turn overwrote the other (lost update)"
        assert st["lists"]["needs"] and st["slots"]["budget"]["status"] == "EXPLICIT"


@pytest.mark.asyncio
async def test_duplicate_post_call_delivery_has_one_effect():
    async with pg_env() as (engine, (t,)):
        f = factory_for(engine, t)
        c = await Call(f, t, caller="+212600000111").start()
        await c.say("Je cherche un panneau solaire.")
        await c.say("Vous pouvez me rappeler demain par WhatsApp.")

        async def deliver():
            async with f() as db:
                try:
                    await run_post_call(db, t, c.sid, "COMPLETED")
                    await db.commit()
                    return "ok"
                except Exception as exc:  # duplicate rejected by the unique idempotency key
                    return type(exc).__name__
        outcomes = await asyncio.gather(*[deliver() for _ in range(5)])
        async with f() as db:
            assert (await db.execute(select(func.count()).select_from(WorkflowExecution).where(
                WorkflowExecution.idempotency_key == f"postcall:{c.sid}"))).scalar_one() == 1
            assert (await db.execute(select(func.count()).select_from(Lead))).scalar_one() == 1
            assert (await db.execute(select(func.count()).select_from(Activity))).scalar_one() == 1
        assert "ok" in outcomes


@pytest.mark.asyncio
async def test_concurrent_call_ends_of_same_caller_create_one_lead():
    async with pg_env() as (engine, (t,)):
        f = factory_for(engine, t)
        calls = [await Call(f, t, caller="+212600000222").start() for _ in range(3)]
        for c in calls:
            await c.say("Je cherche un onduleur hybride.")

        async def end(c):
            async with f() as db:
                await run_post_call(db, t, c.sid, "COMPLETED")
                await db.commit()
        await asyncio.gather(*[end(c) for c in calls])
        async with f() as db:
            leads = (await db.execute(select(Lead))).scalars().all()
            assert len(leads) == 1, f"{len(leads)} leads for one caller"
            assert set(json.loads(leads[0].metadata_json)["voice_calls"]) == {c.sid for c in calls}


@pytest.mark.asyncio
async def test_worker_crash_recovery_sweep_and_idempotent_rerun():
    async with pg_env() as (engine, (t,)):
        f = factory_for(engine, t)
        c = await Call(f, t, caller="+212600000333").start()
        await c.say("Je veux acheter le panneau solaire 400W.")
        async with f() as db:  # call ended, but the worker died before post-call ran
            row = (await db.execute(select(VoiceSession).where(VoiceSession.session_id == c.sid))).scalar_one()
            row.ended_at, row.status = _utc() - timedelta(minutes=10), "DISCONNECTED"
            await db.commit()
        async with f() as db:
            assert await recover_unanalysed_calls(db, tenant_id=t) == [c.sid]
            await db.commit()
        async with f() as db:
            assert await recover_unanalysed_calls(db, tenant_id=t) == []
            row = (await db.execute(select(VoiceSession).where(VoiceSession.session_id == c.sid))).scalar_one()
            assert row.metadata_json["post_call_report"]["end_reason"] == "DISCONNECTED"


@pytest.mark.asyncio
async def test_opt_out_keeps_intent_blocks_follow_up_and_tenants_are_isolated():
    async with pg_env(2) as (engine, (ta, tb)):
        fa, fb = factory_for(engine, ta), factory_for(engine, tb)
        c = await Call(fa, ta, caller="+212600000444").start()
        await c.say("Je veux acheter le panneau solaire 400W, mon budget est de 2000 dirhams, c'est urgent.")
        await c.say("Rappelez-moi demain.")
        r = await c.say("En fait ne m'appelez plus.")
        q = r["sales_intelligence"]["qualification"]
        assert q["contact_permission"] == "DENIED" and q["follow_up_allowed"] is False
        assert q["temperature"] != "DISQUALIFIED" and q["purchasing_intent"] == 0.9
        async with fa() as db:
            await run_post_call(db, ta, c.sid, "COMPLETED")
            await db.commit()
        async with fa() as db:
            lead = (await db.execute(select(Lead))).scalar_one()
            meta = json.loads(lead.metadata_json)
            assert meta["do_not_contact"] and lead.status != "DISQUALIFIED"
            assert (await db.execute(select(func.count()).select_from(Activity))).scalar_one() == 0
        async with fb() as db:  # RLS: tenant B sees nothing of tenant A
            assert (await db.execute(select(func.count()).select_from(VoiceSession))).scalar_one() == 0
            assert (await db.execute(select(func.count()).select_from(Lead))).scalar_one() == 0
