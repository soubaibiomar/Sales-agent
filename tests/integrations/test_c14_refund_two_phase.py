"""
C14: refund approval never holds a PostgreSQL row lock across provider network I/O (real dev PostgreSQL under
sales_app_user with FORCE RLS; real loopback HTTP Stripe-shaped stub from c13_wire).

1. Two approvals racing for the same order ceiling: exactly one reaches the provider, the other is refused.
2. While the (slow) provider call is in flight, another transaction can take the order and refund row locks
   with NOWAIT: the approval holds none of them.
3. The same refund approved twice concurrently: one provider-side refund (same idempotency key).
4. A signed webhook that overtakes phase 3 completes the SUBMITTING refund (matched by selia_ref); phase 3
   then leaves it alone: exactly one REFUND ledger transaction.
5. A refund the provider refuses is durably FAILED (it survives the request's rollback) and frees the ceiling.
6. An ambiguous timeout is reconciled by lookup; when even the lookup fails the amount stays reserved, a competing
   refund is refused, a later refusal does not release it, and the resumed approval refunds exactly once.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import sys
import time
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

from src.backend.core.config import Settings
from src.backend.core.database import bind_tenant_context
from src.backend.domains.payments.service import PaymentProviderError, PaymentService, RefundExceedsPaidAmountError
from src.backend.integrations.providers.registry import ProviderRegistry
from src.backend.models.entities import PaymentTransaction, RefundRequest
from tests.integrations.c13_wire import ProviderStubs, WireStub
from tests.pg_target import PG_TARGET

PG_ASYNC = f"postgresql+psycopg://sales_app_user:sales_app_dev_password@{PG_TARGET}"
PG_APP = f"postgresql://sales_app_user:sales_app_dev_password@{PG_TARGET}"
PG_ADMIN = f"postgresql://postgres:postgres_dev_password_change_in_prod@{PG_TARGET}"
RUN = uuid.uuid4().hex[:8]
TENANT = f"t_c14rf_{RUN}"
USER_REQ, USER_A, USER_B = f"u_req_{RUN}", f"u_apa_{RUN}", f"u_apb_{RUN}"
PAY_SECRET = f"whsec_c14_{RUN}"


@pytest.fixture(scope="module")
def wire():
    stub = WireStub().start()
    stubs = ProviderStubs(stub, twilio_sid="ACc14", twilio_token="tok")
    yield {"stub": stub, "p": stubs}
    stub.stop()


@pytest.fixture(scope="module")
def tenant():
    with psycopg.connect(PG_APP) as c:
        c.execute("INSERT INTO tenants (id, name, slug, is_active) VALUES (%s, 'C14 refund', %s, true)", (TENANT, f"slug-{TENANT}"))
        c.execute("SELECT set_config('app.current_tenant_id', %s, true)", (TENANT,))
        for uid in (USER_REQ, USER_A, USER_B):
            c.execute("INSERT INTO users (id, tenant_id, email, hashed_password, full_name, is_active, mfa_enabled) "
                      "VALUES (%s, %s, %s, 'x', %s, true, true)", (uid, TENANT, f"{uid}@c14.test", uid))
        c.commit()
    yield TENANT
    with psycopg.connect(PG_ADMIN) as c:
        c.execute("DELETE FROM inbound_raw_events WHERE tenant_id = %s", (TENANT,))
        c.execute("DELETE FROM tenants WHERE id = %s", (TENANT,))
        c.commit()
        left = c.execute("SELECT (SELECT count(*) FROM refund_requests WHERE tenant_id=%s) + "
                         "(SELECT count(*) FROM sales_orders WHERE tenant_id=%s)", (TENANT, TENANT)).fetchone()[0]
        assert left == 0


def _seed_order(total: int, refunds: list[int]) -> tuple[str, list[str]]:
    """Order + captured intent + REQUESTED refunds inserted directly (as legacy rows may exist), so the
    approval-time ceiling, not the request-time one, is what is under test."""
    order_id, intent_id = str(uuid.uuid4()), str(uuid.uuid4())
    ids = []
    with psycopg.connect(PG_APP) as c:
        c.execute("SELECT set_config('app.current_tenant_id', %s, true)", (TENANT,))
        c.execute("INSERT INTO sales_orders (id, tenant_id, order_number, status, payment_status, version, currency, "
                  "subtotal_cents, discount_total_cents, tax_total_cents, grand_total_cents, terms_hash) "
                  "VALUES (%s,%s,%s,'PAID','PAID',1,'MAD',%s,0,0,%s,%s)",
                  (order_id, TENANT, f"ORD-C14-{uuid.uuid4().hex[:6]}", total, total, "d" * 64))
        c.execute("INSERT INTO payment_intents (id, tenant_id, order_id, provider, provider_intent_id, amount_cents, "
                  "currency, status) VALUES (%s,%s,%s,'STRIPE',%s,%s,'MAD','SUCCEEDED')",
                  (intent_id, TENANT, order_id, f"pi_c14_{uuid.uuid4().hex[:10]}", total))
        for amount in refunds:
            rid = str(uuid.uuid4())
            c.execute("INSERT INTO refund_requests (id, tenant_id, order_id, payment_intent_id, amount_cents, currency, "
                      "reason, status, requested_by_user_id) VALUES (%s,%s,%s,%s,%s,'MAD','c14','REQUESTED',%s)",
                      (rid, TENANT, order_id, intent_id, amount, USER_REQ))
            ids.append(rid)
        c.commit()
    return order_id, ids


def _registry(wire, read_timeout: float = 6.0) -> ProviderRegistry:
    return ProviderRegistry(Settings(
        _env_file=None, environment="development", payment_provider_mode="adapter",
        payment_api_base_url=wire["stub"].base_url, payment_api_key="sk_test_wire_lab",
        provider_read_timeout_seconds=read_timeout, provider_connect_timeout_seconds=1.0, provider_max_retries=0))


async def _approve(factory, reg, refund_id, approver):
    async with factory() as s:
        await bind_tenant_context(s, TENANT)
        try:
            r = await PaymentService(s, gateway=reg.payment).approve_and_process_refund(
                TENANT, refund_id, approver, step_up_mfa_verified=True)
            await s.commit()
            return r.status
        except RefundExceedsPaidAmountError:
            await s.rollback()
            return "REFUSED_CEILING"


def _nowait_probe(order_id: str, refund_id: str) -> dict:
    """Another connection tries to lock the rows without waiting while the provider call is in flight."""
    out = {}
    with psycopg.connect(PG_APP) as c:
        c.execute("SELECT set_config('app.current_tenant_id', %s, true)", (TENANT,))
        for name, sql, arg in (("order", "SELECT id FROM sales_orders WHERE id=%s FOR UPDATE NOWAIT", order_id),
                               ("refund", "SELECT status FROM refund_requests WHERE id=%s FOR UPDATE NOWAIT", refund_id)):
            try:
                row = c.execute(sql, (arg,)).fetchone()
                out[name] = ("locked_ok", row[0] if name == "refund" else None)
            except psycopg.errors.LockNotAvailable:
                out[name] = ("lock_held_by_approval", None)
                c.rollback()
                c.execute("SELECT set_config('app.current_tenant_id', %s, true)", (TENANT,))
        c.rollback()
    return out


@pytest.mark.asyncio
async def test_racing_approvals_respect_ceiling_and_release_locks_during_provider_io(wire, tenant):
    reg = _registry(wire)
    order_id, (ra, rb) = _seed_order(12000, [8000, 8000])
    wire["p"].refund_status = "succeeded"
    wire["p"].slow["stripe_refund"].extend([2.0, 2.0])
    before = wire["p"].side_effects["stripe_refund"]
    engine = create_async_engine(PG_ASYNC, pool_size=4)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        t_a = asyncio.create_task(_approve(factory, reg, ra, USER_A))
        t_b = asyncio.create_task(_approve(factory, reg, rb, USER_B))
        # wait until one approval is inside the provider call, then probe the locks
        deadline = time.time() + 5
        while wire["p"].side_effects["stripe_refund"] == before and time.time() < deadline:
            await asyncio.sleep(0.05)
        probe = await asyncio.to_thread(_nowait_probe, order_id, ra)
        results = sorted([await t_a, await t_b])
    finally:
        await engine.dispose()
    assert results == ["COMPLETED", "REFUSED_CEILING"], results
    assert wire["p"].side_effects["stripe_refund"] - before == 1
    assert probe["order"][0] == "locked_ok", probe
    assert probe["refund"][0] == "locked_ok", probe
    with psycopg.connect(PG_APP) as c:
        c.execute("SELECT set_config('app.current_tenant_id', %s, true)", (TENANT,))
        statuses = sorted(r[0] for r in c.execute("SELECT status FROM refund_requests WHERE order_id=%s", (order_id,)))
        refunded = c.execute("SELECT coalesce(sum(amount_cents),0) FROM payment_transactions WHERE order_id=%s "
                             "AND transaction_type='REFUND'", (order_id,)).fetchone()[0]
    assert statuses == ["COMPLETED", "REQUESTED"] and refunded == 8000


@pytest.mark.asyncio
async def test_same_refund_approved_twice_concurrently_refunds_once(wire, tenant):
    reg = _registry(wire)
    order_id, (rid,) = _seed_order(5000, [5000])
    wire["p"].slow["stripe_refund"].append(1.0)
    before = wire["p"].side_effects["stripe_refund"]
    engine = create_async_engine(PG_ASYNC, pool_size=4)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        r1, r2 = await asyncio.gather(_approve(factory, reg, rid, USER_A), _approve(factory, reg, rid, USER_B))
        async with factory() as s:
            await bind_tenant_context(s, TENANT)
            tx = (await s.execute(select(func.count()).select_from(PaymentTransaction).where(
                PaymentTransaction.order_id == order_id, PaymentTransaction.transaction_type == "REFUND"))).scalar()
    finally:
        await engine.dispose()
    assert {r1, r2} == {"COMPLETED"}
    assert wire["p"].side_effects["stripe_refund"] - before == 1  # provider-side refund created once
    assert tx == 1


@pytest.mark.asyncio
async def test_webhook_overtaking_phase_three_completes_once(wire, tenant):
    reg = _registry(wire)
    order_id, (rid,) = _seed_order(3000, [3000])
    wire["p"].refund_status = "succeeded"
    wire["p"].slow["stripe_refund"].append(1.5)
    engine = create_async_engine(PG_ASYNC, pool_size=4)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _webhook_while_in_flight():
        deadline = time.time() + 5
        while not [r for r in wire["p"].refunds.values() if r["metadata"].get("selia_ref") == rid] and time.time() < deadline:
            await asyncio.sleep(0.05)
        prov = [r for r in wire["p"].refunds.values() if r["metadata"].get("selia_ref") == rid][0]
        body = json.dumps({"id": f"evt_{uuid.uuid4().hex[:12]}", "type": "refund.updated",
                           "data": {"object": {"id": prov["id"], "status": "succeeded", "amount": 3000,
                                               "metadata": {"selia_ref": rid}}}})
        ts = int(time.time())
        sig = hmac.new(PAY_SECRET.encode(), f"{ts}.{body}".encode(), hashlib.sha256).hexdigest()
        async with factory() as s:
            await bind_tenant_context(s, TENANT)
            res = await PaymentService(s, gateway=reg.payment).process_webhook_event(
                tenant_id=TENANT, provider="STRIPE", raw_payload_str=body, signature=sig, webhook_secret=PAY_SECRET,
                timestamp=ts, require_timestamp=True, require_amount_match=True)
            await s.commit()
        return res["status"]

    try:
        approval, hook = await asyncio.gather(_approve(factory, reg, rid, USER_A), _webhook_while_in_flight())
        async with factory() as s:
            await bind_tenant_context(s, TENANT)
            refund = await s.get(RefundRequest, rid)
            tx = (await s.execute(select(func.count()).select_from(PaymentTransaction).where(
                PaymentTransaction.order_id == order_id, PaymentTransaction.transaction_type == "REFUND"))).scalar()
    finally:
        await engine.dispose()
    assert hook == "processed" and approval == "COMPLETED"
    assert refund.status == "COMPLETED" and refund.provider_refund_id and tx == 1


def _refund_row(refund_id: str) -> tuple:
    with psycopg.connect(PG_APP) as c:
        c.execute("SELECT set_config('app.current_tenant_id', %s, true)", (TENANT,))
        return c.execute("SELECT status, provider_refund_id FROM refund_requests WHERE id=%s", (refund_id,)).fetchone()


def _ledger(order_id: str) -> tuple:
    with psycopg.connect(PG_APP) as c:
        c.execute("SELECT set_config('app.current_tenant_id', %s, true)", (TENANT,))
        return c.execute("SELECT count(*), coalesce(sum(amount_cents),0) FROM payment_transactions WHERE order_id=%s "
                         "AND transaction_type='REFUND'", (order_id,)).fetchone()


@pytest.mark.asyncio
async def test_provider_refusal_is_durably_failed_and_frees_the_ceiling(wire, tenant):
    reg = _registry(wire)
    order_id, (refused, retry) = _seed_order(10000, [8000, 8000])
    wire["p"].refund_status = "succeeded"
    wire["p"].script["stripe_refund"].append((400, {}))
    engine = create_async_engine(PG_ASYNC, pool_size=4)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        # _approve never commits when the call raises: the session rolls back, exactly like the API request does.
        with pytest.raises(PaymentProviderError) as err:
            await _approve(factory, reg, refused, USER_A)
        assert not err.value.retryable
        assert _refund_row(refused) == ("FAILED", None)
        assert _ledger(order_id) == (0, 0)
        assert await _approve(factory, reg, retry, USER_A) == "COMPLETED"  # the ceiling was released
    finally:
        await engine.dispose()
    assert _ledger(order_id) == (1, 8000)
    with psycopg.connect(PG_APP) as c:
        c.execute("SELECT set_config('app.current_tenant_id', %s, true)", (TENANT,))
        assert c.execute("SELECT count(*) FROM audit_logs WHERE resource_id=%s AND event_type='REFUND_FAILED'",
                         (refused,)).fetchone()[0] == 1


@pytest.mark.asyncio
async def test_ambiguous_timeout_is_reconciled_by_lookup(wire, tenant):
    reg = _registry(wire, read_timeout=0.7)
    order_id, (rid,) = _seed_order(4000, [4000])
    wire["p"].refund_status = "succeeded"
    wire["p"].slow["stripe_refund"].append(1.5)  # the provider refunds, but its answer arrives too late
    before = wire["p"].side_effects["stripe_refund"]
    engine = create_async_engine(PG_ASYNC, pool_size=4)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        assert await _approve(factory, reg, rid, USER_A) == "COMPLETED"
    finally:
        await engine.dispose()
    assert wire["p"].side_effects["stripe_refund"] - before == 1
    assert _ledger(order_id) == (1, 4000)
    with psycopg.connect(PG_APP) as c:
        c.execute("SELECT set_config('app.current_tenant_id', %s, true)", (TENANT,))
        raw = c.execute("SELECT raw_response_json::text FROM payment_transactions WHERE order_id=%s", (order_id,)).fetchone()[0]
    assert "reconciled" in raw and "true" in raw


@pytest.mark.asyncio
@pytest.mark.parametrize("later_refusal", [400, 409])
async def test_unknown_outcome_stays_reserved_until_resolved_and_refunds_once(wire, tenant, later_refusal):
    order_id, (rid, competing) = _seed_order(10000, [8000, 8000])
    p = wire["p"]
    p.refund_status = "succeeded"
    before = p.side_effects["stripe_refund"]
    engine = create_async_engine(PG_ASYNC, pool_size=4)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        # The provider refunds but answers too late, and the reconciliation lookup is refused (401): outcome unknown.
        p.slow["stripe_refund"].append(1.5)
        p.script["stripe_refund_list"].append((401, {}))
        with pytest.raises(PaymentProviderError) as err:
            await _approve(factory, _registry(wire, read_timeout=0.7), rid, USER_A)
        assert err.value.retryable and _refund_row(rid)[0] == "SUBMITTING"
        assert await _approve(factory, _registry(wire), competing, USER_B) == "REFUSED_CEILING"
        # Resumed: the provider refuses and the lookup is unavailable. The reserved amount must not be released.
        p.script["stripe_refund"].append((later_refusal, {}))
        p.script["stripe_refund_list"].append((401, {}))
        with pytest.raises(PaymentProviderError) as err:
            await _approve(factory, _registry(wire), rid, USER_B)
        assert err.value.retryable and _refund_row(rid)[0] == "SUBMITTING"
        assert await _approve(factory, _registry(wire), competing, USER_B) == "REFUSED_CEILING"
        # Refused again, but this time the lookup finds the refund the first attempt created.
        p.script["stripe_refund"].append((400, {}))
        p.script["stripe_refund_list"].clear()
        assert await _approve(factory, _registry(wire), rid, USER_B) == "COMPLETED"
    finally:
        p.script["stripe_refund"].clear()
        p.script["stripe_refund_list"].clear()
        await engine.dispose()
    assert p.side_effects["stripe_refund"] - before == 1 and _ledger(order_id) == (1, 8000)
