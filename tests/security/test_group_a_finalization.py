"""
Group A finalisation (2026-11-30): financial permission granularity, credit-note integrity
and TOTP replay protection.

Positive and negative cases:
  * quote approval alone grants neither refund nor credit-note authority;
  * refund approval alone grants neither credit notes nor quote approval;
  * tenant admins keep the owner-approved capabilities through their default role;
  * credit notes need their permission + step-up MFA, are capped cumulatively against the
    original invoice, are attributed in the audit log and stay inside the caller's tenant;
  * a TOTP code proves a second factor once: replays within its validity window fail.
"""
import json
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from src.backend.core.policy_service import DEFAULT_ROLE_PERMISSIONS as R, policy_service
from src.backend.core.security import SecurityService
from src.backend.models.entities import AuditEvent, Invoice, User
from tests.security.test_group_a_p0_regressions import (
    MGR2_A, MGR_A, MGR_B, MGR_TOTP_SEED, TA, TB, bearer, p0_env,
)

FINANCIAL = ("quotes:approve", "refunds:approve", "invoices:credit_note")


# ---------------------------------------------------------------- permission matrix
def test_financial_permissions_are_independent_in_the_role_matrix():
    assert set(FINANCIAL) <= set(R["tenant_admin"])           # owner decision preserved
    assert set(FINANCIAL) <= set(R["sales_manager"])          # former coupling preserved explicitly
    for role in ("sales_rep", "sales_representative", "support_agent", "inventory_manager", "customer"):
        assert not set(FINANCIAL) & set(R[role]), role
    # holding only quotes:approve does not imply the others
    assert not policy_service.check_permission(["customer"], "refunds:approve")


def test_routes_require_the_specific_financial_permission():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2] / "src" / "backend" / "api"
    pay = (root / "payments.py").read_text(encoding="utf-8")
    inv = (root / "invoices.py").read_text(encoding="utf-8")
    approve = pay[pay.index('@router.post("/refunds/{refund_id}/approve"'):]
    assert 'require_permission("refunds:approve")' in approve.split("):")[0] + "):"
    credit = inv[inv.index('@router.post("/credit-note"'):]
    assert 'require_permission("invoices:credit_note")' in credit.split("):")[0] + "):"
    assert '"quotes:approve"' not in pay and '"quotes:approve"' not in inv


def test_n8n_can_never_hold_financial_authority():
    from src.backend.integrations.n8n import N8NIntegrationGateway
    assert set(FINANCIAL) <= N8NIntegrationGateway.PROHIBITED_ACTIONS


def test_new_permissions_are_seeded_and_migrated():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    seed = (root / "infra" / "init-db.sql").read_text(encoding="utf-8")
    mig = (root / "src" / "backend" / "migrations" / "019_financial_permission_split.sql").read_text(encoding="utf-8")
    for code in ("refunds:approve", "invoices:credit_note"):
        assert f"'{code}'" in seed and f"'{code}'" in mig


# ---------------------------------------------------------------- refunds
async def _refund(client, requester_headers, key):
    r = await client.post("/api/v1/payments/refunds", headers=requester_headers,
                          json={"order_id": "so_a", "amount_cents": 10000, "reason": "r", "idempotency_key": key})
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.mark.asyncio
async def test_quote_approval_alone_cannot_approve_refunds():
    async with p0_env() as (client, _):
        rid = await _refund(client, bearer(MGR_A, TA, roles=("customer",), perms=("orders:manage",)), "rk-q1")
        quote_only = bearer(MGR2_A, TA, roles=("customer",), perms=("quotes:approve",), mfa=True)
        r = await client.post(f"/api/v1/payments/refunds/{rid}/approve", headers=quote_only)
        assert r.status_code == 403 and "refunds:approve" in r.text


@pytest.mark.asyncio
async def test_refund_permission_approves_with_mfa_and_four_eyes_and_is_audited():
    async with p0_env() as (client, factory):
        requester = bearer(MGR_A, TA, roles=("customer",), perms=("orders:manage", "refunds:approve"), mfa=True)
        rid = await _refund(client, requester, "rk-r1")
        # separation of duties survives the new permission
        assert (await client.post(f"/api/v1/payments/refunds/{rid}/approve", headers=requester)).status_code == 403
        # no MFA -> refused
        no_mfa = bearer(MGR2_A, TA, roles=("customer",), perms=("refunds:approve",))
        assert (await client.post(f"/api/v1/payments/refunds/{rid}/approve", headers=no_mfa)).status_code == 403
        # second person with MFA -> approved and attributed
        approver = bearer(MGR2_A, TA, roles=("customer",), perms=("refunds:approve",), mfa=True)
        r = await client.post(f"/api/v1/payments/refunds/{rid}/approve", headers=approver)
        assert r.status_code == 200, r.text
        async with factory() as s:
            ev = (await s.execute(select(AuditEvent).where(AuditEvent.resource_id == rid))).scalars().first()
            assert ev is not None and ev.actor_id == MGR2_A


@pytest.mark.asyncio
async def test_tenant_admin_role_keeps_refund_authority():
    async with p0_env() as (client, _):
        rid = await _refund(client, bearer(MGR_A, TA, roles=("tenant_admin",), mfa=True), "rk-ta")
        r = await client.post(f"/api/v1/payments/refunds/{rid}/approve", headers=bearer(MGR2_A, TA, roles=("tenant_admin",), mfa=True))
        assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_refund_approval_cannot_cross_tenants():
    async with p0_env() as (client, _):
        rid = await _refund(client, bearer(MGR_A, TA, roles=("tenant_admin",), mfa=True), "rk-x")
        r = await client.post(f"/api/v1/payments/refunds/{rid}/approve", headers=bearer(MGR_B, TB, roles=("tenant_admin",), mfa=True))
        assert r.status_code in (400, 404)


# ---------------------------------------------------------------- credit notes
async def _seed_invoice(factory, tenant=TA, total=100000, inv_id="inv_a"):
    async with factory() as s:
        s.add(Invoice(id=inv_id, tenant_id=tenant, order_id="so_a", invoice_number=f"INV-{inv_id}", status="PAID",
                      currency="MAD", subtotal_cents=total, tax_total_cents=0, grand_total_cents=total,
                      terms_hash="h", invoice_hash="0" * 64, due_date=datetime.now(timezone.utc)))
        await s.commit()


def _cn(amount=None, inv="inv_a", **extra):
    body = {"original_invoice_id": inv, "reason": "Geste commercial"}
    if amount is not None:
        body["amount_cents"] = amount
    return {**body, **extra}


@pytest.mark.asyncio
async def test_credit_note_requires_its_own_permission():
    async with p0_env() as (client, factory):
        await _seed_invoice(factory)
        for perms in (("quotes:approve",), ("refunds:approve",)):
            r = await client.post("/api/v1/invoices/credit-note", json=_cn(1000),
                                  headers=bearer(MGR_A, TA, roles=("customer",), perms=perms, mfa=True))
            assert r.status_code == 403 and "invoices:credit_note" in r.text


@pytest.mark.asyncio
async def test_credit_note_requires_step_up_mfa():
    async with p0_env() as (client, factory):
        await _seed_invoice(factory)
        hdr = bearer(MGR_A, TA, roles=("customer",), perms=("invoices:credit_note",))
        assert (await client.post("/api/v1/invoices/credit-note", json=_cn(1000), headers=hdr)).status_code == 403
        assert (await client.post("/api/v1/invoices/credit-note", json=_cn(1000, mfa_code="000000"), headers=hdr)).status_code == 403
        code = SecurityService.generate_totp_code(MGR_TOTP_SEED)
        r = await client.post("/api/v1/invoices/credit-note", json=_cn(1000, mfa_code=code), headers=hdr)
        assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_credit_notes_are_capped_attributed_and_tenant_scoped():
    async with p0_env() as (client, factory):
        await _seed_invoice(factory)
        admin = bearer(MGR_A, TA, roles=("tenant_admin",), mfa=True)
        assert (await client.post("/api/v1/invoices/credit-note", json=_cn(150000), headers=admin)).status_code == 422
        first = await client.post("/api/v1/invoices/credit-note", json=_cn(60000), headers=admin)
        assert first.status_code == 201, first.text
        assert first.json()["grand_total_cents"] == -60000
        # cumulative: 60 000 + 50 000 > 100 000
        assert (await client.post("/api/v1/invoices/credit-note", json=_cn(50000), headers=admin)).status_code == 422
        # no amount -> credits exactly the remaining balance
        rest = await client.post("/api/v1/invoices/credit-note", json=_cn(), headers=admin)
        assert rest.status_code == 201 and rest.json()["grand_total_cents"] == -40000
        assert (await client.post("/api/v1/invoices/credit-note", json=_cn(), headers=admin)).status_code == 422
        # a credit note cannot itself be credited
        r = await client.post("/api/v1/invoices/credit-note", json=_cn(100, inv=first.json()["id"]), headers=admin)
        assert r.status_code == 400
        # another tenant cannot see or credit the invoice
        other = bearer(MGR_B, TB, roles=("tenant_admin",), mfa=True)
        assert (await client.post("/api/v1/invoices/credit-note", json=_cn(100), headers=other)).status_code == 404
        async with factory() as s:
            events = (await s.execute(select(AuditEvent).where(AuditEvent.event_type == "CREDIT_NOTE_ISSUED"))).scalars().all()
            assert len(events) == 2 and all(e.actor_id == MGR_A and e.tenant_id == TA for e in events)
            payload = events[0].payload if isinstance(events[0].payload, dict) else json.loads(events[0].payload)
            assert payload["issued_by"] == MGR_A and payload["reason"] == "Geste commercial"


# ---------------------------------------------------------------- TOTP replay
@pytest.mark.asyncio
async def test_totp_code_cannot_be_replayed():
    from src.backend.core.step_up import verify_user_totp
    async with p0_env() as (_, factory):
        code = SecurityService.generate_totp_code(MGR_TOTP_SEED)
        async with factory() as s:
            assert await verify_user_totp(s, TA, MGR_A, code) is True
            await s.commit()
        async with factory() as s:
            assert await verify_user_totp(s, TA, MGR_A, code) is False   # same code again
            assert await verify_user_totp(s, TA, MGR_A, "000000") is False
        # the step is per user: another user with the same seed is unaffected
        async with factory() as s:
            assert await verify_user_totp(s, TA, MGR2_A, code) is True
            await s.commit()
            assert (await s.get(User, MGR2_A)).mfa_last_used_step is not None


@pytest.mark.asyncio
async def test_replayed_totp_cannot_approve_a_second_refund():
    async with p0_env() as (client, _):
        requester = bearer(MGR_A, TA, roles=("customer",), perms=("orders:manage",))
        approver = bearer(MGR2_A, TA, roles=("customer",), perms=("refunds:approve",))   # no session MFA
        r1, r2 = await _refund(client, requester, "rk-p1"), await _refund(client, requester, "rk-p2")
        code = SecurityService.generate_totp_code(MGR_TOTP_SEED)
        assert (await client.post(f"/api/v1/payments/refunds/{r1}/approve", headers=approver, json={"mfa_code": code})).status_code == 200
        assert (await client.post(f"/api/v1/payments/refunds/{r2}/approve", headers=approver, json={"mfa_code": code})).status_code == 403


def test_login_mfa_verification_consumes_the_code():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2] / "src" / "backend" / "api" / "auth.py").read_text(encoding="utf-8")
    assert "consume_totp(db, user, req.mfa_code)" in src and "SecurityService.verify_totp(" not in src


# ---------------------------------------------------------------- voice action execution (A4)
from src.backend.models.entities import RefundRequest, SalesOrder  # noqa: E402
from src.backend.voice.action_executor import extract_target_ref  # noqa: E402


def test_target_reference_is_deterministic_and_unambiguous():
    assert extract_target_ref("Rembourse la commande SO-2026-0012 s'il te plaît") == "SO-2026-0012"
    assert extract_target_ref("approuve le bon po-2026-7") == "PO-2026-7"
    assert extract_target_ref("Rembourse la commande") is None
    assert extract_target_ref("Annule SO-1 et SO-2") is None   # ambiguous -> console


async def _voice(client, headers, text, user_code=True):
    cmd = await client.post("/api/v1/voice/copilot/command", headers=headers, json={"command_text": text})
    assert cmd.status_code == 200, cmd.text
    token = cmd.json()["action_preview"]["action_token"]
    code = SecurityService.generate_totp_code(MGR_TOTP_SEED) if user_code else "000000"
    return await client.post("/api/v1/voice/copilot/confirm-action", headers=headers,
                             json={"action_token": token, "totp_code": code})


async def _refund_status(factory, rid):
    async with factory() as s:
        return (await s.get(RefundRequest, rid)).status


@pytest.mark.asyncio
async def test_voice_confirmed_refund_is_executed_by_the_domain_service_and_audited():
    async with p0_env() as (client, factory):
        rid = await _refund(client, bearer(MGR_A, TA, roles=("customer",), perms=("orders:manage",)), "rk-v1")
        mgr = bearer(MGR2_A, TA, roles=("customer",), perms=("voice:copilot", "refunds:approve"))
        r = await _voice(client, mgr, "Rembourse la commande SO-P0-1")
        assert r.status_code == 200, r.text
        assert r.json()["executed"] is True and r.json()["result"]["refund_id"] == rid
        assert await _refund_status(factory, rid) == "COMPLETED"
        async with factory() as s:
            ev = (await s.execute(select(AuditEvent).where(AuditEvent.event_type == "VOICE_ACTION_EXECUTION"))).scalars().one()
            assert ev.actor_id == MGR2_A and ev.status == "SUCCESS" and ev.tenant_id == TA


@pytest.mark.asyncio
async def test_voice_refund_keeps_four_eyes():
    async with p0_env() as (client, factory):
        requester = bearer(MGR_A, TA, roles=("customer",), perms=("orders:manage", "voice:copilot", "refunds:approve"))
        rid = await _refund(client, requester, "rk-v2")
        r = await _voice(client, requester, "Rembourse la commande SO-P0-1")
        assert r.status_code == 200 and r.json()["executed"] is False
        assert r.json()["result"]["reason"] == "DOMAIN_REFUSED"
        assert await _refund_status(factory, rid) == "REQUESTED"


@pytest.mark.asyncio
async def test_voice_needs_the_domain_permission_not_just_voice_access():
    async with p0_env() as (client, factory):
        rid = await _refund(client, bearer(MGR_A, TA, roles=("customer",), perms=("orders:manage",)), "rk-v3")
        voice_only = bearer(MGR2_A, TA, roles=("customer",), perms=("voice:copilot", "quotes:approve"))
        r = await _voice(client, voice_only, "Rembourse la commande SO-P0-1")
        assert r.status_code == 403 and "refunds:approve" in r.text
        assert await _refund_status(factory, rid) == "REQUESTED"
        async with factory() as s:
            ev = (await s.execute(select(AuditEvent).where(AuditEvent.event_type == "VOICE_ACTION_EXECUTION"))).scalars().one()
            assert ev.status == "DENIED" and ev.actor_id == MGR2_A


@pytest.mark.asyncio
async def test_voice_without_valid_totp_executes_nothing():
    async with p0_env() as (client, factory):
        rid = await _refund(client, bearer(MGR_A, TA, roles=("customer",), perms=("orders:manage",)), "rk-v4")
        mgr = bearer(MGR2_A, TA, roles=("customer",), perms=("voice:copilot", "refunds:approve"), mfa=True)
        r = await _voice(client, mgr, "Rembourse la commande SO-P0-1", user_code=False)
        assert r.status_code == 403   # session MFA is not enough for spoken high-risk commands
        assert await _refund_status(factory, rid) == "REQUESTED"


@pytest.mark.asyncio
async def test_voice_cannot_reach_another_tenants_order():
    async with p0_env() as (client, factory):
        rid = await _refund(client, bearer(MGR_A, TA, roles=("customer",), perms=("orders:manage",)), "rk-v5")
        foreign = bearer(MGR_B, TB, roles=("customer",), perms=("voice:copilot", "refunds:approve"))
        r = await _voice(client, foreign, "Rembourse la commande SO-P0-1")
        assert r.status_code == 200 and r.json()["executed"] is False
        assert r.json()["result"]["reason"] == "TARGET_NOT_FOUND"
        assert await _refund_status(factory, rid) == "REQUESTED"


@pytest.mark.asyncio
async def test_voice_discount_override_is_console_only():
    async with p0_env() as (client, _):
        mgr = bearer(MGR2_A, TA, roles=("tenant_admin",))
        r = await _voice(client, mgr, "Applique une remise de 40% sur la commande SO-P0-2")
        assert r.status_code == 200 and r.json()["executed"] is False
        assert r.json()["result"]["reason"] == "CONSOLE_ONLY"


@pytest.mark.asyncio
async def test_voice_confirmed_order_cancellation_goes_through_the_state_machine():
    async with p0_env() as (client, factory):
        mgr = bearer(MGR2_A, TA, roles=("customer",), perms=("voice:copilot", "orders:manage"))
        r = await _voice(client, mgr, "Annule la commande SO-P0-2")
        assert r.status_code == 200, r.text
        assert r.json()["executed"] is True and r.json()["result"]["order_status"] == "CANCELLED"
        async with factory() as s:
            assert (await s.get(SalesOrder, "so_a2")).status == "CANCELLED"
        # an order the state machine does not allow to cancel stays as it was
        other = bearer(MGR_A, TA, roles=("customer",), perms=("voice:copilot", "orders:manage"))
        r = await _voice(client, other, "Annule la commande SO-P0-1")
        assert r.status_code == 200 and r.json()["executed"] is False
        assert r.json()["result"]["reason"] == "DOMAIN_REFUSED"
        async with factory() as s:
            assert (await s.get(SalesOrder, "so_a")).status == "CONFIRMED"


# ---------------------------------------------------------------- tenant switch under real RLS (report 15 open bug)
def test_tenant_switch_works_under_rls_and_never_carries_mfa_across_tenants():
    import asyncio
    asyncio.run(_tenant_switch_body(), loop_factory=asyncio.SelectorEventLoop)


async def _tenant_switch_body():
    import uuid
    from httpx import AsyncClient, ASGITransport
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from src.backend.main import app
    import src.backend.core.database as db_mod
    import src.backend.core.auth_middleware as mw
    from tests.security.test_group_a_p0_regressions import _dev_pg_url

    app_engine, su = create_async_engine(_dev_pg_url("app")), create_async_engine(_dev_pg_url("su"))
    try:
        async with app_engine.connect() as c:
            await c.execute(text("SELECT 1"))
    except Exception:
        await app_engine.dispose(); await su.dispose()
        pytest.skip("Local PostgreSQL not reachable")

    x = uuid.uuid4().hex[:8]
    ta, tb, tc, tdead = f"t_swA_{x}", f"t_swB_{x}", f"t_swC_{x}", f"t_swD_{x}"
    email, loner = f"multi_{x}@sw.test", f"loner_{x}@sw.test"
    seed = SecurityService.generate_totp_secret()
    users = {"ua": (f"u_swa_{x}", ta, email), "ub": (f"u_swb_{x}", tb, email), "uc": (f"u_swc_{x}", tc, email),
             "ud": (f"u_swd_{x}", tdead, email), "ul": (f"u_swl_{x}", ta, loner)}
    try:
        async with su.begin() as c:
            for t in (ta, tb, tc, tdead):
                await c.execute(text("INSERT INTO tenants(id,name,slug,is_active) VALUES (:t,:t,:t,:a)"), {"t": t, "a": t != tdead})
            for key, (uid, tid, em) in users.items():
                await c.execute(text("INSERT INTO users(id,tenant_id,email,hashed_password,full_name,mfa_enabled,mfa_secret) "
                                     "VALUES (:u,:t,:e,'x',:n,:m,:s)"),
                                {"u": uid, "t": tid, "e": em, "n": key, "m": key == "ub",
                                 "s": SecurityService.encrypt_mfa_secret(seed) if key == "ub" else None})
            for key, role in (("ua", "role_tenant_admin"), ("ub", "role_sales_manager"), ("ud", "role_sales_manager"), ("ul", "role_sales_rep")):
                uid, tid, _ = users[key]
                await c.execute(text("INSERT INTO user_roles(user_id,role_id,tenant_id) VALUES (:u,:r,:t)"), {"u": uid, "r": role, "t": tid})

        factory = async_sessionmaker(bind=app_engine, class_=AsyncSession, expire_on_commit=False)
        orig = db_mod.AsyncSessionLocal
        db_mod.AsyncSessionLocal = factory
        mw.AsyncSessionLocal = factory
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                def hdr(key, roles, mfa=True):
                    uid, tid, em = users[key]
                    tok, _, _ = SecurityService.create_access_token(uid, tid, em, roles, [], mfa_verified=mfa)
                    return {"Authorization": f"Bearer {tok}"}

                admin_a = hdr("ua", ["tenant_admin"], mfa=True)
                # 1. a real member switches (this always failed under RLS before)
                r = await client.post("/api/v1/tenants/switch", headers=admin_a, json={"target_tenant_id": tb})
                assert r.status_code == 200, r.text
                claims = SecurityService.decode_token(r.json()["access_token"])
                assert claims["tenant_id"] == tb and claims["sub"] == users["ub"][0]
                assert claims["roles"] == ["sales_manager"]          # roles of the target account, not the source
                assert claims.get("mfa_verified") is False            # MFA proven in tenant A is not carried over
                # 2. with the target account's own TOTP, the new session is MFA-verified; the code is single-use
                code = SecurityService.generate_totp_code(seed)
                r = await client.post("/api/v1/tenants/switch", headers=admin_a, json={"target_tenant_id": tb, "mfa_code": code})
                assert SecurityService.decode_token(r.json()["access_token"]).get("mfa_verified") is True
                r = await client.post("/api/v1/tenants/switch", headers=admin_a, json={"target_tenant_id": tb, "mfa_code": code})
                assert SecurityService.decode_token(r.json()["access_token"]).get("mfa_verified") is False
                # 3. non-members, unknown and inactive tenants get the same refusal (no enumeration)
                for target, who in ((tb, hdr("ul", ["sales_rep"])), (f"t_nope_{x}", admin_a), (tdead, admin_a)):
                    r = await client.post("/api/v1/tenants/switch", headers=who, json={"target_tenant_id": target})
                    assert r.status_code == 403 and "Cross-tenant access denied" in r.text, (target, r.text)
                # 4. a membership without any role is refused instead of getting a default role
                r = await client.post("/api/v1/tenants/switch", headers=admin_a, json={"target_tenant_id": tc})
                assert r.status_code == 403 and "No role" in r.text
        finally:
            db_mod.AsyncSessionLocal = orig
            mw.AsyncSessionLocal = orig
    finally:
        async with su.begin() as c:
            for uid, _, _ in users.values():
                await c.execute(text("DELETE FROM user_roles WHERE user_id=:u"), {"u": uid})
                await c.execute(text("DELETE FROM users WHERE id=:u"), {"u": uid})
            for t in (ta, tb, tc, tdead):
                await c.execute(text("DELETE FROM tenants WHERE id=:t"), {"t": t})
        await app_engine.dispose()
        await su.dispose()
