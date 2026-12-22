"""
C14 (found by the soak): a request session that commits and keeps working must stay bound to its tenant.

The tenant GUC is transaction-local. Before the fix, `await db.commit(); await db.refresh(obj)` (8 API endpoints,
e.g. POST /notifications/send) ran the refresh in a new transaction with no tenant bound, FORCE RLS hid the row and
the request failed with 500. Real dev PostgreSQL as sales_app_user.
"""
from __future__ import annotations

import asyncio
import sys
import uuid
import warnings

import psycopg
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

if sys.platform == "win32":
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from src.backend.core import database as db_mod
from src.backend.models.entities import Account
from tests.pg_target import PG_TARGET

PG_ASYNC = f"postgresql+psycopg://sales_app_user:sales_app_dev_password@{PG_TARGET}"
PG_ADMIN = f"postgresql://postgres:postgres_dev_password_change_in_prod@{PG_TARGET}"
RUN = uuid.uuid4().hex[:8]
TA, TB = f"t_c14rb_a_{RUN}", f"t_c14rb_b_{RUN}"


@pytest.fixture
def tenants():
    with psycopg.connect(PG_ADMIN, autocommit=True) as c:
        for t in (TA, TB):
            c.execute("INSERT INTO tenants (id, name, slug, is_active) VALUES (%s,'C14 rebind',%s,true)", (t, f"s-{t}"))
        c.execute("INSERT INTO accounts (id, tenant_id, name) VALUES (%s,%s,'other tenant')", (f"acc-b-{RUN}", TB))
    yield
    with psycopg.connect(PG_ADMIN, autocommit=True) as c:
        for t in (TA, TB):
            c.execute("DELETE FROM tenants WHERE id = %s", (t,))


@pytest.mark.asyncio
async def test_commit_then_refresh_keeps_tenant_binding(tenants, monkeypatch):
    engine = create_async_engine(PG_ASYNC)
    monkeypatch.setattr(db_mod, "AsyncSessionLocal", async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False))
    token = db_mod.current_tenant_id_ctx.set(TA)
    try:
        gen = db_mod.get_db_session()
        db = await gen.__anext__()
        acc = Account(id=f"acc-a-{RUN}", tenant_id=TA, name="before commit")
        db.add(acc)
        await db.commit()
        await db.refresh(acc)  # failed with InvalidRequestError before the fix
        assert acc.name == "before commit"
        # still bound after a second commit, and still isolated from tenant B
        await db.commit()
        visible = (await db.execute(select(func.count()).select_from(Account))).scalar()
        assert visible == 1
        with pytest.raises(StopAsyncIteration):
            await gen.__anext__()
    finally:
        db_mod.current_tenant_id_ctx.reset(token)
        await engine.dispose()
