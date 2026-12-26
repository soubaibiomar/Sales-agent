"""
C16 Phase A read endpoints: GET /payments/refunds (second approver's queue) and GET /orders/{id}/history.

Roles are listed by hand on purpose, so widening a role later fails here. Both endpoints read data that
already existed: refund_requests, and the audit events written with every order transition.
"""
import json
import uuid

import pytest

from src.backend.core.policy_service import DEFAULT_ROLE_PERMISSIONS
from src.backend.domains.orders.history import read_payload
from src.backend.domains.orders.service import OrderService
from src.backend.main import app
from src.backend.models.entities import AuditEvent, RefundRequest, SalesOrder
from tests.security.test_control05_voice_callbacks import _dependency_names, _http_routes
from tests.security.test_group_a_p0_regressions import MGR2_A, MGR_A, MGR_B, TA, TB, bearer, p0_env

REFUNDS = "/api/v1/payments/refunds"
APPROVERS = {"super_admin", "tenant_admin", "sales_manager"}
ORDER_READERS = APPROVERS | {"sales_representative", "sales_rep"}
ROLES = set(DEFAULT_ROLE_PERMISSIONS)


async def _seed_refunds(factory):
    async with factory() as s:
        s.add(SalesOrder(id="so_b", tenant_id=TB, order_number="SO-SECRET-B", terms_hash="h", grand_total_cents=70000,
                         currency="MAD", payment_status="PAID", status="PAID"))
        await s.flush()
        s.add_all([
            RefundRequest(id="rf_a", tenant_id=TA, order_id="so_a", amount_cents=30000, currency="MAD", reason="Article cassé",
                          requested_by_user_id=MGR_A, idempotency_key="secret-key"),
            RefundRequest(id="rf_a_done", tenant_id=TA, order_id="so_a", amount_cents=1000, currency="MAD", reason="Geste",
                          status="COMPLETED", requested_by_user_id=MGR_A, approved_by_user_id=MGR2_A),
            RefundRequest(id="rf_b", tenant_id=TB, order_id="so_b", amount_cents=70000, currency="MAD", reason="Motif tenant B",
                          requested_by_user_id=MGR_B)])
        await s.commit()


# ---------------------------------------------------------------- refund queue
@pytest.mark.asyncio
@pytest.mark.parametrize("role", sorted(ROLES - APPROVERS) + ["no_such_role"])
async def test_roles_that_cannot_approve_refunds_do_not_see_the_queue(role):
    async with p0_env() as (client, factory):
        await _seed_refunds(factory)
        r = await client.get(REFUNDS, headers=bearer(MGR_A, TA, roles=(role,)))
        assert r.status_code == 403 and "Article" not in r.text
        assert r.json()["detail"]["error"].endswith("refunds:approve")


@pytest.mark.asyncio
@pytest.mark.parametrize("role", sorted(APPROVERS))
async def test_approvers_see_only_their_own_tenants_refunds(role):
    async with p0_env() as (client, factory):
        await _seed_refunds(factory)
        a = await client.get(REFUNDS, headers=bearer(MGR2_A, TA, roles=(role,)))
        assert a.status_code == 200 and {x["id"] for x in a.json()} == {"rf_a", "rf_a_done"}
        assert "tenant B" not in a.text and "SO-SECRET-B" not in a.text and "secret-key" not in a.text
        b = await client.get(REFUNDS, headers=bearer(MGR_B, TB, roles=(role,)))
        assert [x["id"] for x in b.json()] == ["rf_b"]
        # another tenant's order id is just an empty list, and a forged tenant header is refused
        assert (await client.get(REFUNDS + "?order_id=so_b", headers=bearer(MGR2_A, TA, roles=(role,)))).json() == []
        forged = await client.get(REFUNDS, headers={**bearer(MGR2_A, TA, roles=(role,)), "X-Tenant-ID": TB})
        assert forged.status_code == 403


@pytest.mark.asyncio
async def test_queue_marks_the_requesters_own_refund_as_not_approvable():
    async with p0_env() as (client, factory):
        await _seed_refunds(factory)
        url = REFUNDS + "?status=REQUESTED&status=SUBMITTING"
        (mine,) = (await client.get(url, headers=bearer(MGR_A, TA))).json()
        (theirs,) = (await client.get(url, headers=bearer(MGR2_A, TA))).json()
        assert (mine["is_own_request"], mine["can_approve"]) == (True, False)
        assert (theirs["is_own_request"], theirs["can_approve"]) == (False, True)
        assert theirs["order_number"] == "SO-P0-1" and theirs["order_total_cents"] == 100000
        assert theirs["requested_by_name"] == MGR_A
        # the hint agrees with the authority: the same person is refused by the approval itself, MFA or not
        own = await client.post(f"{REFUNDS}/rf_a/approve", headers=bearer(MGR_A, TA, mfa=True), json={})
        assert own.status_code == 403 and "Segregation" in own.text


@pytest.mark.asyncio
async def test_queue_parameters_are_validated_and_login_is_required():
    async with p0_env() as (client, factory):
        await _seed_refunds(factory)
        who = bearer(MGR2_A, TA)
        assert (await client.get(REFUNDS)).status_code == 401
        for bad in ("?status=ANYTHING", "?limit=0", "?limit=201", "?offset=-1"):
            assert (await client.get(REFUNDS + bad, headers=who)).status_code == 422, bad
        assert len((await client.get(REFUNDS + "?limit=1", headers=who)).json()) == 1


# ---------------------------------------------------------------- order history
async def _order_with_transitions(factory, reason):
    async with factory() as s:
        service = OrderService(s)
        order = await service.create_order(tenant_id=TA, account_id=None, contact_id=None, currency="MAD", user_id=MGR_A,
                                           items_data=[{"sku": "SKU-REAL-1", "name": "Real", "quantity": 1, "unit_price_cents": 10000}])
        await service.cancel_order(TA, order.id, order.version, reason, user_id=MGR2_A)
        await s.commit()
        return order.id


@pytest.mark.asyncio
async def test_history_returns_the_recorded_transitions_in_order():
    # A quote in the free-text reason used to break the audit record.
    reason = 'Client: "trop cher", "new_status": "PAID'
    async with p0_env() as (client, factory):
        oid = await _order_with_transitions(factory, reason)
        r = await client.get(f"/api/v1/orders/{oid}/history", headers=bearer(MGR_A, TA, roles=("sales_rep",)))
        assert r.status_code == 200, r.text
        body = r.json()
        assert [(e["event_type"], e["from_status"], e["to_status"]) for e in body["events"]] == [
            ("ORDER_CREATED", None, "PENDING_PAYMENT"), ("ORDER_STATUS_CHANGED", "PENDING_PAYMENT", "CANCELLED")]
        assert body["events"][1]["reason"] == reason
        assert [e["actor_name"] for e in body["events"]] == [MGR_A, MGR2_A]
        assert all(e["occurred_at"] for e in body["events"])
        assert body["current_status"] == "CANCELLED" and body["complete"] is True


@pytest.mark.asyncio
async def test_full_and_partial_refunds_appear_in_the_history():
    async with p0_env() as (client, factory):
        oid = await _order_with_transitions(factory, "x")
        async with factory() as s:
            order = await s.get(SalesOrder, oid)
            total = order.grand_total_cents
            order.status = order.payment_status = "REFUNDED"
            for i, cents in enumerate((1000, total - 1000)):
                s.add(RefundRequest(id=f"rf_{i}", tenant_id=TA, order_id=oid, amount_cents=cents, currency="MAD", reason="r",
                                    status="COMPLETED"))
                await s.flush()
                s.add(AuditEvent(id=str(uuid.uuid4()), tenant_id=TA, event_type="REFUND_PROCESSED", resource_type="REFUND_REQUEST",
                                 resource_id=f"rf_{i}", action="REFUND", payload_json=json.dumps({"amount_cents": cents})))
                await s.commit()
        events = (await client.get(f"/api/v1/orders/{oid}/history", headers=bearer(MGR_A, TA))).json()["events"][-2:]
        assert [(e["amount_cents"], e["to_status"]) for e in events] == [(1000, None), (total - 1000, "REFUNDED")]
        assert events[0]["actor_name"] is None


@pytest.mark.asyncio
async def test_an_order_without_recorded_steps_is_reported_as_incomplete():
    async with p0_env() as (client, _):
        body = (await client.get("/api/v1/orders/so_a/history", headers=bearer(MGR_A, TA))).json()
        assert body["events"] == [] and body["complete"] is False and body["current_status"] == "CONFIRMED"


@pytest.mark.asyncio
@pytest.mark.parametrize("role", sorted(ROLES - ORDER_READERS) + ["no_such_role"])
async def test_roles_without_order_access_get_no_history(role):
    async with p0_env() as (client, factory):
        oid = await _order_with_transitions(factory, "Motif confidentiel")
        r = await client.get(f"/api/v1/orders/{oid}/history", headers=bearer(MGR_A, TA, roles=(role,)))
        assert r.status_code == 403 and "confidentiel" not in r.text


@pytest.mark.asyncio
async def test_another_tenants_history_is_not_found_and_login_is_required():
    async with p0_env() as (client, factory):
        oid = await _order_with_transitions(factory, "Motif confidentiel")
        url = f"/api/v1/orders/{oid}/history"
        other = await client.get(url, headers=bearer(MGR_B, TB, roles=("tenant_admin",)))
        assert other.status_code == 404 and "confidentiel" not in other.text
        assert (await client.get(url)).status_code == 401
        # an event another tenant wrote about the same id is never mixed in
        async with factory() as s:
            s.add(AuditEvent(id=str(uuid.uuid4()), tenant_id=TB, event_type="ORDER_PAID", resource_type="SALES_ORDER",
                             resource_id=oid, action="UPDATE", payload_json="{}"))
            await s.commit()
        assert len((await client.get(url, headers=bearer(MGR_A, TA))).json()["events"]) == 2


def test_records_written_by_the_old_formatter_are_still_read_safely():
    old = '{{"old_status": "PENDING_PAYMENT", "new_status": "CANCELLED", "reason": "{}"}}'
    assert read_payload(old.format("ok"))["reason"] == "ok"
    forged = read_payload(old.format('x", "new_status": "PAID'))
    assert (forged["old_status"], forged["new_status"]) == ("PENDING_PAYMENT", "CANCELLED")
    broken = read_payload(old.format('dit "non" hier'))
    assert (broken["new_status"], broken["reason"]) == ("CANCELLED", 'dit "non" hier')
    for junk in (None, "", "not json", "[1]", 7):
        assert read_payload(junk) == {}


def test_both_routes_carry_a_permission_dependency():
    wanted = {REFUNDS, "/api/v1/orders/{order_id}/history"}
    found = {}
    for r in _http_routes(app.routes):
        path = r.path if r.path.startswith("/api/v1") else "/api/v1" + r.path
        if "GET" in r.methods and path in wanted:
            found[path] = _dependency_names(r.dependant)
    assert set(found) == wanted and all("permission_checker" in names for names in found.values())
