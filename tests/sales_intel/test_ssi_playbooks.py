"""
SSI-04 persistent tenant playbooks: validation, mandatory safeguards, version history, rollback,
audit, API authorization, agent behaviour under tenant config, and real PostgreSQL RLS.
"""
from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from src.backend.core.database import AsyncSessionLocal, init_db
from src.backend.core.security import SecurityService
from src.backend.main import app
from src.backend.models.entities import AuditEvent, Tenant, User
from src.backend.sales_intel import playbook_store as store
from tests.sales_intel.test_ssi_agent_scenarios import Call, env
from tests.pg_target import PG_HOST, PG_PORT, PG_DB


def test_validation_rejects_safeguards_bad_weights_and_unknown_techniques():
    with pytest.raises(ValueError, match="mandatory safeguards"):
        store.validate_config("b2c_retail", {"honour_opt_out": False})
    with pytest.raises(ValueError, match="sum to 1"):
        store.validate_config("b2c_retail", {"qualification_weights": {"purchasing_intent": .5, "need": .2}})
    with pytest.raises(ValueError, match="dimensions"):
        store.validate_config("b2c_retail", {"qualification_weights": {"decision_process": 1.0}})
    with pytest.raises(ValueError):
        store.validate_config("b2c_retail", {"techniques": ["hard_close"]})
    with pytest.raises(ValueError, match="challenger"):
        store.validate_config("b2c_retail", {"techniques": ["oars", "challenger"]})
    with pytest.raises(ValueError):
        store.validate_config("b2c_retail", {"unexpected": 1})
    cfg = store.validate_config("b2c_retail", {"permitted_actions": ["SCHEDULE_FOLLOW_UP"]})
    assert "TRANSFER_TO_HUMAN" in cfg.permitted_actions      # human transfer cannot be removed


@pytest.mark.asyncio
async def test_publish_versions_rollback_audit_and_isolation():
    async with env() as (f, t):
        async with f() as db:
            db.add(Tenant(id="other-t", name="Other", slug="other-t", is_active=True))
            await db.flush()
            v1 = await store.publish(db, t, "b2c_retail", {"persona_name": "Nora"}, "admin-1", make_default=True)
            v2 = await store.publish(db, t, "b2c_retail", {"persona_name": "Yasmine", "hot_threshold": 80}, "admin-1")
            rb = await store.rollback(db, t, "b2c_retail", 1, "admin-1")
            await db.commit()
            assert (v1["version"], v2["version"], rb["version"]) == (1, 2, 3)
            hist = await store.history(db, t, "b2c_retail")
            assert [h["version"] for h in hist] == [3, 2, 1] and hist[0]["config"]["persona_name"] == "Nora"
            active = await store.resolve_active_playbook(db, t, "b2c_retail")
            assert active["version"] == 3 and active["config"]["persona_name"] == "Nora"
            assert await store.resolve_active_playbook(db, "other-t", "b2c_retail") is None   # tenant isolation
            evs = (await db.execute(select(AuditEvent).where(AuditEvent.tenant_id == t))).scalars().all()
            assert {e.event_type for e in evs} == {"SALES_PLAYBOOK_PUBLISH", "SALES_PLAYBOOK_ROLLBACK"} and len(evs) == 3


@pytest.mark.asyncio
async def test_agent_applies_tenant_closing_policy_and_persona():
    async with env() as (f, t):
        async with f() as db:
            await store.publish(db, t, "b2c_retail", {"permitted_actions": ["SCHEDULE_FOLLOW_UP"],
                                                      "persona_name": "Nora"}, "admin", make_default=True)
            await db.commit()
        c = await Call(f, t).start()
        r = await c.say("Je veux acheter le panneau solaire 400W.")
        assert "conseiller" in r["agent_response"] and "devis officiel" not in r["agent_response"]
        st = await c.state()
        assert st["playbook_ref"] == {"id": "b2c_retail", "version": 1, "source": "TENANT"}
        r2 = await c.say("C'est trop cher, vous pouvez faire une remise ?")
        assert r2.get("discount_authorized") is False                   # safeguard holds under any config


async def _seed(tid, uid):
    async with AsyncSessionLocal() as s:
        if not await s.get(Tenant, tid):
            s.add(Tenant(id=tid, name="PB", slug=f"pb-{tid}", is_active=True))
        if not await s.get(User, uid):
            s.add(User(id=uid, tenant_id=tid, email=f"{uid}@selia.test", hashed_password="x", full_name="A", is_active=True))
        await s.commit()


def _tok(tid, uid, roles, mfa):
    return SecurityService.create_access_token(user_id=uid, tenant_id=tid, email=f"{uid}@selia.test", roles=roles,
                                               permissions=[], mfa_verified=mfa)[0]


@pytest_asyncio.fixture
async def _schema():
    await init_db()


@pytest.mark.asyncio
async def test_playbook_api_auth_rbac_mfa_validation(_schema):
    tid, adm, rep = f"pb-{uuid.uuid4().hex[:8]}", f"u-{uuid.uuid4().hex[:8]}", f"u-{uuid.uuid4().hex[:8]}"
    await _seed(tid, adm)
    await _seed(tid, rep)
    h = lambda tok: {"Authorization": f"Bearer {tok}"}  # noqa: E731
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        assert (await c.get("/api/v1/sales-intel/playbooks")).status_code == 401
        r = await c.get("/api/v1/sales-intel/playbooks", headers=h(_tok(tid, rep, ["sales_rep"], False)))
        assert r.status_code == 200 and len(r.json()["playbooks"]) == 5 and "honour_opt_out" in r.json()["mandatory_safeguards"]
        body = {"config": {"persona_name": "Nora"}}
        assert (await c.put("/api/v1/sales-intel/playbooks/b2c_retail", json=body,
                            headers=h(_tok(tid, rep, ["sales_rep"], True)))).status_code == 403
        assert (await c.put("/api/v1/sales-intel/playbooks/b2c_retail", json=body,
                            headers=h(_tok(tid, adm, ["tenant_admin"], False)))).status_code == 403
        ok = h(_tok(tid, adm, ["tenant_admin"], True))
        bad = await c.put("/api/v1/sales-intel/playbooks/b2c_retail", json={"config": {"no_ai_discount_authority": False}}, headers=ok)
        assert bad.status_code == 422
        assert (await c.put("/api/v1/sales-intel/playbooks/unknown", json=body, headers=ok)).status_code == 404
        r1 = await c.put("/api/v1/sales-intel/playbooks/b2c_retail", json=body, headers=ok)
        r2 = await c.put("/api/v1/sales-intel/playbooks/b2c_retail", json={"config": {"persona_name": "Salma"}}, headers=ok)
        assert (r1.json()["version"], r2.json()["version"]) == (1, 2)
        rb = await c.post("/api/v1/sales-intel/playbooks/b2c_retail/rollback", json={"to_version": 1}, headers=ok)
        assert rb.status_code == 200 and rb.json()["version"] == 3 and rb.json()["config"]["persona_name"] == "Nora"
        vs = await c.get("/api/v1/sales-intel/playbooks/b2c_retail/versions", headers=ok)
        assert [v["version"] for v in vs.json()["versions"]] == [3, 2, 1]


def test_postgres_rls_and_append_only_history():
    import psycopg
    dsn = f"postgresql://postgres:postgres_dev_password_change_in_prod@{PG_HOST}:{PG_PORT}/{PG_DB}"
    ta, tb = f"pg-pb-a-{uuid.uuid4().hex[:8]}", f"pg-pb-b-{uuid.uuid4().hex[:8]}"
    try:
        with psycopg.connect(dsn, autocommit=True) as conn:
            for t in (ta, tb):
                conn.execute("INSERT INTO tenants (id, name, slug, is_active, created_at, updated_at) "
                             "VALUES (%s, %s, %s, true, now(), now())", (t, t, t))
        for t in (ta, tb):
            with psycopg.connect(dsn) as conn:
                conn.execute("SET LOCAL ROLE sales_app_user")
                conn.execute("SELECT set_config('app.current_tenant_id', %s, true)", (t,))
                conn.execute("INSERT INTO tenant_sales_playbook_versions (id, tenant_id, playbook_key, version, config_json, "
                             "config_sha256) VALUES (%s, %s, 'b2c_retail', 1, '{}'::jsonb, 'x')", (str(uuid.uuid4()), t))
                conn.commit()
        with psycopg.connect(dsn) as conn:
            conn.execute("SET LOCAL ROLE sales_app_user")
            conn.execute("SELECT set_config('app.current_tenant_id', %s, true)", (ta,))
            rows = conn.execute("SELECT tenant_id FROM tenant_sales_playbook_versions").fetchall()
            assert [r[0] for r in rows] == [ta]
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("UPDATE tenant_sales_playbook_versions SET version = 9")
        with psycopg.connect(dsn) as conn:
            conn.execute("SET LOCAL ROLE sales_app_user")
            conn.execute("SELECT set_config('app.current_tenant_id', %s, true)", (ta,))
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("INSERT INTO tenant_sales_playbook_versions (id, tenant_id, playbook_key, version, config_json, "
                             "config_sha256) VALUES (%s, %s, 'b2c_retail', 2, '{}'::jsonb, 'x')", (str(uuid.uuid4()), tb))
    finally:
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute("DELETE FROM tenants WHERE id IN (%s, %s)", (ta, tb))
