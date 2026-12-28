"""
Control 05 (server-side authorization, P0): "role checks on tenant and site, deny by default, audit refus".

  1. Order ownership: a sales representative reads and totals only its own orders, everywhere an order shows up.
  2. Site limits: a user assigned to a site works only on that site; admins and unassigned users keep the tenant.
  3. Refusals: every 403 of a known caller lands in the append-only audit log, without personal data or secrets.

Everything runs through the real API on PostgreSQL as `sales_app_user`, under FORCE RLS and migration 032.
Expected roles and visible orders are written out by hand, so widening a role or a query later fails here.
"""
import asyncio
import json
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import src.backend.core.auth_middleware as auth_middleware
import src.backend.core.database as database
import src.backend.core.refusal_audit as refusal_audit
from src.backend.core.policy_service import DEFAULT_ROLE_PERMISSIONS
from src.backend.core.security import SecurityService
from src.backend.main import app
from tests.pg_target import PG_TARGET
from tests.security.test_group_a_p0_regressions import _dev_pg_url

API = "/api/v1"
ROOT = Path(__file__).resolve().parents[2]
USERS = {  # name: (role, site)
    "admin": ("tenant_admin", None), "manager": ("sales_manager", None), "amina": ("sales_rep", None),
    "bilal": ("sales_representative", None), "stock": ("inventory_manager", None), "agent": ("support_agent", None),
    "client": ("customer", None), "mgr_casa": ("sales_manager", "casa"), "rep_casa": ("sales_rep", "casa"),
    "rep_rabat": ("sales_rep", "rabat"), "stock_casa": ("inventory_manager", "casa"), "admin_casa": ("tenant_admin", "casa"),
}
CHILD_TABLES = ("order_items", "invoices", "payment_intents", "payment_transactions", "shipments", "return_authorizations")
ORDERS = {  # name: (created by, account, site, total). Powers of two: any sum tells which orders are in it.
    "amina": ("amina", None, None, 1), "bilal": ("bilal", None, None, 2), "for_amina": ("admin", "acc_amina", None, 4),
    "web": (None, None, None, 8), "casa": ("rep_casa", None, "casa", 16), "rabat": ("rep_rabat", None, "rabat", 32),
    "casa_desk": ("mgr_casa", None, "casa", 64), "legacy_casa_rep": ("rep_casa", None, None, 128),
}
ALL = set(ORDERS)
CASA = {"casa", "casa_desk"}
VISIBLE = {"admin": ALL, "manager": ALL, "admin_casa": ALL, "amina": {"amina", "for_amina"}, "bilal": {"bilal"},
           "mgr_casa": CASA, "rep_casa": {"casa"}, "rep_rabat": {"rabat"}}


def total(names):
    return sum(ORDERS[n][3] for n in names)


class World:
    def __init__(self):
        try:
            self.su = psycopg.connect(_dev_pg_url("su").replace("postgresql+psycopg://", "postgresql://"),
                                      autocommit=True, connect_timeout=3)
        except psycopg.OperationalError:
            pytest.skip(f"PostgreSQL at {PG_TARGET} not reachable")
        self.run = uuid.uuid4().hex[:8]
        self.t, self.other = self.id("t"), self.id("t_other")
        x = self.su.execute
        for t in (self.t, self.other):
            x("INSERT INTO tenants(id,name,slug) VALUES (%s,%s,%s)", (t, t, t))
        for site, t in (("casa", self.t), ("rabat", self.t), ("foreign", self.other)):
            x("INSERT INTO organization_sites(id,tenant_id,name,code) VALUES (%s,%s,%s,%s)", (self.id(site), t, site, site.upper()))
        for name, (_, site) in USERS.items():
            x("INSERT INTO users(id,tenant_id,email,hashed_password,full_name,site_id) VALUES (%s,%s,%s,'x',%s,%s)",
              (self.id(name), self.t, f"{self.id(name)}@selia.test", name, site and self.id(site)))
        x("INSERT INTO accounts(id,tenant_id,name,assigned_user_id) VALUES (%s,%s,'Atlas',%s)",
          (self.id("acc_amina"), self.t, self.id("amina")))
        x("INSERT INTO warehouses(id,tenant_id,code,name) VALUES (%s,%s,'W','W')", (self.id("wh"), self.t))
        for name, (by, account, site, cents) in ORDERS.items():
            self._order(self.t, name, by, account, site, cents)
        self._order(self.other, "foreign_order", None, None, None, 4096)

    def id(self, name):
        return f"{name}_{self.run}"[:36]

    def _order(self, t, name, by, account, site, cents):
        x, o = self.su.execute, self.id("o_" + name)
        x("INSERT INTO sales_orders(id,tenant_id,order_number,status,payment_status,currency,grand_total_cents,terms_hash,"
          "created_by_user_id,account_id,site_id) VALUES (%s,%s,%s,'CONFIRMED','PAID','MAD',%s,'h',%s,%s,%s)",
          (o, t, "SO-" + name, cents, by and self.id(by), account and self.id(account), site and self.id(site)))
        x("INSERT INTO order_items(id,tenant_id,order_id,sku,name,quantity,unit_price_cents,subtotal_cents,total_cents) "
          "VALUES (%s,%s,%s,'S','S',1,%s,%s,%s)", (self.id("it_" + name), t, o, cents, cents, cents))
        x("INSERT INTO invoices(id,tenant_id,order_id,invoice_number,subtotal_cents,tax_total_cents,grand_total_cents,terms_hash,"
          "invoice_hash,due_date) VALUES (%s,%s,%s,%s,%s,0,%s,'h','h',now())",
          (self.id("i_" + name), t, o, f"OLD-{name}", cents, cents))
        x("INSERT INTO payment_intents(id,tenant_id,order_id,provider_intent_id,amount_cents,status) VALUES (%s,%s,%s,%s,%s,'SUCCEEDED')",
          (self.id("pi_" + name), t, o, "pi_" + name, cents))
        x("INSERT INTO payment_transactions(id,tenant_id,payment_intent_id,order_id,amount_cents,provider_transaction_id) "
          "VALUES (%s,%s,%s,%s,%s,%s)", (self.id("tx_" + name), t, self.id("pi_" + name), o, cents, "tx_" + name))
        if t == self.t:
            x("INSERT INTO shipments(id,tenant_id,shipment_number,order_id,warehouse_id,carrier_code) VALUES (%s,%s,%s,%s,%s,'LOCAL')",
              (self.id("s_" + name), t, "SHP-" + name, o, self.id("wh")))
            x("INSERT INTO return_authorizations(id,tenant_id,rma_number,order_id,reason) VALUES (%s,%s,%s,%s,'r')",
              (self.id("r_" + name), t, "RMA-" + name, o))

    def quote(self, name, by, site=None):
        self.su.execute(
            "INSERT INTO quotes(id,tenant_id,quote_number,status,grand_total_cents,terms_hash,valid_until,created_by_user_id,site_id) "
            "VALUES (%s,%s,%s,'ISSUED',100,'h',now()+interval '9 days',%s,%s)",
            (self.id(name), self.t, "QT-" + name, self.id(by), site and self.id(site)))
        return self.id(name)

    def headers(self, name, mfa=True, only=None, **extra):
        """`only`: a custom role with exactly these permissions instead of the user's default role."""
        token = SecurityService.create_access_token(
            user_id=self.id(name), tenant_id=self.t, roles=["customer"] if only else [USERS[name][0]], permissions=only or [],
            email=f"{self.id(name)}@selia.test", mfa_verified=mfa)[0]
        return {"Authorization": f"Bearer {token}", **extra}

    def refusals(self, name=None):
        rows = self.su.execute(
            "SELECT actor_id, resource_id, action, status, ip_address, user_agent, payload, prev_hash, entry_hash, row_to_json(a)::text "
            "FROM audit_logs a WHERE tenant_id=%s AND event_type='AUTHZ_REFUSED' ORDER BY chain_seq", (self.t,)).fetchall()
        keys = ("actor", "route", "reason", "status", "ip", "agent", "payload", "prev", "hash", "raw")
        return [r for r in (dict(zip(keys, row)) for row in rows) if name is None or r["actor"] == self.id(name)]

    def chain(self):
        with self.su.transaction():
            self.su.execute("SELECT set_config('app.current_tenant_id', %s, true)", (self.t,))
            return self.su.execute("SELECT entries_checked, is_intact, first_broken_id FROM audit_verify_chain()").fetchone()

    def close(self):
        self.su.execute("DELETE FROM shipments WHERE tenant_id=%s", (self.t,))
        self.su.execute("DELETE FROM return_authorizations WHERE tenant_id=%s", (self.t,))
        self.su.execute("DELETE FROM tenants WHERE id = ANY(%s)", ([self.t, self.other],))
        self.su.close()


@pytest.fixture
def world():
    refusal_audit.reset_for_tests()
    w = World()
    yield w
    w.close()
    refusal_audit.reset_for_tests()


@asynccontextmanager
async def _client(monkeypatch, db_role="app"):
    engine = create_async_engine(_dev_pg_url(db_role), pool_size=10, max_overflow=20)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(database, "AsyncSessionLocal", factory)
    monkeypatch.setattr(auth_middleware, "AsyncSessionLocal", factory)
    try:
        async with AsyncClient(transport=ASGITransport(app=app, client=("203.0.113.77", 1)), base_url="http://t", timeout=30) as c:
            yield c
    finally:
        database.current_access_limits_ctx.set((None, None))
        await engine.dispose()


def run(monkeypatch, body, db_role="app"):
    async def main():
        async with _client(monkeypatch, db_role) as client:
            await body(client)
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)  # psycopg async refuses the Windows proactor loop


def names(world, rows, prefix="o_", key="id"):
    known = {world.id(prefix + n): n for n in ORDERS}
    return {known.get(r[key], r[key]) for r in rows}


def same_body(response):
    """The answer without its random correlation id."""
    detail = dict(response.json()["detail"])
    detail.pop("correlation_id")
    return response.status_code, detail


# ---------------------------------------------------------------- 1. order ownership
def test_only_managers_and_admins_hold_the_tenant_wide_permissions():
    holders = lambda code: {r for r, p in DEFAULT_ROLE_PERMISSIONS.items() if code in p or "*" in p}
    assert holders("orders:read_all") == {"super_admin", "tenant_admin", "sales_manager"}
    assert holders("sites:access_all") == {"super_admin", "tenant_admin"}
    assert holders("orders:read") == {"super_admin", "tenant_admin", "sales_manager", "sales_representative", "sales_rep"}


def test_lists_and_totals_hold_only_the_callers_orders(world, monkeypatch):
    async def body(client):
        for who, expected in VISIBLE.items():
            h = world.headers(who)
            orders = (await client.get(f"{API}/orders", headers=h)).json()
            assert names(world, orders) == expected, who
            assert sum(o["grand_total_cents"] for o in orders) == total(expected), who
            invoices = (await client.get(f"{API}/invoices", headers=h)).json()
            assert names(world, invoices, "i_") == expected and sum(i["grand_total_cents"] for i in invoices) == total(expected), who
            payments = (await client.get(f"{API}/payments/transactions", headers=h)).json()
            assert names(world, payments, "tx_") == expected and sum(p["amount_cents"] for p in payments) == total(expected), who
            shipments = (await client.get(f"{API}/logistics/shipments", headers=h)).json()
            assert names(world, shipments, "s_") == expected, who
            returns = (await client.get(f"{API}/support/rmas", headers=h)).json()
            assert names(world, returns, "r_") == expected, who
    run(monkeypatch, body)


def test_a_hidden_order_answers_exactly_like_one_that_does_not_exist(world, monkeypatch):
    async def body(client):
        h = world.headers("amina")
        for name in ("amina", "for_amina"):
            r = await client.get(f"{API}/orders/{world.id('o_' + name)}", headers=h)
            assert r.status_code == 200 and r.json()["id"] == world.id("o_" + name)
        for base, prefix in (("orders", "o_"), ("invoices", "i_"), ("logistics/shipments", "s_"), ("support/rmas", "r_")):
            answers = [same_body(await client.get(f"{API}/{base}/{i}", headers=h))
                       for i in (world.id(prefix + "bilal"), world.id(prefix + "foreign_order"), "does-not-exist")]
            assert answers == [(403, {"error": "Access denied."})] * 3, base
        r = await client.get(f"{API}/payments/transactions?order_id={world.id('o_bilal')}", headers=h)
        assert same_body(r) == (403, {"error": "Access denied."})
        # Tenant-wide callers keep the ordinary 404, for another tenant's order too.
        for i in (world.id("o_foreign_order"), "does-not-exist"):
            assert (await client.get(f"{API}/orders/{i}", headers=world.headers("manager"))).status_code == 404
    run(monkeypatch, body)


@pytest.mark.parametrize("db_role", ["app", "su"])  # su bypasses RLS: the queries must hold the limit on their own
def test_history_and_refund_queue_follow_the_orders_scope(world, monkeypatch, db_role):
    for name in ORDERS:
        world.su.execute(
            "INSERT INTO refund_requests(id,tenant_id,order_id,amount_cents,reason,status) VALUES (%s,%s,%s,1,'r','REQUESTED')",
            (world.id("rf_" + name), world.t, world.id("o_" + name)))

    async def body(client):
        for who, expected in VISIBLE.items():
            h = world.headers(who)
            for name in ORDERS:
                r = await client.get(f"{API}/orders/{world.id('o_' + name)}/history", headers=h)
                assert r.status_code == (200 if name in expected else 403), (who, name)
        hidden = [same_body(await client.get(f"{API}/orders/{i}/history", headers=world.headers("amina")))
                  for i in (world.id("o_bilal"), world.id("o_foreign_order"), "does-not-exist")]
        assert hidden == [(403, {"error": "Access denied."})] * 3
        assert (await client.get(f"{API}/orders/does-not-exist/history", headers=world.headers("manager"))).status_code == 404
        for who in ("admin", "manager", "mgr_casa"):
            r = await client.get(f"{API}/payments/refunds", headers=world.headers(who))
            assert r.status_code == 200 and names(world, r.json(), "rf_") == VISIBLE[who], who
    run(monkeypatch, body, db_role)


def test_a_refused_order_history_is_recorded_like_a_refused_order(world, monkeypatch):
    async def body(client):
        async def status(who, name, tail):
            return (await client.get(f"{API}/orders/{world.id('o_' + name)}{tail}", headers=world.headers(who))).status_code
        for tail in ("", "/history"):
            assert await status("amina", "amina", tail) == 200  # allowed: leaves no refusal
            assert await status("amina", "bilal", tail) == 403
            assert await status("rep_casa", "rabat", tail) == 403
    run(monkeypatch, body)
    rows = world.refusals()
    expected = [(world.id("amina"), "ORDER_NOT_ASSIGNED", "DENIED"), (world.id("rep_casa"), "SITE_MISMATCH", "DENIED")]
    for route in ("/{order_id}", "/{order_id}/history"):
        assert [(r["actor"], r["reason"], r["status"]) for r in rows if r["route"].endswith(route)] == expected, route
    assert len(rows) == 4 and world.chain() == (4, True, None)


def test_the_database_limits_queries_that_forget_the_scope(world, monkeypatch):
    """A route that queries without any scope, as a future endpoint, report or AI tool might."""
    probe = FastAPI()

    @probe.get("/probe")
    async def forgetful(_=Depends(auth_middleware.get_security_context), db: AsyncSession = Depends(database.get_db_session)):
        one = lambda q: db.execute(text(q))
        total_, count = (await one("SELECT coalesce(sum(grand_total_cents),0), count(*) FROM sales_orders")).one()
        children = {t: (await one(f"SELECT count(*) FROM {t}")).scalar() for t in CHILD_TABLES}
        await db.commit()  # the limits must survive a commit inside the request
        return {"total": int(total_), "count": count, "after_commit": (await one("SELECT count(*) FROM sales_orders")).scalar(), **children}

    async def body(client):
        async with AsyncClient(transport=ASGITransport(app=probe), base_url="http://test") as direct:
            for who, expected in VISIBLE.items():
                n = len(expected)
                r = await direct.get("/probe", headers=world.headers(who))
                assert r.json() == {"total": total(expected), "count": n, "after_commit": n, **dict.fromkeys(CHILD_TABLES, n)}, who
    run(monkeypatch, body)


def test_shipping_and_support_staff_still_work_on_every_order(world, monkeypatch):
    async def body(client):
        assert names(world, (await client.get(f"{API}/logistics/shipments", headers=world.headers("stock"))).json(), "s_") == ALL
        assert names(world, (await client.get(f"{API}/support/rmas", headers=world.headers("agent"))).json(), "r_") == ALL
        assert names(world, (await client.get(f"{API}/logistics/shipments", headers=world.headers("stock_casa"))).json(), "s_") == CASA
        for who in ("stock", "agent", "client"):
            assert (await client.get(f"{API}/orders", headers=world.headers(who))).status_code == 403, who
    run(monkeypatch, body)


def test_custom_roles_without_read_all_keep_their_operations(world, monkeypatch):
    """Order management and refund approval existed before orders:read_all and must not need it."""
    async def body(client):
        manage, approve = (world.headers(u, only=[p]) for u, p in (("client", "orders:manage"), ("stock", "refunds:approve")))
        refund = {"order_id": world.id("o_rabat"), "amount_cents": 5, "reason": "damaged"}
        r = await client.post(f"{API}/payments/refunds", headers=manage, json=refund)
        assert r.status_code == 201, r.text
        # The development payment simulator does not record the captured payment on the refund as real providers do.
        world.su.execute("UPDATE refund_requests SET payment_intent_id=%s WHERE id=%s", (world.id("pi_rabat"), r.json()["id"]))
        done = await client.post(f"{API}/payments/refunds/{r.json()['id']}/approve", headers=approve)
        assert done.status_code == 200, done.text
        assert (await client.get(f"{API}/orders", headers=manage)).status_code == 403  # managing is not listing
        elsewhere = await client.post(f"{API}/payments/refunds", headers=world.headers("rep_casa", only=["orders:manage"]), json=refund)
        assert same_body(elsewhere) == (403, {"error": "Access denied."})  # the site limit still applies
        assert [e["reason"] for e in world.refusals("rep_casa")] == ["SITE_MISMATCH"]
    run(monkeypatch, body)


def test_an_operations_permission_does_not_widen_the_order_lists(world, monkeypatch):
    """Shipping work lifts the ownership limit in the database, so here only the queries keep the lists to the owner."""
    async def body(client):
        h = world.headers("amina", only=["orders:read", "logistics:manage"])
        for path, prefix in (("orders", "o_"), ("invoices", "i_"), ("payments/transactions", "tx_")):
            r = await client.get(f"{API}/{path}", headers=h)
            assert r.status_code == 200 and names(world, r.json(), prefix) == VISIBLE["amina"], path
        assert (await client.get(f"{API}/orders/{world.id('o_bilal')}", headers=h)).status_code == 403
    run(monkeypatch, body)


def test_replaying_a_colleagues_quote_does_not_return_its_order(world, monkeypatch):
    quote = world.quote("q1", "bilal")

    async def body(client):
        req = {"quote_id": quote, "expected_quote_version": 1, "idempotency_key": "k-" + world.run}
        first = await client.post(f"{API}/orders/from-quote", headers=world.headers("bilal"), json=req)
        assert first.status_code == 201 and first.json()["created_by_user_id"] == world.id("bilal"), first.text
        replay = await client.post(f"{API}/orders/from-quote", headers=world.headers("bilal"), json=req)
        assert replay.status_code == 201 and replay.json()["id"] == first.json()["id"]
        for forged in (req, {**req, "idempotency_key": None}, {**req, "quote_id": "nope"}):
            r = await client.post(f"{API}/orders/from-quote", headers=world.headers("amina"), json=forged)
            assert same_body(r) == (403, {"error": "Access denied."}), forged
        assert world.su.execute("SELECT count(*) FROM sales_orders WHERE quote_id=%s", (quote,)).fetchone() == (1,)
    run(monkeypatch, body)


# ---------------------------------------------------------------- 2. sites
def test_another_sites_order_is_refused_and_the_own_sites_is_not(world, monkeypatch):
    async def body(client):
        for who in ("mgr_casa", "rep_casa"):
            h = world.headers(who)
            assert (await client.get(f"{API}/orders/{world.id('o_casa')}", headers=h)).status_code == 200, who
            for hidden in ("rabat", "web", "legacy_casa_rep"):  # another site, and rows without a site
                assert (await client.get(f"{API}/orders/{world.id('o_' + hidden)}", headers=h)).status_code == 403, (who, hidden)
            assert (await client.get(f"{API}/orders?site_id={world.id('casa')}", headers=h)).status_code == 200
            assert (await client.get(f"{API}/orders?site_id={world.id('rabat')}", headers=h)).status_code == 403
        for who in ("admin", "admin_casa", "manager"):
            h = world.headers(who)
            assert (await client.get(f"{API}/orders/{world.id('o_rabat')}", headers=h)).status_code == 200, who
            rows = (await client.get(f"{API}/orders?site_id={world.id('rabat')}", headers=h)).json()
            assert names(world, rows) == {"rabat"}, who
    run(monkeypatch, body)


def test_a_site_manager_cannot_change_another_sites_orders(world, monkeypatch):
    async def body(client):
        h, target = world.headers("mgr_casa"), world.id("o_rabat")
        before = world.su.execute("SELECT md5(o::text) FROM sales_orders o WHERE id=%s", (target,)).fetchone()
        line = {"sku": "S", "name": "S", "quantity": 1, "unit_price_cents": 1}
        attempts = [("orders/" + target + "/cancel", {"reason": "x", "expected_version": 1}),
                    ("orders", {"items": [line], "site_id": world.id("rabat")}),
                    ("invoices/from-order", {"order_id": target}),
                    ("payments/intents", {"order_id": target}),
                    ("payments/refunds", {"order_id": target, "amount_cents": 1, "reason": "because",
                                          "payment_intent_id": world.id("pi_rabat"), "idempotency_key": "r" + world.run})]
        for path, payload in attempts:
            r = await client.post(f"{API}/{path}", headers=h, json=payload)
            assert r.status_code == 403, f"{path}: {r.status_code} {r.text[:200]}"
        assert world.su.execute("SELECT md5(o::text) FROM sales_orders o WHERE id=%s", (target,)).fetchone() == before
        for table, n in (("invoices", len(ORDERS)), ("payment_intents", len(ORDERS)), ("sales_orders", len(ORDERS)), ("refund_requests", 0)):
            assert world.su.execute(f"SELECT count(*) FROM {table} WHERE tenant_id=%s", (world.t,)).fetchone() == (n,), table
    run(monkeypatch, body)


def test_quotes_follow_the_site_and_new_records_are_filed_under_it(world, monkeypatch):
    casa, rabat = world.quote("q_casa", "rep_casa", "casa"), world.quote("q_rabat", "rep_rabat", "rabat")

    async def body(client):
        h = world.headers("rep_casa")
        assert [q["id"] for q in (await client.get(f"{API}/quotes", headers=h)).json()] == [casa]
        assert {q["id"] for q in (await client.get(f"{API}/quotes", headers=world.headers("amina"))).json()} == {casa, rabat}
        assert (await client.get(f"{API}/quotes/{casa}", headers=h)).status_code == 200
        for path in (rabat, rabat + "/document", "does-not-exist"):
            assert (await client.get(f"{API}/quotes/{path}", headers=h)).status_code == 403, path
        assert (await client.post(f"{API}/quotes", headers=h, json={"site_id": world.id("rabat")})).status_code == 403
        made = await client.post(f"{API}/quotes", headers=h, json={})
        assert made.status_code == 201, made.text
        r = await client.post(f"{API}/orders/from-quote", headers=h, json={"quote_id": rabat, "expected_quote_version": 1})
        assert r.status_code in (400, 403) and "id" not in r.json()
        # A tenant-wide manager converts the quote: the order stays with the quote's site.
        order = await client.post(f"{API}/orders/from-quote", headers=world.headers("manager"),
                                  json={"quote_id": casa, "expected_quote_version": 1})
        assert order.status_code == 201 and order.json()["site_id"] == world.id("casa"), order.text
        site = world.su.execute("SELECT site_id FROM quotes WHERE id=%s", (made.json()["id"],)).fetchone()
        assert site == (world.id("casa"),)
    run(monkeypatch, body)


def test_tenant_wide_figures_and_administration_are_refused_to_a_site_manager(world, monkeypatch):
    async def body(client):
        for path in ("analytics/overview", "analytics/sales", "analytics/forecast", "audit/logs"):
            assert (await client.get(f"{API}/{path}", headers=world.headers("mgr_casa"))).status_code == 403, path
            assert (await client.get(f"{API}/{path}", headers=world.headers("manager"))).status_code == 200, path
        sites = lambda who: client.get(f"{API}/tenants/current/sites", headers=world.headers(who))
        assert [s["id"] for s in (await sites("mgr_casa")).json()] == [world.id("casa")]
        assert {s["id"] for s in (await sites("manager")).json()} == {world.id("casa"), world.id("rabat")}
    run(monkeypatch, body)


def test_assigning_a_site_applies_to_tokens_already_issued(world, monkeypatch):
    async def body(client):
        url, manager = f"{API}/users/{world.id('manager')}/site", world.headers("manager")
        assert len((await client.get(f"{API}/orders", headers=manager)).json()) == len(ALL)
        admin, casa = world.headers("admin"), {"site_id": world.id("casa")}
        assert (await client.put(url, headers=world.headers("admin", mfa=False), json=casa)).status_code == 403
        assert (await client.put(url, headers=manager, json=casa)).status_code == 403
        assert (await client.put(url, headers=admin, json={"site_id": world.id("foreign")})).status_code == 404
        assert (await client.put(url, headers=admin, json={})).status_code == 422, "null must be explicit"
        assert len((await client.get(f"{API}/orders", headers=manager)).json()) == len(ALL)
        r = await client.put(url, headers=admin, json=casa)
        assert r.status_code == 200 and r.json()["site_id"] == world.id("casa"), r.text
        assert names(world, (await client.get(f"{API}/orders", headers=manager)).json()) == CASA
        assert (await client.put(url, headers=admin, json={"site_id": None})).status_code == 200
        assert len((await client.get(f"{API}/orders", headers=manager)).json()) == len(ALL)
        made = await client.post(f"{API}/tenants/current/sites", headers=admin, json={"name": "Tanger", "code": "tng"})
        assert made.status_code == 201 and made.json()["code"] == "TNG", made.text
        logged = [r[0] for r in world.su.execute("SELECT event_type FROM audit_logs WHERE tenant_id=%s AND status='SUCCESS' "
                                                 "ORDER BY chain_seq", (world.t,))]
        assert logged == ["USER_SITE_ASSIGNED", "USER_SITE_ASSIGNED", "SITE_CREATED"]
    run(monkeypatch, body)


def test_invoice_numbers_stay_unique_when_a_site_manager_issues_them(world, monkeypatch):
    """Numbers come from a count. Counting only the visible invoices would reuse a fiscal number."""
    async def body(client):
        issued = []
        for who, order in (("admin", "web"), ("admin", "rabat"), ("mgr_casa", "casa"), ("admin", "bilal")):
            world.su.execute("DELETE FROM invoices WHERE id=%s", (world.id("i_" + order),))
            r = await client.post(f"{API}/invoices/from-order", headers=world.headers(who), json={"order_id": world.id("o_" + order)})
            assert r.status_code == 201, r.text
            issued.append(int(r.json()["invoice_number"].rsplit("-", 1)[1]))
        assert issued == [1, 2, 3, 4]
    run(monkeypatch, body)


# ---------------------------------------------------------------- 3. refusals in the audit log
def test_each_kind_of_refusal_is_recorded_with_its_reason(world, monkeypatch):
    async def body(client):
        get = lambda who, path, **extra: client.get(f"{API}/{path}", headers=world.headers(who, **extra))
        assert (await get("amina", "analytics/overview")).status_code == 403
        assert (await get("amina", "orders", **{"X-Tenant-ID": world.other})).status_code == 403
        assert (await get("amina", f"orders/{world.id('o_bilal')}")).status_code == 403
        assert (await get("rep_casa", f"orders/{world.id('o_rabat')}")).status_code == 403
        assert (await get("mgr_casa", "analytics/overview")).status_code == 403
        assert (await get("client", "sales-intel/leads/l1/next-actions")).status_code == 403  # checked inside the route
        assert (await client.put(f"{API}/users/{world.id('amina')}/site", headers=world.headers("admin", mfa=False),
                                 json={"site_id": None})).status_code == 403
        assert (await get("amina", "orders")).status_code == 200  # an allowed request leaves no refusal
    run(monkeypatch, body)
    rows = world.refusals()
    assert [(r["actor"], r["reason"]) for r in rows] == [
        (world.id("amina"), "MISSING_PERMISSION"), (world.id("amina"), "TENANT_MISMATCH"),
        (world.id("amina"), "ORDER_NOT_ASSIGNED"), (world.id("rep_casa"), "SITE_MISMATCH"),
        (world.id("mgr_casa"), "SITE_LIMITED"), (world.id("client"), "POLICY_DENIED"), (world.id("admin"), "MFA_REQUIRED")]
    assert {r["status"] for r in rows} == {"DENIED"}
    assert rows[0]["payload"]["permission"] == "analytics:read" and rows[0]["payload"]["roles"] == ["sales_rep"]
    assert rows[2]["route"].endswith("/{order_id}"), rows[2]["route"]
    assert world.chain() == (len(rows), True, None)
    assert [r["prev"] for r in rows[1:]] == [r["hash"] for r in rows[:-1]]


def test_a_refusal_row_holds_no_personal_data_or_secret(world, monkeypatch):
    planted = ["karim.tazi@example.ma", "+212661234567", "sk_live_planted_secret", "BE123456", "203.0.113.77", world.other,
               "selia.test", "agent-planted", world.id("o_bilal")]

    async def body(client):
        h = world.headers("amina", **{"X-Correlation-ID": planted[0], "User-Agent": planted[7], "Cookie": f"s={planted[2]}"})
        planted.append(h["Authorization"].split()[1])
        for path in (planted[0], planted[1], planted[8]):
            assert (await client.get(f"{API}/orders/{path}?phone={planted[1]}&token={planted[2]}", headers=h)).status_code == 403
        assert (await client.post(f"{API}/orders", headers=h, json={"items": [], "note": planted[3]})).status_code in (403, 422)
        assert (await client.get(f"{API}/orders", headers={**h, "X-Tenant-ID": world.other})).status_code == 403
        assert (await client.get(f"{API}/audit/logs", headers=h)).status_code == 403
    run(monkeypatch, body)
    rows = world.refusals()
    assert len(rows) >= 5
    for row in rows:
        for value in planted:
            assert value not in row["raw"], f"{value[:30]} stored in the audit log"
        assert row["agent"] is None and row["ip"] == "203.0.113.0/24" and "correlation_id" not in row["payload"]
    refs = [r["payload"]["path_refs"]["order_id"] for r in rows if "path_refs" in r["payload"]]
    assert len(set(refs)) == 3 and all(len(r) == 32 for r in refs), "repeated attempts can still be matched"


def test_a_refusal_row_cannot_be_changed_and_tampering_is_detected(world, monkeypatch):
    async def body(client):
        for path in ("analytics/overview", "audit/logs", "analytics/sales"):
            await client.get(f"{API}/{path}", headers=world.headers("amina"))
        async with database.tenant_session(world.t, database.AsyncSessionLocal) as db:
            for statement in ("UPDATE audit_logs SET status='SUCCESS'", "DELETE FROM audit_logs"):
                with pytest.raises(Exception, match="permission denied|append-only"):
                    async with db.begin_nested():
                        await db.execute(text(statement))
    run(monkeypatch, body)
    assert world.chain() == (3, True, None)
    with world.su.transaction():
        world.su.execute("SET LOCAL session_replication_role = replica")  # an attacker who owns the database
        world.su.execute("UPDATE audit_logs SET action='X' WHERE tenant_id=%s AND resource_id LIKE '%%logs'", (world.t,))
    assert world.chain()[1] is False


def test_refusals_from_many_users_at_once_keep_the_chain_whole(world, monkeypatch):
    async def body(client):
        calls = [client.get(f"{API}/analytics/{p}", headers=world.headers(u))
                 for u in ("amina", "bilal", "rep_casa", "rep_rabat", "stock", "client") for p in ("overview", "sales", "pipeline", "commerce")]
        assert {r.status_code for r in await asyncio.gather(*calls)} == {403}
    run(monkeypatch, body)
    assert len(world.refusals()) == 24 and world.chain() == (24, True, None)


def test_a_flood_is_capped_and_does_not_hide_another_probe(world, monkeypatch):
    async def body(client):
        h = world.headers("amina")
        for _ in range(60):
            assert (await client.get(f"{API}/analytics/overview", headers=h)).status_code == 403
        assert (await client.get(f"{API}/audit/logs", headers=h)).status_code == 403
    run(monkeypatch, body)
    rows = world.refusals()
    flooded = [r for r in rows if "overview" in r["route"]]
    assert len(flooded) == refusal_audit.MAX_PER_KEY + 1 and flooded[-1]["payload"]["throttled"] is True
    assert len(rows) == len(flooded) + 1 and "logs" in rows[-1]["route"]
    assert world.chain() == (len(rows), True, None)


def test_throttle_reports_what_it_left_out_and_stays_bounded(monkeypatch):
    t = refusal_audit.RefusalThrottle()
    who, what = ("t", "u"), ("GET", "/x", "R")
    seen = [t.admit(who, what, now=1.0) for _ in range(20)]
    assert seen[:5] == [{}] * 5 and seen[5] == {"throttled": True} and seen[6:] == [None] * 14
    assert t.admit(who, what, now=62.0) == {"left_out_before": 14}
    many = [t.admit(("t", "v"), ("GET", f"/{i}", "R"), now=1.0) for i in range(100)]
    assert sum(m is not None for m in many) == refusal_audit.MAX_PER_ACTOR + 1, "many routes hit the per-user limit"
    monkeypatch.setattr(refusal_audit, "MAX_TRACKED", 50)
    for i in range(500):
        t.admit(("t", f"u{i}"), what, now=1.0)
    assert len(t._windows) <= 50


def _count(outcome):
    return refusal_audit.AUTHZ_REFUSALS.labels(outcome)._value.get()


@pytest.mark.parametrize("failure", ["database error", "chain locked"])
def test_the_403_stands_when_the_audit_write_fails(world, monkeypatch, caplog, failure):
    monkeypatch.setattr(refusal_audit, "WRITE_TIMEOUT_S", 0.5)
    before = _count("failed")

    async def body(client):
        with world.su.transaction():
            if failure == "chain locked":
                world.su.execute("SELECT pg_advisory_xact_lock(hashtextextended('audit_chain:' || %s, 0))", (world.t,))
            else:
                async def broken(*_):
                    raise RuntimeError("insert failed for karim.tazi@example.ma")
                monkeypatch.setattr(refusal_audit, "_insert", broken)
            started = time.monotonic()
            r = await client.get(f"{API}/analytics/overview", headers=world.headers("amina"))
            assert r.status_code == 403 and time.monotonic() - started < 3
            assert r.json()["detail"]["error"] == "Access denied. Missing required permission: analytics:read"
        assert (await client.get(f"{API}/orders", headers=world.headers("amina"))).status_code == 200, "the pool must stay usable"
    run(monkeypatch, body)
    assert _count("failed") == before + 1 and world.refusals() == [] and world.chain()[1] is True
    assert "not written to audit_logs" in caplog.text and "karim.tazi" not in caplog.text


def test_a_403_without_a_known_caller_is_counted_but_not_filed_under_a_tenant(world, monkeypatch):
    before = _count("unattributed")

    async def body(client):
        r = await client.get(f"{API}/channels/webhooks/whatsapp/{world.t}?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=1")
        assert r.status_code == 403, r.text
    run(monkeypatch, body)
    assert _count("unattributed") == before + 1 and world.refusals() == []


def test_every_403_goes_through_the_audited_handler():
    from starlette.exceptions import HTTPException as StarletteHTTPException
    assert app.exception_handlers[StarletteHTTPException] is refusal_audit.refused_request_handler
    returned = [p.name for p in (ROOT / "src/backend").rglob("*.py") for line in p.read_text(encoding="utf-8").splitlines()
                if "Response(" in line and ("403" in line or "HTTP_403" in line)]
    assert not returned, f"raise HTTPException instead of returning a 403 response: {returned}"


def test_fresh_database_script_matches_migration_032():
    migration = (ROOT / "src/backend/migrations/032_order_and_site_scoping.sql").read_text(encoding="utf-8")
    assert migration[migration.index("BEGIN;"):].strip() in (ROOT / "infra/init-db.sql").read_text(encoding="utf-8")
