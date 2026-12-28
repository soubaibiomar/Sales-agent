"""
Row scope of the authenticated user (control 05): which quotes and orders of its tenant it may see.

  * site: a user assigned to a site works only on the quotes and orders of that site. Rows without
    a site stay with tenant-wide users.
  * order owner: without `orders:read_all`, only the orders the user created or whose account is
    assigned to it.

These clauses belong in the SQL of a list, count or sum, never in a filter applied afterwards:
filtering loaded rows would still leak totals and page counts. On PostgreSQL the restrictive
policies of migration 032 apply the same limits to every statement of the request.
"""
from dataclasses import dataclass
from typing import List, Optional

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.core.database import access_limits_lifted
from src.backend.core.refusal_audit import AccessRefused
from src.backend.models.entities import Account, Quote, SalesOrder


@dataclass(frozen=True)
class AccessScope:
    site_id: Optional[str] = None         # None = every site
    order_owner_id: Optional[str] = None  # None = every representative's orders

    @property
    def limits_orders(self) -> bool:
        return bool(self.site_id or self.order_owner_id)

    def quotes(self) -> List:
        return [Quote.site_id == self.site_id] if self.site_id else []

    def orders(self) -> List:
        clauses = [SalesOrder.site_id == self.site_id] if self.site_id else []
        if self.order_owner_id:
            clauses.append(or_(
                SalesOrder.created_by_user_id == self.order_owner_id,
                SalesOrder.account_id.in_(select(Account.id).where(
                    Account.assigned_user_id == self.order_owner_id, Account.tenant_id == SalesOrder.tenant_id))))
        return clauses

    def of_order(self, order_id_column) -> List:
        """For records that hang off an order: invoices, payments, shipments, returns."""
        return [order_id_column.in_(select(SalesOrder.id).where(*self.orders()))] if self.limits_orders else []


TENANT_WIDE = AccessScope()


def hidden_or_missing(ctx, detail: str, limited: bool, reason: str = "NOT_IN_SCOPE") -> HTTPException:
    """404 for a tenant-wide caller. A limited caller gets the same 403 whether the row does not exist,
    belongs to someone else or to another site, so the answer never confirms that a row exists."""
    if not limited:
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)
    return AccessRefused(reason, correlation_id=ctx.correlation_id)


async def quote_in_scope(db: AsyncSession, ctx, quote_id: str) -> None:
    """Refuses a quote of another site. A tenant-wide caller is left to the endpoint's own lookup."""
    if not ctx.scope.quotes():
        return
    found = await db.execute(select(Quote.id).where(
        Quote.id == quote_id, Quote.tenant_id == ctx.tenant_id, *ctx.scope.quotes()))
    if found.first() is None:
        raise hidden_or_missing(ctx, "Quote not found", True, await _refusal_reason(db, ctx, Quote, quote_id))


async def _refusal_reason(db: AsyncSession, ctx, model, row_id: str) -> str:
    """Why a row is hidden. For the audit log only, the caller always gets the same answer."""
    async with access_limits_lifted(db):
        row = (await db.execute(select(model.site_id).where(model.id == row_id, model.tenant_id == ctx.tenant_id))).first()
    if row is None:
        return "NOT_IN_SCOPE"
    return "SITE_MISMATCH" if ctx.site_id and row[0] != ctx.site_id else "ORDER_NOT_ASSIGNED"


async def order_hidden_or_missing(db: AsyncSession, ctx, order_id: str) -> HTTPException:
    limited = ctx.scope.limits_orders
    reason = await _refusal_reason(db, ctx, SalesOrder, order_id) if limited else ""
    return hidden_or_missing(ctx, "Order not found", limited, reason)


async def require_order_access(db: AsyncSession, ctx, order_id: str, scope: Optional[AccessScope] = None) -> None:
    """Refuses an order outside `scope` (default: the caller's own). A caller without limits is left to the
    endpoint's own lookup."""
    scope = scope or ctx.scope
    if not scope.limits_orders:
        return
    found = await db.execute(select(SalesOrder.id).where(
        SalesOrder.id == order_id, SalesOrder.tenant_id == ctx.tenant_id, *scope.orders()))
    if found.first() is None:
        raise await order_hidden_or_missing(db, ctx, order_id)
