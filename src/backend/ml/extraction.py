"""C12 tenant-isolated extraction of commercial history from PostgreSQL.

Every query runs on a session whose transaction is bound to the server-verified tenant (`app.current_tenant_id`,
FORCE RLS) AND filters on tenant_id explicitly (defence in depth). `verify_rls_context` refuses to extract when the
PostgreSQL GUC does not equal the authenticated tenant. Only the columns the feature builders need are read; no
names, e-mail addresses or phone numbers leave this module (presence flags only)."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List

from sqlalchemy import and_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.core.database import bind_tenant_context
from src.backend.domains.orders.statuses import WON_ORDER_STATUSES
from src.backend.models.entities import Account, Activity, Lead, Opportunity, SalesOrder, SupportTicket


class RlsContextError(RuntimeError):
    pass


async def verify_rls_context(db: AsyncSession, tenant_id: str) -> bool:
    """Binds the tenant to the current transaction and, on PostgreSQL, proves the GUC matches. Returns True when
    verified on PostgreSQL (False on SQLite, which has no RLS: unit tests only)."""
    await bind_tenant_context(db, tenant_id)
    bind = db.bind
    if getattr(bind.dialect, "name", "") != "postgresql":
        return False
    current = (await db.execute(text("SELECT current_setting('app.current_tenant_id', true)"))).scalar()
    if current != tenant_id:
        raise RlsContextError("PostgreSQL tenant context does not match the authenticated tenant; extraction refused")
    return True


def _row(obj, cols) -> Dict[str, Any]:
    return {c: getattr(obj, c) for c in cols}


async def lead_history(db: AsyncSession, tenant_id: str) -> Dict[str, Any]:
    leads = (await db.execute(select(Lead.id, Lead.status, Lead.source, Lead.email, Lead.phone, Lead.company_name,
                                     Lead.created_at, Lead.updated_at, Lead.converted_opportunity_id)
                              .where(Lead.tenant_id == tenant_id))).all()
    lead_rows = [{"id": r.id, "status": r.status, "source": r.source, "email": bool(r.email), "phone": bool(r.phone),
                  "company_name": bool(r.company_name), "created_at": r.created_at, "updated_at": r.updated_at,
                  "converted_opportunity_id": r.converted_opportunity_id} for r in leads]
    acts = (await db.execute(select(Activity.lead_id, Activity.activity_type, Activity.created_at)
                             .where(and_(Activity.tenant_id == tenant_id, Activity.lead_id.isnot(None))))).all()
    by_lead: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for a in acts:
        by_lead[a.lead_id].append({"activity_type": a.activity_type, "created_at": a.created_at})
    opp_ids = [r["converted_opportunity_id"] for r in lead_rows if r["converted_opportunity_id"]]
    converted_at: Dict[str, datetime] = {}
    if opp_ids:
        opps = dict((await db.execute(select(Opportunity.id, Opportunity.created_at)
                                      .where(and_(Opportunity.tenant_id == tenant_id, Opportunity.id.in_(opp_ids))))).all())
        for r in lead_rows:
            if r["converted_opportunity_id"] in opps:
                converted_at[r["id"]] = opps[r["converted_opportunity_id"]]
    return {"leads": lead_rows, "activities_by_lead": dict(by_lead), "converted_at": converted_at}


async def single_lead(db: AsyncSession, tenant_id: str, lead_id: str) -> Dict[str, Any] | None:
    r = (await db.execute(select(Lead.id, Lead.status, Lead.source, Lead.email, Lead.phone, Lead.company_name,
                                 Lead.created_at, Lead.updated_at)
                          .where(and_(Lead.tenant_id == tenant_id, Lead.id == lead_id)))).one_or_none()
    if r is None:
        return None
    acts = (await db.execute(select(Activity.activity_type, Activity.created_at)
                             .where(and_(Activity.tenant_id == tenant_id, Activity.lead_id == lead_id)))).all()
    return {"lead": {"id": r.id, "status": r.status, "source": r.source, "email": bool(r.email), "phone": bool(r.phone),
                     "company_name": bool(r.company_name), "created_at": r.created_at, "updated_at": r.updated_at},
            "activities": [{"activity_type": a.activity_type, "created_at": a.created_at} for a in acts]}


async def account_history(db: AsyncSession, tenant_id: str, account_id: str | None = None) -> Dict[str, Any]:
    acc_q = select(Account.id, Account.created_at).where(Account.tenant_id == tenant_id)
    if account_id:
        acc_q = acc_q.where(Account.id == account_id)
    accounts = [{"id": a.id, "created_at": a.created_at} for a in (await db.execute(acc_q)).all()]
    ids = [a["id"] for a in accounts]
    orders, tickets, acts = defaultdict(list), defaultdict(list), defaultdict(list)
    if ids:
        for o in (await db.execute(select(SalesOrder.account_id, SalesOrder.created_at, SalesOrder.grand_total_cents)
                                   .where(and_(SalesOrder.tenant_id == tenant_id, SalesOrder.account_id.in_(ids),
                                               SalesOrder.status.in_(WON_ORDER_STATUSES))))).all():
            orders[o.account_id].append({"created_at": o.created_at, "grand_total_cents": o.grand_total_cents})
        for t in (await db.execute(select(SupportTicket.account_id, SupportTicket.created_at)
                                   .where(and_(SupportTicket.tenant_id == tenant_id, SupportTicket.account_id.in_(ids))))).all():
            tickets[t.account_id].append({"created_at": t.created_at})
        for a in (await db.execute(select(Activity.account_id, Activity.created_at)
                                   .where(and_(Activity.tenant_id == tenant_id, Activity.account_id.in_(ids))))).all():
            acts[a.account_id].append({"created_at": a.created_at})
    return {"accounts": accounts, "orders": dict(orders), "tickets": dict(tickets), "activities": dict(acts)}


async def daily_revenue(db: AsyncSession, tenant_id: str, currency: str = "MAD") -> List[Dict[str, Any]]:
    """Daily gross revenue of won orders, oldest first (sparse; the service zero-fills)."""
    from sqlalchemy import func
    q = (select(func.date(SalesOrder.created_at).label("day"),
                func.coalesce(func.sum(SalesOrder.grand_total_cents), 0).label("cents"))
         .where(and_(SalesOrder.tenant_id == tenant_id, SalesOrder.status.in_(WON_ORDER_STATUSES),
                     SalesOrder.currency == currency))
         .group_by(func.date(SalesOrder.created_at)).order_by(func.date(SalesOrder.created_at)))
    return [{"date": str(r.day), "cents": int(r.cents)} for r in (await db.execute(q)).all()]
