"""
Phase C01 — Commercial-to-Academic MLOps Integration Security Tests.

Verifies that the commercial MLOps bridge (/api/v1/mlops/*):
1. Rejects unauthenticated requests (401).
2. Enforces RBAC (denies customer role with 403).
3. Rejects mismatched X-Tenant-ID headers (403) and binds upstream X-API-Key
   strictly from the verified RS256 SecurityContext.tenant_id.
4. Fails closed (503) when MLOps URL or tenant binding is unconfigured.
5. Enforces ai:manage + step-up MFA + configured mlops_admin_api_key on admin
   endpoints (drift simulation, promote, rollback), failing closed otherwise.
"""
from __future__ import annotations

import uuid
from unittest.mock import patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from src.backend.core.config import settings
from src.backend.core.database import AsyncSessionLocal, init_db
from src.backend.core.security import SecurityService
from src.backend.main import app
from src.backend.models.entities import Tenant, User


async def _seed_user(tenant_id: str, user_id: str, email: str) -> None:
    async with AsyncSessionLocal() as session:
        existing_t = await session.get(Tenant, tenant_id)
        if not existing_t:
            session.add(
                Tenant(
                    id=tenant_id,
                    name=f"Tenant {tenant_id}",
                    slug=f"slug-{tenant_id}-{uuid.uuid4().hex[:6]}",
                    is_active=True,
                )
            )
        existing_u = await session.get(User, user_id)
        if not existing_u:
            session.add(
                User(
                    id=user_id,
                    tenant_id=tenant_id,
                    email=email,
                    hashed_password="pbkdf2_sha256$600000$00$00",
                    full_name=f"User {user_id}",
                    is_active=True,
                    mfa_enabled=False,
                )
            )
        await session.commit()


@pytest_asyncio.fixture(autouse=True)
async def _ensure_schema():
    await init_db()


def _make_token(*, user_id: str, tenant_id: str, roles: list[str], mfa_verified: bool = False) -> str:
    token, _jti, _exp = SecurityService.create_access_token(
        user_id=user_id,
        tenant_id=tenant_id,
        email=f"{user_id}@example.test",
        roles=roles,
        permissions=[],
        mfa_verified=mfa_verified,
    )
    return token


@pytest.mark.asyncio
async def test_mlops_bridge_rejects_unauthenticated_requests():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r1 = await client.get("/api/v1/mlops/overview")
        r2 = await client.post("/api/v1/mlops/predict/lead/by-id", json={"lead_id": "LEAD-10000"})
        r3 = await client.post("/api/v1/mlops/monitoring/drift/simulate")
    assert r1.status_code == 401
    assert r2.status_code == 401
    assert r3.status_code == 401


@pytest.mark.asyncio
async def test_mlops_bridge_denies_customer_role():
    tid = f"t-cust-{uuid.uuid4().hex[:8]}"
    uid = f"u-cust-{uuid.uuid4().hex[:8]}"
    await _seed_user(tid, uid, f"{uid}@example.test")
    token = _make_token(user_id=uid, tenant_id=tid, roles=["customer"])
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/mlops/overview",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_mlops_bridge_fails_closed_when_unconfigured_or_unbound(monkeypatch):
    tid = f"t-unbound-{uuid.uuid4().hex[:8]}"
    uid = f"u-rep-{uuid.uuid4().hex[:8]}"
    await _seed_user(tid, uid, f"{uid}@example.test")
    token = _make_token(user_id=uid, tenant_id=tid, roles=["sales_rep"])
    monkeypatch.setattr(settings, "mlops_service_url", "")
    monkeypatch.setattr(settings, "mlops_tenant_keys", "")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r_no_url = await client.get(
            "/api/v1/mlops/overview",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r_no_url.status_code == 503

        monkeypatch.setattr(settings, "mlops_service_url", "http://127.0.0.1:8090")
        monkeypatch.setattr(settings, "mlops_tenant_keys", "tenant-atlas=key-atlas-secret")
        r_unbound = await client.get(
            "/api/v1/mlops/overview",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r_unbound.status_code == 503


@pytest.mark.asyncio
async def test_mlops_bridge_binds_tenant_server_side_and_rejects_spoofed_header(monkeypatch):
    tid = f"t-atlas-{uuid.uuid4().hex[:8]}"
    uid = f"u-atlas-{uuid.uuid4().hex[:8]}"
    await _seed_user(tid, uid, f"{uid}@example.test")
    token = _make_token(user_id=uid, tenant_id=tid, roles=["sales_rep"])
    monkeypatch.setattr(settings, "mlops_service_url", "http://127.0.0.1:8090")
    monkeypatch.setattr(
        settings,
        "mlops_tenant_keys",
        f"{tid}=atlas-bound-key,tenant-acme=acme-bound-key",
    )

    captured_headers = {}

    class _FakeResp:
        status_code = 200

        def json(self):
            return {"tenant_id": "tenant-atlas", "champion": {"version": 1}}

    async def _fake_upstream(method, url, *, payload, params, headers):
        captured_headers.update(headers)
        return _FakeResp()

    with patch("src.backend.api.mlops_bridge._send_upstream", new=_fake_upstream):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Spoofed X-Tenant-ID rejected by zero-trust auth middleware (403)
            r_spoof = await client.get(
                "/api/v1/mlops/overview",
                headers={
                    "Authorization": f"Bearer {token}",
                    "X-Tenant-ID": "tenant-acme",
                },
            )
            assert r_spoof.status_code == 403

            # Legitimate authenticated request resolves tenant key server-side
            resp = await client.get(
                "/api/v1/mlops/overview",
                headers={"Authorization": f"Bearer {token}"},
            )

    assert resp.status_code == 200
    body = resp.json()
    assert body["selia_tenant_id"] == tid
    assert body["selia_authenticated_user"] == uid
    assert captured_headers.get("X-API-Key") == "atlas-bound-key"
    assert "X-Tenant-ID" not in captured_headers


@pytest.mark.asyncio
async def test_mlops_bridge_admin_requires_permission_mfa_and_configured_key(monkeypatch):
    tid = f"t-adm-{uuid.uuid4().hex[:8]}"
    rep_uid = f"u-rep-{uuid.uuid4().hex[:8]}"
    adm_uid = f"u-adm-{uuid.uuid4().hex[:8]}"
    await _seed_user(tid, rep_uid, f"{rep_uid}@example.test")
    await _seed_user(tid, adm_uid, f"{adm_uid}@example.test")

    monkeypatch.setattr(settings, "mlops_service_url", "http://127.0.0.1:8090")
    monkeypatch.setattr(settings, "mlops_tenant_keys", f"{tid}=atlas-bound-key")
    monkeypatch.setattr(settings, "mlops_admin_api_key", "")

    rep_token = _make_token(user_id=rep_uid, tenant_id=tid, roles=["sales_rep"], mfa_verified=True)
    admin_no_mfa = _make_token(user_id=adm_uid, tenant_id=tid, roles=["tenant_admin"], mfa_verified=False)
    admin_mfa = _make_token(user_id=adm_uid, tenant_id=tid, roles=["tenant_admin"], mfa_verified=True)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Non-admin role -> 403
        r_rep = await client.post(
            "/api/v1/mlops/monitoring/drift/simulate",
            headers={"Authorization": f"Bearer {rep_token}"},
        )
        assert r_rep.status_code == 403

        # 2. Admin without step-up MFA -> 403
        r_no_mfa = await client.post(
            "/api/v1/mlops/monitoring/drift/simulate",
            headers={"Authorization": f"Bearer {admin_no_mfa}"},
        )
        assert r_no_mfa.status_code == 403

        # 3. Admin with MFA but mlops_admin_api_key unconfigured -> fail-closed 503
        r_no_key = await client.post(
            "/api/v1/mlops/monitoring/drift/simulate",
            headers={"Authorization": f"Bearer {admin_mfa}"},
        )
        assert r_no_key.status_code == 503

        # 4. Admin with MFA and configured admin key -> forwards X-Admin-Key
        monkeypatch.setattr(settings, "mlops_admin_api_key", "server-side-admin-secret")
        captured = {}

        class _FakeAdminResp:
            status_code = 200

            def json(self):
                return {"overall_drift_alert": True, "custom_controls": {"max_psi": 0.42}}

        async def _fake_upstream(method, url, *, payload, params, headers):
            captured.update(headers)
            return _FakeAdminResp()

        with patch("src.backend.api.mlops_bridge._send_upstream", new=_fake_upstream):
            r_ok = await client.post(
                "/api/v1/mlops/monitoring/drift/simulate",
                headers={"Authorization": f"Bearer {admin_mfa}"},
            )
        assert r_ok.status_code == 200
        assert captured.get("X-Admin-Key") == "server-side-admin-secret"
        assert captured.get("X-API-Key") == "atlas-bound-key"


@pytest.mark.asyncio
async def test_mlops_bridge_blocks_academic_demo_port_outside_development(monkeypatch):
    tid = f"t-iso-{uuid.uuid4().hex[:8]}"
    uid = f"u-iso-{uuid.uuid4().hex[:8]}"
    await _seed_user(tid, uid, f"{uid}@example.test")
    tok = _make_token(user_id=uid, tenant_id=tid, roles=["sales_rep"])

    monkeypatch.setattr(settings, "environment", "staging")
    monkeypatch.setattr(settings, "mlops_allow_academic_demo_port", False)
    monkeypatch.setattr(settings, "mlops_service_url", "http://127.0.0.1:8090")
    monkeypatch.setattr(settings, "mlops_tenant_keys", f"{tid}=comm-key")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/api/v1/mlops/overview", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 503
    assert "8090" in r.json()["detail"]

