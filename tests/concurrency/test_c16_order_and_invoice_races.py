"""
One request, one order; one invoice, one number (audit of 2026-12-26: 20 identical orders sent at once made up to 19 rows
and later retries answered 500; 27 of 30 invoices issued at once were refused with 409).

HTTP scenarios run on PostgreSQL as `sales_app_user` under FORCE RLS; the number and replay rules on SQLite as well.
"""
import asyncio
import uuid

import pytest

import src.backend.domains.orders.service as orders
from src.backend.domains.invoicing.service import InvoicingService
from src.backend.domains.orders.service import IdempotencyConflictError, OrderError, OrderService
from src.backend.main import app
from tests.analytics.test_paid_order_revenue import on_db  # noqa: F401 - fixture
from tests.security.test_control05_scoping_and_refusals import API, run, world  # noqa: F401 - fixture


def order_body(key=None, **changes):
    item = {"sku": "S1", "name": "Item", "quantity": 1, "unit_price_cents": 500, **changes.pop("item", {})}
    return {"currency": "MAD", "idempotency_key": key, "items": [item], **changes}


def stock(w, sku="S1", on_hand=1000):
    w.su.execute("INSERT INTO inventory_items(id,tenant_id,warehouse_id,sku,on_hand_quantity) VALUES (%s,%s,%s,%s,%s)",
                 (uuid.uuid4().hex, w.t, w.id("wh"), sku, on_hand))


def rows(w, key):
    return w.su.execute("SELECT count(*) FROM sales_orders WHERE tenant_id=%s AND idempotency_key=%s", (w.t, key)).fetchone()[0]


# ---------------------------------------------------------------- orders
def test_twenty_identical_orders_at_once_make_one(world, monkeypatch):  # noqa: F811
    stock(world)

    async def body(client):
        async def send(**changes):
            return await client.post(f"{API}/orders", headers=world.headers("admin"), json=order_body(**changes))
        for _ in range(3):
            key = uuid.uuid4().hex
            answers = await asyncio.gather(*[send(key=key) for _ in range(20)])
            assert [r.status_code for r in answers] == [201] * 20, {r.text for r in answers if r.status_code != 201}
            assert len({r.json()["id"] for r in answers}) == 1 and rows(world, key) == 1
            assert (await send(key=key)).json() == answers[0].json()
        reserved = world.su.execute("SELECT reserved_quantity FROM inventory_items WHERE tenant_id=%s", (world.t,)).fetchone()[0]
        assert reserved == 3  # the stock is held once per order
        for change in ({"item": {"quantity": 2}}, {"item": {"unit_price_cents": 501}}, {"currency": "EUR"},
                       {"account_id": world.id("acc_amina")}, {"shipping_address_json": '{"city": "Rabat"}'}):
            r = await send(key=key, **change)
            assert r.status_code == 409 and answers[0].json()["order_number"] not in r.text, change
        assert rows(world, key) == 1
        without_key = await asyncio.gather(*[send(key=key) for key in (None, None, None, "", "")])
        assert len({r.json()["id"] for r in without_key}) == 5  # no key, no replay
    run(monkeypatch, body)


def test_a_key_never_shows_somebody_elses_order(world, monkeypatch):  # noqa: F811
    stock(world)

    async def body(client):
        send = lambda who, key: client.post(f"{API}/orders", headers=world.headers(who, only=["orders:manage"]), json=order_body(key))
        mine = await send("amina", "shared-key")
        assert mine.status_code == 201, mine.text
        theirs = await send("bilal", "shared-key")  # the row limits hide the order; the unique index does not
        assert theirs.status_code == 409 and mine.json()["order_number"] not in theirs.text and mine.json()["id"] not in theirs.text
        assert rows(world, "shared-key") == 1
    run(monkeypatch, body)


def test_a_quote_accepted_ten_times_at_once_makes_one_order(world, monkeypatch):  # noqa: F811
    first, second = world.quote("q_one", "amina"), world.quote("q_two", "amina")
    # The in-process lock only helps within one API process: without it, the database has to be enough.
    monkeypatch.setattr(orders, "get_quote_lock", lambda _key: asyncio.Lock())

    async def body(client):
        accept = lambda quote, key: client.post(f"{API}/orders/from-quote", headers=world.headers("amina"), json={
            "quote_id": quote, "expected_quote_version": 1, "idempotency_key": key})
        answers = await asyncio.gather(*[accept(first, "accept-1") for _ in range(10)])
        assert [r.status_code for r in answers] == [201] * 10, {r.text for r in answers if r.status_code != 201}
        assert len({r.json()["id"] for r in answers}) == 1 and rows(world, "accept-1") == 1
        assert (await accept(second, "accept-1")).status_code == 409  # not the first quote's order
        assert (await accept(second, "accept-2")).status_code == 201
    run(monkeypatch, body)


def test_a_taken_order_number_is_drawn_again(on_db, monkeypatch):  # noqa: F811
    async def scenario(shop, _other):
        async with shop.session() as s:
            taken = (await OrderService(s).get_order_by_id(shop.tenant, await shop.order(100))).order_number
        numbers = [taken, taken, "ORD-FREE"]
        monkeypatch.setattr(orders, "new_order_number", lambda: numbers.pop(0))
        create = lambda s: OrderService(s).create_order(shop.tenant, shop.account, None, "MAD", [
            {"sku": "SKU-1", "name": "Item", "quantity": 1, "unit_price_cents": 100}], idempotency_key="k", user_id=shop.rep)
        async with shop.session() as s:
            order = await create(s)
            assert order.order_number == "ORD-FREE" and len(order.items) == 1
        async with shop.session() as s:
            assert (await create(s)).id == order.id  # a replay needs no number
            with pytest.raises(IdempotencyConflictError):
                await OrderService(s).create_order(shop.tenant, None, None, "MAD", [
                    {"sku": "SKU-1", "name": "Item", "quantity": 1, "unit_price_cents": 100}], idempotency_key="k", user_id=shop.rep)
        monkeypatch.setattr(orders, "new_order_number", lambda: taken)
        with pytest.raises(OrderError, match="retry"):
            async with shop.session() as s:
                await OrderService(s).create_order(shop.tenant, None, None, "MAD", [], user_id=shop.rep)
        monkeypatch.undo()
    on_db(scenario)


def test_order_numbers_are_wide_enough():
    prefix, month, code = orders.new_order_number().split("-")
    assert prefix == "ORD" and len(month) == 6 and len(code) == 10 and code == code.upper()


# ---------------------------------------------------------------- unknown product
def test_an_unknown_product_is_the_clients_error(world, monkeypatch):  # noqa: F811
    stock(world, on_hand=1)
    quote = world.quote("q_unknown", "admin")
    world.su.execute("INSERT INTO quote_items(id,tenant_id,quote_id,sku_snapshot,name_snapshot,uom_snapshot,quantity,unit_price_cents,subtotal_cents,"
                     "tax_cents,total_cents) VALUES (%s,%s,%s,'NOPE','Nope','UNIT',1,1,1,0,1)", (uuid.uuid4().hex, world.t, quote))

    async def body(client):
        admin = world.headers("admin")
        r = await client.post(f"{API}/orders", headers=admin, json=order_body("k1", item={"sku": "nope"}))
        assert (r.status_code, r.json()["detail"]) == (422, "No inventory record found for SKU NOPE")
        r = await client.post(f"{API}/orders/from-quote", headers=admin, json={"quote_id": quote, "expected_quote_version": 1})
        assert (r.status_code, r.json()["detail"]) == (422, "No inventory record found for SKU NOPE")
        assert rows(world, "k1") == 0  # nothing is left behind, so the corrected request may use its key again
        r = await client.post(f"{API}/orders", headers=admin, json=order_body("k1"))
        assert r.status_code == 201
        r = await client.post(f"{API}/orders", headers=admin, json=order_body("k2"))
        assert r.status_code == 409  # known product, no stock left: as before
    run(monkeypatch, body)


def test_an_unhandled_error_tells_the_proxy_not_to_reuse_the_connection():
    handler = app.exception_handlers[Exception]
    from starlette.requests import Request
    answer = asyncio.run(handler(Request({"type": "http", "headers": []}), RuntimeError("secret detail")))
    assert answer.status_code == 500 and answer.headers["connection"] == "close" and b"secret" not in answer.body


# ---------------------------------------------------------------- invoices
def test_thirty_invoices_at_once_get_thirty_numbers(world, monkeypatch):  # noqa: F811
    """Across two sites and two roles: the series belongs to the tenant, so a site's user must not restart it."""
    desks = [("admin", None), ("mgr_casa", "casa")]
    for i in range(30):
        _user, site = desks[i % 2]
        world.su.execute("INSERT INTO sales_orders(id,tenant_id,order_number,status,payment_status,grand_total_cents,terms_hash,site_id) "
                         "VALUES (%s,%s,%s,'PAID','PAID',100,'h',%s)", (world.id(f"n{i}"), world.t, f"N-{i}", site and world.id(site)))

    async def body(client):
        issue = lambda i: client.post(f"{API}/invoices/from-order", json={"order_id": world.id(f"n{i}")},
                                      headers=world.headers(desks[i % 2][0], only=["orders:manage", "orders:read", "orders:read_all"]))
        answers = await asyncio.gather(*[issue(i) for i in range(30)])
        assert [r.status_code for r in answers] == [201] * 30, {r.text for r in answers if r.status_code != 201}
        numbers = sorted(r.json()["invoice_number"] for r in answers)
        assert [int(n.split("-")[2]) for n in numbers] == list(range(1, 31))  # no gap, no duplicate
        again = await asyncio.gather(*[issue(4) for _ in range(10)])  # one order's invoice asked for ten times at once
        assert {(r.status_code, r.json()["id"]) for r in again} == {(201, answers[4].json()["id"])}
    run(monkeypatch, body)


def test_the_invoice_asked_for_twice_at_once_is_one_and_credit_notes_are_not_it(on_db):  # noqa: F811
    async def scenario(shop, _other):
        order_id = await shop.paid(1_000)

        async def issue():
            async with shop.session() as s:
                return (await InvoicingService(s).create_invoice_from_order(shop.tenant, order_id)).id
        postgres = shop.factory.kw["bind"].dialect.name == "postgresql"
        ids = set(await asyncio.gather(*[issue() for _ in range(10)])) if postgres else {await issue()}
        assert len(ids) == 1
        async with shop.session() as s:
            note = await InvoicingService(s).create_credit_note(shop.tenant, ids.copy().pop(), "test", 100, shop.approver)
            assert note.invoice_number.endswith("-00001") and note.invoice_number.startswith("CN-")
        assert await issue() in ids
    on_db(scenario)
