"""
Analytics API Router.
Exposes endpoints for executive overviews, revenue timeseries, conversion funnels,
pipeline snapshots, commerce metrics, and advisory revenue forecasting.
(Controls 05-07, 28, 35, 42-43; Invariants 2, 3, 4)

Function-level authorization (control 05): company-wide figures need analytics:read, and
rebuilding the read models needs analytics:manage. A login alone is never enough.
"""
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.core.database import get_db_session
from src.backend.core.auth_middleware import SecurityContext, require_permission
from src.backend.domains.analytics.sales_analytics import SalesAnalyticsService
from src.backend.domains.analytics.commerce_analytics import CommerceAnalyticsService
from src.backend.domains.analytics.forecasting import ForecastingEngine
from src.backend.domains.analytics.aggregation_worker import AnalyticsAggregationWorker

router = APIRouter(prefix="/analytics", tags=["Analytics"])


@router.get("/overview")
async def get_executive_overview(
    currency: str = Query("MAD", description="ISO Currency code"),
    ctx: SecurityContext = Depends(require_permission("analytics:read")),
    db: AsyncSession = Depends(get_db_session)
):
    """Returns top-level executive revenue and pipeline KPIs."""
    service = SalesAnalyticsService(db, ctx.tenant_id)
    return await service.get_executive_overview(currency=currency)


@router.get("/sales")
async def get_sales_analytics(
    days: int = Query(30, ge=1, le=365),
    currency: str = Query("MAD"),
    ctx: SecurityContext = Depends(require_permission("analytics:read")),
    db: AsyncSession = Depends(get_db_session)
):
    """Returns revenue timeseries, conversion funnel, and sales representative leaderboard."""
    service = SalesAnalyticsService(db, ctx.tenant_id)
    timeseries = await service.get_revenue_timeseries(days=days, currency=currency)
    funnel = await service.get_conversion_funnel()
    reps = await service.get_sales_rep_performance(currency=currency)

    return {
        "tenant_id": ctx.tenant_id,
        "currency": currency,
        "days": days,
        "revenue_trend": timeseries,
        "conversion_funnel": funnel,
        "rep_leaderboard": reps
    }


@router.get("/pipeline")
async def get_pipeline_analytics(
    currency: str = Query("MAD"),
    ctx: SecurityContext = Depends(require_permission("analytics:read")),
    db: AsyncSession = Depends(get_db_session)
):
    """Returns opportunity pipeline valuation breakdown by stage."""
    service = SalesAnalyticsService(db, ctx.tenant_id)
    stages = await service.get_pipeline_by_stage(currency=currency)
    return {
        "tenant_id": ctx.tenant_id,
        "currency": currency,
        "stages": stages
    }


@router.get("/commerce")
async def get_commerce_analytics(
    ctx: SecurityContext = Depends(require_permission("analytics:read")),
    db: AsyncSession = Depends(get_db_session)
):
    """Returns commerce health, payment collections, stockout risks, fulfillment, and RMA rates."""
    service = CommerceAnalyticsService(db, ctx.tenant_id)
    orders = await service.get_order_status_distribution()
    payments = await service.get_payment_collection_metrics()
    stockouts = await service.get_stockout_risk_items(limit=10)
    logistics = await service.get_logistics_and_fulfillment_metrics()
    rma = await service.get_rma_and_support_metrics()

    return {
        "tenant_id": ctx.tenant_id,
        "orders_summary": orders,
        "payments_summary": payments,
        "stockout_risks": stockouts,
        "logistics_fulfillment": logistics,
        "rma_and_support": rma
    }


@router.get("/forecast")
async def get_advisory_forecast(
    periods_ahead: int = Query(14, ge=1, le=90),
    currency: str = Query("MAD"),
    ctx: SecurityContext = Depends(require_permission("analytics:read")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Returns statistically grounded advisory revenue forecasts with 80% CI and backtest metrics.
    Enforces Invariant: Forecasts are strictly advisory and non-authoritative.
    """
    service = SalesAnalyticsService(db, ctx.tenant_id)
    today = datetime.now(timezone.utc).date()
    rows = await service.get_revenue_timeseries(days=FORECAST_WINDOW_DAYS + 1, currency=currency)
    window = daily_observation_window(rows, end=today - timedelta(days=1), days=FORECAST_WINDOW_DAYS)
    days_with_sales = sum(1 for r in window if r["gross_revenue_cents"] > 0)
    if days_with_sales < FORECAST_MIN_DAYS_WITH_SALES:
        # Too little recent history to fit a trend: say so instead of extrapolating zeros or stale sales.
        return {
            "is_advisory": True, "status": "INSUFFICIENT_HISTORY", "currency": currency,
            "provenance": "deterministic", "model_backtest": await _latest_backtest(db, ctx.tenant_id),
            "model_name": "Holt-Linear-Trend-v1.0",
            "disclaimer": "Advisory forecast only. Not an authoritative commercial or inventory state.",
            "sample_size_days": days_with_sales, "observation_window_days": FORECAST_WINDOW_DAYS,
            "observation_window": {"start": window[0]["date"], "end": window[-1]["date"]},
            "minimum_days_with_sales": FORECAST_MIN_DAYS_WITH_SALES,
            "forecast_anchor": {"as_of": str(today), "horizon_start": None, "horizon_end": None},
            "forecast_points": [],
        }
    # The window ends yesterday (the last complete day); today is still open, so the first emitted
    # point is tomorrow and every returned point is strictly after `today`.
    forecast = ForecastingEngine.generate_advisory_revenue_forecast(
        window, periods_ahead=periods_ahead, currency=currency, as_of=today
    )
    forecast["status"] = "OK"
    # C12 additive fields: this endpoint is a deterministic Holt smoother (no trained model); the latest tenant
    # walk-forward backtest recorded by /mlops/commercial/train (forecast_backtest) is attached when one exists.
    forecast["provenance"] = "deterministic"
    forecast["model_backtest"] = await _latest_backtest(db, ctx.tenant_id)
    return forecast


async def _latest_backtest(db: AsyncSession, tenant_id: str):
    from src.backend.ml.service import latest_run
    try:
        async with db.begin_nested():
            run = await latest_run(db, tenant_id, "forecast_backtest")
    except Exception:  # noqa: BLE001 - run log absent (database without migration 027): report nothing, not an error
        return None
    if run is None:
        return None
    return {k: run[k] for k in ("run_id", "status", "gate_passed", "gate_reasons", "metrics", "baseline_metrics",
                                "dataset_sha256", "mlflow_run_id", "created_at")}


FORECAST_WINDOW_DAYS = 60
FORECAST_MIN_DAYS_WITH_SALES = 7


def daily_observation_window(rows, *, end, days: int):
    """Calendar-daily series of `days` complete days ending at `end`. Days without a paid order are zero
    revenue (the series is built from orders, so a missing day had no sale); nothing is interpolated."""
    by_day = {str(r["date"])[:10]: int(r.get("gross_revenue_cents") or 0) for r in rows}
    start = end - timedelta(days=days - 1)
    return [{"date": str(start + timedelta(days=i)), "gross_revenue_cents": by_day.get(str(start + timedelta(days=i)), 0)}
            for i in range(days)]


@router.post("/aggregate")
async def trigger_aggregation(
    lookback_days: int = Query(3, ge=1, le=30),
    currency: str = Query("MAD"),
    ctx: SecurityContext = Depends(require_permission("analytics:manage")),
    db: AsyncSession = Depends(get_db_session)
):
    """Triggers on-demand incremental aggregation and watermark reconciliation."""
    worker = AnalyticsAggregationWorker(db, ctx.tenant_id)
    count = await worker.reconcile_watermark(lookback_days=lookback_days, currency=currency)
    return {
        "status": "SUCCESS",
        "tenant_id": ctx.tenant_id,
        "days_reconciled": count
    }
