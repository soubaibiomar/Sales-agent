"""
Revenue figures against the real order lifecycle.

Orders are created, paid, cancelled and refunded through OrderService and PaymentService, never by
writing a status by hand (except the legacy statuses, which no service can produce). Until 2026-12-24
analytics counted only statuses the state machine never produces, so paid orders showed 0 MAD.

Every scenario runs on SQLite and on PostgreSQL. On PostgreSQL the figures are read as the
least-privileged application role under FORCE ROW LEVEL SECURITY (target: tests/pg_target.py).
"""
import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import psycopg
import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from src.backend.api.analytics import get_advisory_forecast
from src.backend.core.database import tenant_session
from src.backend.domains.analytics.aggregation_worker import AnalyticsAggregationWorker
from src.backend.domains.analytics.commerce_analytics import CommerceAnalyticsService
from src.backend.domains.analytics.sales_analytics import SalesAnalyticsService
from src.backend.domains.inventory.service import InventoryService
from src.backend.domains.orders import statuses
from src.backend.domains.orders.service import VALID_ORDER_TRANSITIONS, OrderService
from src.backend.domains.payments.service import PaymentService
from src.backend.ml.extraction import account_history, daily_revenue
from src.backend.models.entities import Account, AnalyticsDailySales, Base, PaymentIntent, SalesOrder, Tenant, User
from src.backend.sales_intel.sales_analytics import forecast_inputs
from src.backend.voice.manager_copilot import ManagerVoiceCopilot
from tests.pg_target import PG_TARGET

ADMIN = f"postgres:postgres_dev_password_change_in_prod@{PG_TARGET}"
APP = f"sales_app_user:sales_app_dev_password@{PG_TARGET}"


class Shop:
    """One tenant with a sales representative, a refund approver, a customer account and stock."""

    def __init__(self, factory):
        self.factory = factory
        run = uuid.uuid4().hex[:8]
        self.tenant, self.rep, self.approver, self.account = (f"{p}_{run}" for p in ("t_rev", "u_rep", "u_mgr", "acc"))

    def session(self):
        return tenant_session(self.tenant, self.factory)

    async def open(self, admin_factory):
        async with admin_factory() as s:
            s.add(Tenant(id=self.tenant, name=self.tenant, slug=self.tenant))
            await s.flush()
            for user in (self.rep, self.approver):
                s.add(User(id=user, tenant_id=self.tenant, email=f"{user}@selia.test", hashed_password="x", full_name=user))
            s.add(Account(id=self.account, tenant_id=self.tenant, name="Client"))
            await s.commit()
        async with self.session() as s:
            stock = InventoryService(s)
            warehouse = await stock.create_warehouse(self.tenant, "WH1", "Depot")
            await stock.get_or_create_inventory_item(self.tenant, warehouse.id, "SKU-1", initial_on_hand=1000)

    async def order(self, cents, currency="MAD") -> str:
        async with self.session() as s:
            order = await OrderService(s).create_order(
                self.tenant, self.account, None, currency,
                [{"sku": "SKU-1", "name": "Item", "quantity": 1, "unit_price_cents": cents, "tax_rate_percent": 0.0}],
                user_id=self.rep)
            assert (order.status, order.grand_total_cents) == ("PENDING_PAYMENT", cents)
            return order.id

    async def paid(self, cents, currency="MAD") -> str:
        order_id = await self.order(cents, currency)
        async with self.session() as s:
            payments = PaymentService(s)
            intent = await payments.create_payment_intent(self.tenant, order_id)
            await payments.confirm_payment_intent(self.tenant, intent.id)
        assert await self.status(order_id) == "PAID"
        return order_id

    async def move(self, order_id, *path):
        for new_status in path:
            async with self.session() as s:
                orders = OrderService(s)
                version = (await orders.get_order_by_id(self.tenant, order_id)).version
                if new_status == "CANCELLED":
                    await orders.cancel_order(self.tenant, order_id, version, "test", self.approver)
                else:
                    await orders.transition_order_status(self.tenant, order_id, new_status, version)

    async def refund(self, order_id, cents, approve=True):
        async with self.session() as s:
            payments = PaymentService(s)
            refund = await payments.create_refund_request(self.tenant, order_id, cents, "test", self.rep)
            # The real provider path links the captured payment itself; the simulator path does not, and
            # PostgreSQL then refuses the refund's ledger row (foreign key to payment_intents).
            refund.payment_intent_id = (await s.execute(select(PaymentIntent.id).where(
                PaymentIntent.tenant_id == self.tenant, PaymentIntent.order_id == order_id))).scalar_one()
            if approve:
                await payments.approve_and_process_refund(self.tenant, refund.id, self.approver, step_up_mfa_verified=True)

    async def status(self, order_id):
        async with self.session() as s:
            return (await OrderService(s).get_order_by_id(self.tenant, order_id)).status

    async def backdate(self, order_id, days):
        async with self.session() as s:
            await s.execute(update(SalesOrder).where(SalesOrder.id == order_id).values(
                created_at=datetime.now(timezone.utc) - timedelta(days=days)))

    async def figures(self, currency="MAD"):
        """Every revenue reader at once."""
        async with self.session() as s:
            sales = SalesAnalyticsService(s, self.tenant)
            spoken = await ManagerVoiceCopilot(s, self.tenant, self.approver).process_manager_command(
                "Donne-moi le chiffre d'affaires")
            return SimpleNamespace(
                overview=await sales.get_executive_overview(currency),
                series=await sales.get_revenue_timeseries(30, currency),
                reps=await sales.get_sales_rep_performance(currency),
                funnel=await sales.get_conversion_funnel(),
                ml_daily=await daily_revenue(s, self.tenant, currency),
                ml_orders=(await account_history(s, self.tenant))["orders"].get(self.account, []),
                forecast=await forecast_inputs(s, self.tenant),
                spoken=spoken["insight_text"],
            )


def _check(f, *, orders, gross, net):
    """The same paid orders and the same money, whoever is asking (MAD figures)."""
    o = f.overview
    assert (o["confirmed_orders_count"], o["gross_revenue_cents"], o["net_revenue_cents"]) == (orders, gross, net)
    assert o["net_revenue_cents"] == o["gross_revenue_cents"] - o["refund_total_cents"]
    assert [sum(d[k] for d in f.series) for k in ("orders_count", "gross_revenue_cents", "net_revenue_cents")] == [orders, gross, net]
    assert [sum(r[k] for r in f.reps) for k in ("orders_count", "revenue_cents", "net_revenue_cents")] == [orders, gross, net]
    assert sum(d["cents"] for d in f.ml_daily) == gross
    assert f.forecast["prev_month_revenue_mad"] == net / 100
    assert f"{orders} commandes payées" in f.spoken and f"{net / 100:,.2f} MAD" in f.spoken


def _on(backend, scenario):
    """Runs `scenario(shop_a, shop_b)` with two fresh tenants on one database."""
    async def body():
        if backend == "sqlite":
            engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool,
                                         connect_args={"check_same_thread": False})
            async with engine.begin() as c:
                await c.run_sync(Base.metadata.create_all)
            admin = engine
        else:
            engine = create_async_engine(f"postgresql+psycopg://{APP}")
            admin = create_async_engine(f"postgresql+psycopg://{ADMIN}")
        factory, admin_factory = (async_sessionmaker(e, class_=AsyncSession, expire_on_commit=False) for e in (engine, admin))
        shops = [Shop(factory), Shop(factory)]
        try:
            for shop in shops:
                await shop.open(admin_factory)
            await scenario(*shops)
        finally:
            if backend == "postgres":
                async with admin_factory() as s:
                    await s.execute(delete(Tenant).where(Tenant.id.in_([x.tenant for x in shops])))
                    await s.commit()
            await engine.dispose()
            await admin.dispose()
    # psycopg async refuses the Windows proactor loop
    asyncio.run(body(), loop_factory=asyncio.SelectorEventLoop)


@pytest.fixture(params=["sqlite", "postgres"])
def on_db(request):
    if request.param == "postgres":
        try:
            psycopg.connect(f"postgresql://{APP}", connect_timeout=3).close()
        except psycopg.OperationalError:
            pytest.skip(f"PostgreSQL at {PG_TARGET} not reachable")
    return lambda scenario: _on(request.param, scenario)


def test_every_state_of_the_order_state_machine_is_classified():
    """A state added to the machine must be declared a sale or not, or analytics would ignore it again."""
    paid, not_won = set(statuses.PAID_ORDER_STATUSES), set(statuses.NOT_WON_ORDER_STATUSES)
    assert paid | not_won == set(VALID_ORDER_TRANSITIONS)
    assert not paid & not_won
    assert not set(statuses.LEGACY_WON_ORDER_STATUSES) & set(VALID_ORDER_TRANSITIONS)


def test_paid_order_counts_and_unpaid_or_cancelled_does_not(on_db):
    async def scenario(shop, _other):
        _check(await shop.figures(), orders=0, gross=0, net=0)
        await shop.order(50_000)                                       # never paid
        await shop.move(await shop.order(70_000), "CANCELLED")         # cancelled before payment
        _check(await shop.figures(), orders=0, gross=0, net=0)

        await shop.paid(100_000)
        f = await shop.figures()
        _check(f, orders=1, gross=100_000, net=100_000)
        assert f.funnel["won_orders"] == 1 and len(f.ml_orders) == 1
        assert [r["rep_id"] for r in f.reps] == [shop.rep]

        await shop.move(await shop.paid(30_000), "PROCESSING", "CANCELLED")   # cancelled after payment
        _check(await shop.figures(), orders=1, gross=100_000, net=100_000)
    on_db(scenario)


def test_every_paid_state_stays_counted_through_fulfilment(on_db):
    async def scenario(shop, _other):
        await shop.move(await shop.paid(1_000), "PROCESSING")
        await shop.move(await shop.paid(2_000), "PARTIALLY_FULFILLED")
        await shop.move(await shop.paid(4_000), "PROCESSING", "FULFILLED")
        await shop.paid(8_000)
        f = await shop.figures()
        _check(f, orders=4, gross=15_000, net=15_000)
        assert f.funnel["won_orders"] == 4
        async with shop.session() as s:
            assert (await CommerceAnalyticsService(s, shop.tenant).get_rma_and_support_metrics())["completed_orders_count"] == 1
    on_db(scenario)


def test_each_refund_counts_once(on_db):
    async def scenario(shop, _other):
        await shop.paid(100_000)

        partial = await shop.paid(50_000)
        await shop.refund(partial, 20_000, approve=False)              # requested only: the money has not moved
        _check(await shop.figures(), orders=2, gross=150_000, net=150_000)
        await shop.refund(partial, 5_000)
        await shop.refund(partial, 10_000)                             # two refunds must not repeat the order
        _check(await shop.figures(), orders=2, gross=150_000, net=135_000)

        full = await shop.paid(40_000)
        await shop.refund(full, 40_000)
        assert await shop.status(full) == "REFUNDED"
        f = await shop.figures()
        _check(f, orders=2, gross=150_000, net=135_000)                # not also subtracted from the other orders
        assert (f.overview["refund_total_cents"], f.overview["fully_refunded_cents"]) == (15_000, 40_000)

        in_two = await shop.paid(60_000)
        await shop.refund(in_two, 25_000)
        _check(await shop.figures(), orders=3, gross=210_000, net=170_000)
        await shop.refund(in_two, 35_000)                              # the second half makes it a full refund
        _check(await shop.figures(), orders=2, gross=150_000, net=135_000)

        cancelled = await shop.paid(30_000)
        await shop.move(cancelled, "PROCESSING", "CANCELLED")
        await shop.refund(cancelled, 12_000)                           # refund on an order that is not counted
        f = await shop.figures()
        _check(f, orders=2, gross=150_000, net=135_000)
        # the cash ledger keeps every movement
        assert f.overview["collected_revenue_cents"] == 280_000
        assert f.overview["collected_net_revenue_cents"] == 280_000 - 15_000 - 40_000 - 60_000 - 12_000
    on_db(scenario)


def test_read_model_agrees_and_never_hides_live_orders(on_db):
    async def scenario(shop, _other):
        today = datetime.now(timezone.utc).date()
        old = await shop.paid(70_000)
        await shop.backdate(old, 10)
        order = await shop.paid(20_000)
        async with shop.session() as s:                                # what the old definition stored: 0 MAD
            s.add(AnalyticsDailySales(tenant_id=shop.tenant, date=today, currency="MAD", order_count=1))
        _check(await shop.figures(), orders=2, gross=90_000, net=90_000)

        await shop.refund(order, 5_000)
        await shop.paid(9_900, currency="EUR")
        async with shop.session() as s:
            row = await AnalyticsAggregationWorker(s, shop.tenant).aggregate_daily_sales_for_date(today)
            assert (row.order_count, row.paid_order_count, row.refund_count) == (1, 1, 1)
            assert (row.total_revenue_cents, row.refund_total_cents, row.net_revenue_cents) == (20_000, 5_000, 15_000)
            assert len((await s.execute(select(AnalyticsDailySales))).scalars().all()) == 1
        f = await shop.figures()
        _check(f, orders=2, gross=90_000, net=85_000)
        assert [(date.fromisoformat(d["date"]), d["net_revenue_cents"]) for d in f.series] == [
            (today - timedelta(days=10), 70_000), (today, 15_000)]
        eur = (await shop.figures("EUR")).overview
        assert (eur["confirmed_orders_count"], eur["net_revenue_cents"]) == (1, 9_900)
    on_db(scenario)


def test_legacy_statuses_stay_counted(on_db):
    async def scenario(shop, _other):
        for status in statuses.LEGACY_WON_ORDER_STATUSES:
            order_id = await shop.order(1_000)
            async with shop.session() as s:
                await s.execute(update(SalesOrder).where(SalesOrder.id == order_id).values(status=status))
        _check(await shop.figures(), orders=4, gross=4_000, net=4_000)
    on_db(scenario)


def test_tenants_never_see_each_others_revenue(on_db):
    async def scenario(shop, other):
        order = await shop.paid(100_000)
        await shop.refund(order, 10_000)
        _check(await other.figures(), orders=0, gross=0, net=0)
        await other.paid(3_000)
        _check(await other.figures(), orders=1, gross=3_000, net=3_000)
        f = await shop.figures()
        _check(f, orders=1, gross=100_000, net=90_000)
        assert [r["rep_id"] for r in f.reps] == [shop.rep]
    on_db(scenario)


def test_forecast_endpoint_is_fed_by_paid_orders(on_db):
    async def scenario(shop, other):
        for days in range(1, 9):
            await shop.backdate(await shop.paid(10_000 + 1_000 * days), days)
            await shop.backdate(await shop.order(999_999), days)       # unpaid: must not feed the forecast

        async def forecast(s):
            return await get_advisory_forecast(periods_ahead=5, currency="MAD", ctx=SimpleNamespace(tenant_id=s.tenant), db=db)
        async with shop.session() as db:
            res = await forecast(shop)
        assert (res["status"], res["sample_size_days"], len(res["forecast_points"])) == ("OK", 8, 5)
        assert max(p["predicted_revenue_cents"] for p in res["forecast_points"]) < 999_999
        async with other.session() as db:
            res = await forecast(other)
        assert (res["status"], res["sample_size_days"]) == ("INSUFFICIENT_HISTORY", 0)
    on_db(scenario)
