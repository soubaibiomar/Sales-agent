"""
C16: refund approval with the payment simulator on real PostgreSQL (sales_app_user, FORCE RLS, foreign keys on).

create_refund_request does not store a payment intent. The simulator approval used to write the refund's own id as
payment_transactions.payment_intent_id: PostgreSQL refused the foreign key, the API answered 422 and the refund
stayed REQUESTED. SQLite does not enforce the key, so only a real database shows it.

1. Order paid, refunded in two parts and approved through the services: each REFUND ledger row carries the captured
   intent (never the declined one), MFA / four-eyes / ceiling still refuse, and a second approval adds nothing.
2. The same approval through the HTTP API answers 200.
3. A PAID order without a captured payment is refused with a business error and nothing is recorded.
4. A provider confirmation for a refund whose intent link is missing resolves the captured intent as well.
"""
from __future__ import annotations

import asyncio
import sys
import uuid
import warnings

import psycopg
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

if sys.platform == "win32":
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from src.backend.core.config import Settings
from src.backend.core.database import bind_tenant_context
from src.backend.core.security import SecurityService
from src.backend.domains.payments.service import (
    PaymentError, PaymentFailedError, PaymentService, RefundExceedsPaidAmountError, UnauthorizedRefundError,
)
from src.backend.integrations.providers.registry import ProviderRegistry
from src.backend.models.entities import RefundRequest
from tests.pg_target import PG_TARGET

PG_ASYNC = f"postgresql+psycopg://sales_app_user:sales_app_dev_password@{PG_TARGET}"
PG_APP = f"postgresql://sales_app_user:sales_app_dev_password@{PG_TARGET}"
PG_ADMIN = f"postgresql://postgres:postgres_dev_password_change_in_prod@{PG_TARGET}"
RUN = uuid.uuid4().hex[:8]
TENANT = f"t_c16rf_{RUN}"
USER_REQ, USER_APP = f"u_req_{RUN}", f"u_app_{RUN}"


@pytest.fixture(scope="module")
def tenant():
    with psycopg.connect(PG_APP) as c:
        c.execute("INSERT INTO tenants (id, name, slug, is_active) VALUES (%s, 'C16 refund', %s, true)",
                  (TENANT, f"slug-{TENANT}"))
        c.execute("SELECT set_config('app.current_tenant_id', %s, true)", (TENANT,))
        for uid in (USER_REQ, USER_APP):
            c.execute("INSERT INTO users (id, tenant_id, email, hashed_password, full_name, is_active, mfa_enabled) "
                      "VALUES (%s, %s, %s, 'x', %s, true, true)", (uid, TENANT, f"{uid}@c16.test", uid))
        c.commit()
    yield TENANT
    with psycopg.connect(PG_ADMIN) as c:
        c.execute("DELETE FROM tenants WHERE id = %s", (TENANT,))
        c.commit()
        assert c.execute("SELECT count(*) FROM refund_requests WHERE tenant_id = %s", (TENANT,)).fetchone()[0] == 0


@pytest.fixture
def simulator(monkeypatch):
    """The simulator whatever the machine's environment says."""
    import src.backend.integrations.providers.registry as registry
    reg = ProviderRegistry(Settings(_env_file=None, environment="development", payment_provider_mode="simulator"))
    monkeypatch.setattr(registry, "get_provider_registry", lambda: reg)
    return reg


@pytest_asyncio.fixture
async def factory(tenant, simulator):
    engine = create_async_engine(PG_ASYNC, pool_size=2)
    yield async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    await engine.dispose()


async def _run(factory, call):
    """One committed transaction with the tenant bound; a raised error rolls back, as an API request does."""
    async with factory() as s:
        await bind_tenant_context(s, TENANT)
        result = await call(PaymentService(s))
        await s.commit()
        return result


def _query(sql: str, *args) -> list[tuple]:
    with psycopg.connect(PG_APP) as c:
        c.execute("SELECT set_config('app.current_tenant_id', %s, true)", (TENANT,))
        rows = c.execute(sql, args)
        out = rows.fetchall() if rows.description else []
        c.commit()
        return out


def _refund_ledger(order_id: str) -> list[tuple]:
    return _query("SELECT payment_intent_id, amount_cents FROM payment_transactions "
                  "WHERE order_id = %s AND transaction_type = 'REFUND' ORDER BY created_at", order_id)


def _order(total: int, status: str = "PENDING_PAYMENT", payment_status: str = "UNPAID") -> str:
    order_id = str(uuid.uuid4())
    _query("INSERT INTO sales_orders (id, tenant_id, order_number, status, payment_status, version, currency, "
           "subtotal_cents, discount_total_cents, tax_total_cents, grand_total_cents, terms_hash) "
           "VALUES (%s,%s,%s,%s,%s,1,'MAD',%s,0,0,%s,%s)",
           order_id, TENANT, f"ORD-C16-{uuid.uuid4().hex[:6]}", status, payment_status, total, total, "d" * 64)
    return order_id


async def _paid_order(factory, total: int) -> tuple[str, str]:
    """An order paid through the service, after a first card was declined."""
    order_id = _order(total)
    declined = await _run(factory, lambda p: p.create_payment_intent(TENANT, order_id))

    async def _decline(p):
        with pytest.raises(PaymentFailedError):
            await p.confirm_payment_intent(TENANT, declined.id, "tok_sandbox_fail_card")
    await _run(factory, _decline)
    captured = await _run(factory, lambda p: p.create_payment_intent(TENANT, order_id))
    await _run(factory, lambda p: p.confirm_payment_intent(TENANT, captured.id))
    return order_id, captured.id


def _request(order_id: str, amount: int):
    return lambda p: p.create_refund_request(TENANT, order_id, amount, "Retour client", requested_by_user_id=USER_REQ)


def _approve(refund_id: str, by: str = USER_APP, mfa: bool = True):
    return lambda p: p.approve_and_process_refund(TENANT, refund_id, by, step_up_mfa_verified=mfa)


@pytest.mark.asyncio
async def test_simulator_approval_links_the_captured_intent_and_keeps_the_controls(factory):
    order_id, captured = await _paid_order(factory, 12000)
    first = await _run(factory, _request(order_id, 5000))

    with pytest.raises(UnauthorizedRefundError, match="MFA"):
        await _run(factory, _approve(first.id, mfa=False))
    with pytest.raises(UnauthorizedRefundError, match="Segregation"):
        await _run(factory, _approve(first.id, by=USER_REQ))
    with pytest.raises(RefundExceedsPaidAmountError):
        await _run(factory, _request(order_id, 7001))
    assert _refund_ledger(order_id) == []

    done = await _run(factory, _approve(first.id))
    assert done.status == "COMPLETED"
    again = await _run(factory, _approve(first.id))
    assert (again.status, again.provider_refund_id) == ("COMPLETED", done.provider_refund_id)
    assert _refund_ledger(order_id) == [(captured, 5000)]
    assert _query("SELECT payment_status FROM sales_orders WHERE id = %s", order_id) == [("PARTIALLY_REFUNDED",)]

    rest = await _run(factory, _request(order_id, 7000))
    await _run(factory, _approve(rest.id))
    assert _refund_ledger(order_id) == [(captured, 5000), (captured, 7000)]
    assert _query("SELECT status, payment_status FROM sales_orders WHERE id = %s", order_id) == [("REFUNDED", "REFUNDED")]
    assert _query("SELECT DISTINCT status, payment_intent_id, approved_by_user_id FROM refund_requests "
                  "WHERE order_id = %s", order_id) == [("COMPLETED", captured, USER_APP)]


@pytest.mark.asyncio
async def test_simulator_approval_through_the_api(factory, monkeypatch):
    import src.backend.core.auth_middleware as middleware
    import src.backend.core.database as database
    from src.backend.main import app
    monkeypatch.setattr(database, "AsyncSessionLocal", factory)
    monkeypatch.setattr(middleware, "AsyncSessionLocal", factory)

    def _bearer(user, *perms):
        token, _, _ = SecurityService.create_access_token(user, TENANT, f"{user}@c16.test", ["customer"], list(perms),
                                                          mfa_verified=True)
        return {"Authorization": f"Bearer {token}"}

    order_id, captured = await _paid_order(factory, 9000)
    unpaid_id = _order(9000, "PAID", "PAID")  # marked paid, but no payment was ever captured
    answers = []
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for oid in (order_id, unpaid_id):
            made = await client.post("/api/v1/payments/refunds", headers=_bearer(USER_REQ, "orders:manage"),
                                     json={"order_id": oid, "amount_cents": 9000, "reason": "Retour client"})
            assert made.status_code == 201, made.text
            answers.append(await client.post(f"/api/v1/payments/refunds/{made.json()['id']}/approve",
                                             headers=_bearer(USER_APP, "refunds:approve")))
    ok, refused = answers
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "COMPLETED"
    assert _refund_ledger(order_id) == [(captured, 9000)]
    assert refused.status_code == 400 and "no captured payment" in refused.json()["detail"], refused.text


@pytest.mark.asyncio
async def test_order_without_captured_payment_is_refused_and_nothing_is_recorded(factory):
    order_id = _order(8000)
    await _run(factory, lambda p: p.create_payment_intent(TENANT, order_id))  # never captured
    _query("UPDATE sales_orders SET status = 'PAID', payment_status = 'PAID' WHERE id = %s", order_id)
    refund = await _run(factory, _request(order_id, 8000))

    async def _refused_then_committed(p):
        # The voice copilot turns the refusal into an answer and its request still commits.
        with pytest.raises(PaymentError, match="no captured payment"):
            await _approve(refund.id)(p)
    await _run(factory, _refused_then_committed)

    assert _query("SELECT status, payment_intent_id, approved_by_user_id, provider_refund_id FROM refund_requests "
                  "WHERE id = %s", refund.id) == [("REQUESTED", None, None, None)]
    assert _refund_ledger(order_id) == []
    assert _query("SELECT payment_status FROM sales_orders WHERE id = %s", order_id) == [("PAID",)]


@pytest.mark.asyncio
async def test_finalizing_a_refund_without_a_link_resolves_the_captured_intent(factory):
    order_id, captured = await _paid_order(factory, 6000)
    refund = await _run(factory, _request(order_id, 6000))

    async def _provider_confirmation(p):
        row = await p.db.get(RefundRequest, refund.id)
        return await p._finalize_refund(TENANT, row, "provider_webhook", "re_confirmed", raw_response_json="{}")
    await _run(factory, _provider_confirmation)
    assert _refund_ledger(order_id) == [(captured, 6000)]
