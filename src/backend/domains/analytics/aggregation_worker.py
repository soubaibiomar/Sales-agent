"""
Analytics Aggregation Worker.
Performs idempotent incremental aggregation into read-model tables:
`analytics_daily_sales` and `analytics_pipeline_snapshots`.
Implements 72-hour watermark lookback to capture late cancellations, payments, and refunds.
(Controls 05-07, 28, 42-43; Invariants 2, 3, 4)
"""
import logging
from datetime import datetime, date, timedelta, timezone
from typing import Dict, Any, List, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_

from src.backend.domains.analytics.revenue import paid_revenue
from src.backend.models.entities import (
    SalesOrder,
    Opportunity,
    AnalyticsDailySales,
    AnalyticsPipelineSnapshot,
    generate_uuid
)

logger = logging.getLogger("SalesAI.AnalyticsWorker")


class AnalyticsAggregationWorker:
    def __init__(self, session: AsyncSession, tenant_id: str):
        self.session = session
        self.tenant_id = tenant_id

    async def aggregate_daily_sales_for_date(self, target_date: date, currency: str = "MAD") -> AnalyticsDailySales:
        """
        Aggregates the orders placed on one calendar day (UTC), with the refunds made on those orders,
        into `analytics_daily_sales`. Same definition as the live figures (revenue.py).
        Idempotent: updates existing record or creates a new one.
        """
        start_dt = datetime.combine(target_date, datetime.min.time(), tzinfo=timezone.utc)
        end_dt = start_dt + timedelta(days=1)

        # 1. Every order placed that day, whatever its status
        total_orders = int((await self.session.execute(
            select(func.count(SalesOrder.id)).where(
                and_(
                    SalesOrder.tenant_id == self.tenant_id,
                    SalesOrder.currency == currency,
                    SalesOrder.created_at >= start_dt,
                    SalesOrder.created_at < end_dt
                )
            )
        )).scalar() or 0)

        # 2. Paid orders and their settled refunds
        revenue = await paid_revenue(self.session, self.tenant_id, currency, start=start_dt, end=end_dt)
        gross_rev = revenue.gross_cents
        confirmed_orders = revenue.orders_count
        refund_cents = revenue.refund_cents
        refund_count = revenue.refund_count
        net_rev = revenue.net_cents
        aov = (gross_rev // confirmed_orders) if confirmed_orders > 0 else 0

        # 3. Check for existing record
        exist_stmt = select(AnalyticsDailySales).where(
            and_(
                AnalyticsDailySales.tenant_id == self.tenant_id,
                AnalyticsDailySales.date == target_date,
                AnalyticsDailySales.currency == currency
            )
        )
        record = (await self.session.execute(exist_stmt)).scalar_one_or_none()

        if record:
            record.total_revenue_cents = gross_rev
            record.order_count = total_orders
            record.paid_order_count = confirmed_orders
            record.refund_count = refund_count
            record.refund_total_cents = refund_cents
            record.net_revenue_cents = net_rev
            record.average_order_value_cents = aov
            record.last_aggregated_at = datetime.now(timezone.utc)
        else:
            record = AnalyticsDailySales(
                id=generate_uuid(),
                tenant_id=self.tenant_id,
                date=target_date,
                total_revenue_cents=gross_rev,
                order_count=total_orders,
                paid_order_count=confirmed_orders,
                refund_count=refund_count,
                refund_total_cents=refund_cents,
                net_revenue_cents=net_rev,
                average_order_value_cents=aov,
                currency=currency,
                last_aggregated_at=datetime.now(timezone.utc)
            )
            self.session.add(record)

        await self.session.flush()
        return record

    async def snapshot_pipeline_stages(self, snapshot_date: date, currency: str = "MAD") -> List[AnalyticsPipelineSnapshot]:
        """
        Takes a snapshot of active opportunity pipeline stages for the tenant.
        """
        stmt = select(
            Opportunity.stage,
            func.count(Opportunity.id).label("count"),
            func.coalesce(func.sum(Opportunity.amount_cents), 0).label("total_cents"),
            func.coalesce(func.sum(Opportunity.amount_cents * Opportunity.probability_percent / 100.0), 0).label("weighted_cents")
        ).where(
            and_(
                Opportunity.tenant_id == self.tenant_id,
                Opportunity.currency == currency
            )
        ).group_by(Opportunity.stage)

        rows = (await self.session.execute(stmt)).all()
        snapshots = []

        for r in rows:
            exist_stmt = select(AnalyticsPipelineSnapshot).where(
                and_(
                    AnalyticsPipelineSnapshot.tenant_id == self.tenant_id,
                    AnalyticsPipelineSnapshot.snapshot_date == snapshot_date,
                    AnalyticsPipelineSnapshot.stage == r.stage,
                    AnalyticsPipelineSnapshot.currency == currency
                )
            )
            snap = (await self.session.execute(exist_stmt)).scalar_one_or_none()

            tot = int(r.total_cents)
            wt = int(r.weighted_cents)

            if snap:
                snap.deal_count = int(r.count)
                snap.total_value_cents = tot
                snap.weighted_value_cents = wt
            else:
                snap = AnalyticsPipelineSnapshot(
                    id=generate_uuid(),
                    tenant_id=self.tenant_id,
                    snapshot_date=snapshot_date,
                    stage=r.stage,
                    deal_count=int(r.count),
                    total_value_cents=tot,
                    weighted_value_cents=wt,
                    currency=currency
                )
                self.session.add(snap)
            snapshots.append(snap)

        await self.session.flush()
        return snapshots

    async def reconcile_watermark(self, lookback_days: int = 3, currency: str = "MAD") -> int:
        """
        Reconciles the past N days to guarantee that late cancellations, refunds, or delayed state transitions
        are accurately incorporated into the read models. Refunds belong to the day of their order, so a refund
        on an older order needs a lookback that reaches that day. The live figures never depend on this.
        """
        today = date.today()
        count = 0
        for i in range(lookback_days + 1):
            d = today - timedelta(days=i)
            await self.aggregate_daily_sales_for_date(d, currency=currency)
            count += 1
        await self.snapshot_pipeline_stages(today, currency=currency)
        await self.session.commit()
        logger.info(f"Watermark reconciliation complete for tenant {self.tenant_id}: {count} days reconciled.")
        return count
