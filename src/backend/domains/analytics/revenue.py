"""
The one revenue query behind every sales figure (overview, daily series, representatives, read model,
voice copilot, sales-intelligence forecast inputs).

How refunds count, each exactly once:
  * full refund: the order becomes REFUNDED and leaves gross revenue and the order count. Its refund
    is not subtracted as well.
  * partial refund: the order stays a sale at its full amount in gross revenue; the settled refund is
    subtracted in net revenue, on the day the order was placed.
  * a refund on an order that is not counted (cancelled, for example) subtracts nothing.
(Controls 05, 28, 42; Invariants 2, 3, 4)
"""
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from sqlalchemy import Select, and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.domains.orders.statuses import SETTLED_REFUND_STATUSES, WON_ORDER_STATUSES
from src.backend.models.entities import RefundRequest, SalesOrder


def paid_revenue_select(tenant_id: str, currency: str, *group_columns) -> Select:
    """Won orders of one tenant and currency as `orders_count`, `gross_cents`, `refund_cents` and
    `refund_count`, grouped by `group_columns` when given. Callers may add joins and filters."""
    # One row per order, so the join below can never repeat an order's amount.
    refunds = select(
        RefundRequest.order_id,
        func.sum(RefundRequest.amount_cents).label("amount_cents"),
        func.count(RefundRequest.id).label("refund_count")
    ).where(
        and_(
            RefundRequest.tenant_id == tenant_id,
            RefundRequest.currency == currency,  # F-31: never mix currencies
            RefundRequest.status.in_(SETTLED_REFUND_STATUSES)
        )
    ).group_by(RefundRequest.order_id).subquery("settled_refunds")

    stmt = select(
        *group_columns,
        func.count(SalesOrder.id).label("orders_count"),
        func.coalesce(func.sum(SalesOrder.grand_total_cents), 0).label("gross_cents"),
        func.coalesce(func.sum(refunds.c.amount_cents), 0).label("refund_cents"),
        func.coalesce(func.sum(refunds.c.refund_count), 0).label("refund_count")
    ).select_from(SalesOrder).outerjoin(
        refunds, refunds.c.order_id == SalesOrder.id
    ).where(
        and_(
            SalesOrder.tenant_id == tenant_id,
            SalesOrder.currency == currency,
            SalesOrder.status.in_(WON_ORDER_STATUSES)
        )
    )
    return stmt.group_by(*group_columns) if group_columns else stmt


def net_cents(gross_cents, refund_cents) -> int:
    return max(0, int(gross_cents) - int(refund_cents))


@dataclass(frozen=True)
class PaidRevenue:
    orders_count: int
    gross_cents: int
    refund_cents: int
    refund_count: int

    @property
    def net_cents(self) -> int:
        return net_cents(self.gross_cents, self.refund_cents)


async def paid_revenue(
    session: AsyncSession,
    tenant_id: str,
    currency: str = "MAD",
    start: Optional[datetime] = None,
    end: Optional[datetime] = None
) -> PaidRevenue:
    """Totals for won orders placed in [start, end); either bound may be left open."""
    stmt = paid_revenue_select(tenant_id, currency)
    if start is not None:
        stmt = stmt.where(SalesOrder.created_at >= start)
    if end is not None:
        stmt = stmt.where(SalesOrder.created_at < end)
    row = (await session.execute(stmt)).one()
    return PaidRevenue(int(row.orders_count), int(row.gross_cents), int(row.refund_cents), int(row.refund_count))
