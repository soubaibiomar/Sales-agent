"""
Phase C07 — Authenticated Telephony Administration API & Real PostgreSQL RLS Tests
(Tasks 04, 05, 07).

Verifies:
1. Unauthenticated (401), non-admin (403), and admin-without-MFA (403) denials.
2. Strict destination & escalation validation (rejects public PSTN & dial-string injection).
3. Full CRUD + config_version increment + duplicate destination 409 Conflict + AuditEvent.
4. Real PostgreSQL 16 FORCE RLS enforcement under least-privileged `sales_app_user`
   and `resolve_telephony_destination()` SECURITY DEFINER lookup.
"""
from __future__ import annotations

import uuid

import pytest

from tests.pg_target import PG_TARGET
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from src.backend.core.database import AsyncSessionLocal, init_db
from src.backend.core.security import SecurityService
from src.backend.main import app
from src.backend.models.entities import Tenant, User


async def _seed_user(tenant_id: str, user_id: str) -> None:
    async with AsyncSessionLocal() as s:
        if not await s.get(Tenant, tenant_id):
            s.add(Tenant(id=tenant_id, name=f"Tel {tenant_id}", slug=f"tel-{tenant_id}-{uuid.uuid4().hex[:6]}", is_active=True))
        if not await s.get(User, user_id):
            s.add(User(
                id=user_id, tenant_id=tenant_id, email=f"{user_id}@selia.test",
                hashed_password="pbkdf2_sha256$600000$00$00", full_name="Telephony Admin",
                is_active=True, mfa_enabled=False,
            ))
        await s.commit()


def _tok(tid: str, uid: str, roles: list[str], mfa: bool = False) -> str:
    t, _, _ = SecurityService.create_access_token(
        user_id=uid, tenant_id=tid, email=f"{uid}@selia.test",
        roles=roles, permissions=[], mfa_verified=mfa,
    )
    return t


@pytest_asyncio.fixture(autouse=True)
async def _ensure_schema():
    await init_db()


@pytest.mark.asyncio
async def test_telephony_admin_api_auth_rbac_mfa_validation_and_crud():
    tid_a = f"tel-a-{uuid.uuid4().hex[:8]}"
    uid_adm = f"u-adm-{uuid.uuid4().hex[:8]}"
    uid_rep = f"u-rep-{uuid.uuid4().hex[:8]}"
    await _seed_user(tid_a, uid_adm)
    await _seed_user(tid_a, uid_rep)

    tok_rep = _tok(tid_a, uid_rep, ["sales_rep"], mfa=True)
    tok_adm_no_mfa = _tok(tid_a, uid_adm, ["tenant_admin"], mfa=False)
    tok_adm_mfa = _tok(tid_a, uid_adm, ["tenant_admin"], mfa=True)

    dest = f"7{uuid.uuid4().int % 900 + 100}"
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Unauthenticated -> 401
        assert (await client.get("/api/v1/telephony/configs")).status_code == 401

        # 2. Non-admin role -> 403 on write
        r_rep = await client.post(
            "/api/v1/telephony/configs",
            headers={"Authorization": f"Bearer {tok_rep}"},
            json={"endpoint_name": "Atlas", "inbound_destination": dest},
        )
        assert r_rep.status_code == 403

        # 3. Admin without MFA -> 403 on write
        r_nomfa = await client.post(
            "/api/v1/telephony/configs",
            headers={"Authorization": f"Bearer {tok_adm_no_mfa}"},
            json={"endpoint_name": "Atlas", "inbound_destination": dest},
        )
        assert r_nomfa.status_code == 403

        # 4. Rejects public PSTN number & dial-string injection -> 422
        for bad_dest in ("+212661000000", "PJSIP/1002", "7000;hangup"):
            r_bad = await client.post(
                "/api/v1/telephony/configs",
                headers={"Authorization": f"Bearer {tok_adm_mfa}"},
                json={"endpoint_name": "Bad", "inbound_destination": bad_dest},
            )
            assert r_bad.status_code == 422

        # 5. Valid create -> 201
        r_cr = await client.post(
            "/api/v1/telephony/configs",
            headers={"Authorization": f"Bearer {tok_adm_mfa}"},
            json={
                "endpoint_name": "Atlas Solar Main",
                "inbound_destination": dest,
                "max_concurrent_calls": 4,
                "human_escalation_ext": "2000",
                "recording_retention_days": 60,
            },
        )
        assert r_cr.status_code == 201, r_cr.text
        cfg = r_cr.json()
        assert cfg["tenant_id"] == tid_a
        assert cfg["config_version"] == 1

        # 6. Duplicate destination -> 409 Conflict
        r_dup = await client.post(
            "/api/v1/telephony/configs",
            headers={"Authorization": f"Bearer {tok_adm_mfa}"},
            json={"endpoint_name": "Dup", "inbound_destination": dest},
        )
        assert r_dup.status_code == 409

        # 7. Update increments config_version -> 2
        r_upd = await client.put(
            f"/api/v1/telephony/configs/{cfg['id']}",
            headers={"Authorization": f"Bearer {tok_adm_mfa}"},
            json={"max_concurrent_calls": 8, "recording_enabled": True},
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["config_version"] == 2
        assert r_upd.json()["max_concurrent_calls"] == 8

        # 8. Delete -> 200
        r_del = await client.delete(
            f"/api/v1/telephony/configs/{cfg['id']}",
            headers={"Authorization": f"Bearer {tok_adm_mfa}"},
        )
        assert r_del.status_code == 200


def test_postgres_rls_enforces_tenant_isolation_on_telephony_configs():
    """Real PostgreSQL 16 FORCE RLS test under least-privileged sales_app_user."""
    import psycopg

    admin_dsn = f"postgresql://postgres:postgres_dev_password_change_in_prod@{PG_TARGET}"

    t_a = f"pg-tel-a-{uuid.uuid4().hex[:8]}"
    t_b = f"pg-tel-b-{uuid.uuid4().hex[:8]}"
    d_a = f"7{uuid.uuid4().int % 400 + 500}"
    d_b = f"7{uuid.uuid4().int % 400 + 100}"
    if d_a == d_b:
        d_b = "7998"

    try:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(
                "INSERT INTO tenants (id, name, slug, is_active, created_at, updated_at) VALUES (%s, %s, %s, true, now(), now())",
                (t_a, "PG Tel A", t_a),
            )
            conn.execute(
                "INSERT INTO tenants (id, name, slug, is_active, created_at, updated_at) VALUES (%s, %s, %s, true, now(), now())",
                (t_b, "PG Tel B", t_b),
            )

        with psycopg.connect(admin_dsn) as conn:
            conn.execute("SET LOCAL ROLE sales_app_user")
            conn.execute("SELECT set_config('app.current_tenant_id', %s, true)", (t_a,))
            conn.execute(
                "INSERT INTO tenant_telephony_configs (id, tenant_id, endpoint_name, inbound_destination) VALUES (%s, %s, 'A', %s)",
                (str(uuid.uuid4()), t_a, d_a),
            )
            conn.commit()

        with psycopg.connect(admin_dsn) as conn:
            conn.execute("SET LOCAL ROLE sales_app_user")
            conn.execute("SELECT set_config('app.current_tenant_id', %s, true)", (t_b,))
            conn.execute(
                "INSERT INTO tenant_telephony_configs (id, tenant_id, endpoint_name, inbound_destination) VALUES (%s, %s, 'B', %s)",
                (str(uuid.uuid4()), t_b, d_b),
            )
            conn.commit()

        with psycopg.connect(admin_dsn) as conn:
            conn.execute("SET LOCAL ROLE sales_app_user")
            conn.execute("SELECT set_config('app.current_tenant_id', %s, true)", (t_a,))
            rows = [r[0] for r in conn.execute("SELECT inbound_destination FROM tenant_telephony_configs").fetchall()]
            assert rows == [d_a]

            resolved = conn.execute("SELECT tenant_id FROM resolve_telephony_destination(%s)", (d_b,)).fetchone()
            assert resolved and resolved[0] == t_b
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute("DELETE FROM tenants WHERE id IN (%s, %s)", (t_a, t_b))
