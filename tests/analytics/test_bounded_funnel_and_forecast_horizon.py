"""
Analytics follow-ups found during the Prompt 02/08 live UI verification:

1. `conversion_funnel.win_rate_pct` divided won orders by quotes issued (1 600 % observed). Every funnel
   rate is now a subset over the set it is drawn from (0-100 %), and an empty denominator is None.
2. `/analytics/forecast` started its horizon the day after the last day WITH sales, so the first points
   could be dated in the past. The horizon is now anchored to today: every point is strictly in the future.

SQLite unit tests plus one run on the real PostgreSQL dev database as `sales_app_user` with RLS.
"""
from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool, StaticPool

from src.backend.domains.analytics.forecasting import ForecastingEngine
from src.backend.domains.analytics.sales_analytics import SalesAnalyticsService
from src.backend.models.entities import Base, Lead, Quote, SalesOrder, generate_uuid

NOW = datetime.now(timezone.utc)


@pytest.fixture
def sqlite_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool,
                                 connect_args={"check_same_thread": False})

    async def _init():
        async with engine.begin() as c:
            await c.run_sync(Base.metadata.create_all)
    asyncio.run(_init())
    yield async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    asyncio.run(engine.dispose())


def _quote(t, status, n):
    return Quote(id=generate_uuid(), tenant_id=t, quote_number=f"Q-{n}", status=status, terms_hash="h" * 64,
                 valid_until=NOW + timedelta(days=30), currency="MAD")


def _order(t, n, quote_id=None, status="COMPLETED"):
    return SalesOrder(id=generate_uuid(), tenant_id=t, order_number=f"SO-{n}", status=status, quote_id=quote_id,
                      subtotal_cents=1000, discount_total_cents=0, tax_total_cents=0, grand_total_cents=1000,
                      terms_hash="h" * 64, currency="MAD", created_at=NOW)


def _bounded(funnel):
    rates = [funnel["win_rate_pct"], funnel["qualification_rate_pct"], funnel["overall_conversion_pct"]]
    rates += [s["step_conversion_pct"] for s in funnel["stages"]]
    return all(r is None or 0.0 <= r <= 100.0 for r in rates)


async def _seed_many_orders_few_quotes(session, t):
    """The shape that produced 1 600 %: 4 quotes (1 accepted, 1 rejected), 64 won orders of which one comes
    from the accepted quote (the schema allows one order per quote) and 63 from no quote, 6 leads (1 converted)."""
    for i, st in enumerate(["NEW", "CONTACTED", "QUALIFIED", "CONVERTED", "DISQUALIFIED", "NEW"]):
        session.add(Lead(id=generate_uuid(), tenant_id=t, first_name="L", last_name=str(i), status=st, created_at=NOW))
    qs = [_quote(t, s, i) for i, s in enumerate(["ACCEPTED", "REJECTED", "SENT", "DRAFT"])]
    session.add_all(qs)
    await session.flush()
    for i in range(64):
        session.add(_order(t, i, quote_id=qs[0].id if i == 0 else None))
    await session.commit()


@pytest.mark.asyncio
async def test_win_rate_is_bounded_when_orders_outnumber_quotes(sqlite_factory):
    t = f"t-fn-{uuid.uuid4().hex[:6]}"
    async with sqlite_factory() as s:
        await _seed_many_orders_few_quotes(s, t)
        f = await SalesAnalyticsService(s, t).get_conversion_funnel()
    assert f["won_orders"] == 64 and f["quotes_count"] == 4
    assert f["win_rate_pct"] == 50.0                     # 1 accepted / 2 decided (ACCEPTED + REJECTED)
    assert f["win_rate_basis"] == {"numerator": 1, "denominator": 2, "definition": f["win_rate_basis"]["definition"]}
    stages = {x["stage"]: x for x in f["stages"]}
    assert stages["Quotations Accepted"]["step_conversion_pct"] == 25.0   # 1 / 4 issued
    assert stages["Closed Won Orders"]["step_conversion_pct"] == 100.0    # the one accepted quote became orders
    assert stages["Closed Won Orders"]["from_accepted_quotes"] == 1
    assert stages["Quotations Issued"]["step_conversion_pct"] is None      # quotes are not a subset of leads
    assert f["overall_conversion_pct"] == round(1 / 6 * 100, 1)           # converted leads / leads
    assert _bounded(f)


@pytest.mark.asyncio
async def test_empty_denominators_are_undefined_not_zero(sqlite_factory):
    t = f"t-fn-{uuid.uuid4().hex[:6]}"
    async with sqlite_factory() as s:
        s.add(_order(t, 1))                                # an order with no lead and no quote
        await s.commit()
        f = await SalesAnalyticsService(s, t).get_conversion_funnel()
    assert f["win_rate_pct"] is None and f["qualification_rate_pct"] is None and f["overall_conversion_pct"] is None
    assert {x["stage"]: x["step_conversion_pct"] for x in f["stages"]}["Closed Won Orders"] is None
    assert len(f["stages"]) == 5 and _bounded(f)


@pytest.mark.asyncio
async def test_open_quotes_do_not_dilute_the_win_rate(sqlite_factory):
    t = f"t-fn-{uuid.uuid4().hex[:6]}"
    async with sqlite_factory() as s:
        s.add_all([_quote(t, "ACCEPTED", 1), _quote(t, "EXPIRED", 2), _quote(t, "SENT", 3), _quote(t, "PENDING_APPROVAL", 4)])
        await s.commit()
        f = await SalesAnalyticsService(s, t).get_conversion_funnel()
    assert f["win_rate_pct"] == 50.0 and f["decided_quotes"] == 2


# ------------------------------------------------------------------------------------------------- forecast
def _history(end: date, days: int):
    return [{"date": str(end - timedelta(days=days - 1 - i)),
             "gross_revenue_cents": 100000 + 1500 * i + (7000 if i % 7 == 0 else 0) - (3000 if i % 3 == 0 else 0)}
            for i in range(days)]


def test_stale_last_sale_date_emits_only_future_points():
    today = date(2026, 12, 17)
    hist = _history(end=today - timedelta(days=12), days=30)            # last sale 12 days ago
    old = ForecastingEngine.generate_advisory_revenue_forecast(hist, periods_ahead=14)
    assert sum(1 for p in old["forecast_points"] if date.fromisoformat(p["date"]) <= today) == 12  # the defect

    res = ForecastingEngine.generate_advisory_revenue_forecast(hist, periods_ahead=14, as_of=today)
    dates = [date.fromisoformat(p["date"]) for p in res["forecast_points"]]
    assert len(dates) == 14 and min(dates) == today + timedelta(days=1) and max(dates) == today + timedelta(days=14)
    assert [p["horizon_day"] for p in res["forecast_points"]] == list(range(13, 27))   # true distance from the data
    a = res["forecast_anchor"]
    assert a["as_of"] == str(today) and a["days_between_last_observation_and_as_of"] == 12
    assert a["horizon_start"] == str(today + timedelta(days=1))
    # the band keeps widening with the real horizon, it does not restart at tomorrow
    first = res["forecast_points"][0]
    assert first["upper_bound_cents"] - first["lower_bound_cents"] > \
        old["forecast_points"][0]["upper_bound_cents"] - old["forecast_points"][0]["lower_bound_cents"]


def test_without_as_of_the_previous_contract_is_kept():
    hist = _history(end=date(2026, 1, 31), days=30)
    res = ForecastingEngine.generate_advisory_revenue_forecast(hist, periods_ahead=7)
    assert res["forecast_points"][0]["date"] == "2026-02-01" and len(res["forecast_points"]) == 7
    assert res["sample_size_days"] == 30


def _call_endpoint(rows, periods_ahead=14):
    from src.backend.api import analytics as api

    class FakeService:
        def __init__(self, *_a, **_k):
            pass

        async def get_revenue_timeseries(self, days, currency):
            return rows

    orig = api.SalesAnalyticsService
    api.SalesAnalyticsService = FakeService
    try:
        return asyncio.run(api.get_advisory_forecast(periods_ahead=periods_ahead, currency="MAD",
                                                     ctx=SimpleNamespace(tenant_id="t"), db=None))
    finally:
        api.SalesAnalyticsService = orig


def test_endpoint_zero_fills_the_window_and_anchors_to_today():
    today = datetime.now(timezone.utc).date()
    sparse = [{"date": str(today - timedelta(days=d)), "gross_revenue_cents": 50000 + 100 * d} for d in range(2, 50, 3)]
    res = _call_endpoint(sparse)
    assert res["status"] == "OK"
    assert res["observation_window_days"] == 60 and res["sample_size_days"] == len(sparse)
    assert res["observation_window"]["end"] == str(today - timedelta(days=1))        # last complete day
    dates = [date.fromisoformat(p["date"]) for p in res["forecast_points"]]
    assert len(dates) == 14 and all(d > today for d in dates) and min(dates) == today + timedelta(days=1)


def test_endpoint_reports_insufficient_history_instead_of_extrapolating():
    today = datetime.now(timezone.utc).date()
    res = _call_endpoint([{"date": str(today - timedelta(days=40)), "gross_revenue_cents": 90000}] * 1)
    assert res["status"] == "INSUFFICIENT_HISTORY" and res["forecast_points"] == []
    assert res["sample_size_days"] == 1 and res["minimum_days_with_sales"] == 7
    assert _call_endpoint([])["status"] == "INSUFFICIENT_HISTORY"


# ------------------------------------------------------------------------- real PostgreSQL (RLS, app role)
try:
    import psycopg
    from tests.pg_target import PG_TARGET
    ADMIN = f"postgresql://postgres:postgres_dev_password_change_in_prod@{PG_TARGET}"
    APP_ASYNC = f"postgresql+psycopg://sales_app_user:sales_app_dev_password@{PG_TARGET}"

    def _pg() -> bool:
        try:
            with psycopg.connect(ADMIN, connect_timeout=3):
                return True
        except Exception:
            return False
except ImportError:  # pragma: no cover
    def _pg() -> bool:
        return False


@pytest.mark.skipif(not _pg(), reason="dev PostgreSQL not reachable")
def test_bounded_funnel_on_real_postgres_under_rls():
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    from sqlalchemy import text
    t, other = f"t-pgfn-{uuid.uuid4().hex[:8]}", f"t-pgfn-{uuid.uuid4().hex[:8]}"
    with psycopg.connect(ADMIN, autocommit=True) as c:
        for x in (t, other):
            c.execute("INSERT INTO tenants (id, name, slug, is_active, created_at, updated_at) VALUES (%s,%s,%s,true,now(),now())",
                      (x, "Funnel test", x))

    async def run():
        engine = create_async_engine(APP_ASYNC, poolclass=NullPool)
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        try:
            for x in (t, other):
                async with maker() as s:
                    await s.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": x})
                    await _seed_many_orders_few_quotes(s, x)
            async with maker() as s:
                await s.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": t})
                return await SalesAnalyticsService(s, t).get_conversion_funnel()
        finally:
            await engine.dispose()
    try:
        f = asyncio.run(run())
        assert f["won_orders"] == 64 and f["total_leads"] == 6       # the other tenant's 64 orders are invisible
        assert f["win_rate_pct"] == 50.0 and _bounded(f)
        assert {x["stage"]: x for x in f["stages"]}["Closed Won Orders"]["from_accepted_quotes"] == 1
    finally:
        with psycopg.connect(ADMIN, autocommit=True) as c:
            for x in (t, other):
                c.execute("DELETE FROM tenants WHERE id = %s", (x,))
            left = c.execute("SELECT (SELECT count(*) FROM sales_orders WHERE tenant_id = ANY(%s)) + "
                             "(SELECT count(*) FROM quotes WHERE tenant_id = ANY(%s)) + "
                             "(SELECT count(*) FROM leads WHERE tenant_id = ANY(%s))", ([t, other],) * 3).fetchone()[0]
        assert left == 0
