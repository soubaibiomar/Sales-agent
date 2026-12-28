"""
Order status history, read from the append-only, hash-chained audit trail (migration 014).

Every service that moves an order already writes an audit event in the same transaction, so there is no
second history table to keep in step (and no migration): this module only reads and interprets those events.
Raw audit payloads never leave the server; only the typed fields below do.
(Controls 33, 34, 42)
"""
import json
import re
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.core.access_scope import AccessScope, TENANT_WIDE
from src.backend.models.entities import AuditEvent, RefundRequest, SalesOrder, User

ORDER_EVENTS = ("ORDER_CREATED", "ORDER_CREATED_FROM_QUOTE", "ORDER_STATUS_CHANGED", "ORDER_PAID")
INITIAL_STATUS = "PENDING_PAYMENT"  # the only status OrderService creates an order with
_OLD_FORMAT = re.compile(r'^\{"old_status": "([A-Z_]+)", "new_status": "([A-Z_]+)", "reason": "(.*)"\}$', re.S)


def _first_wins(pairs) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, value in pairs:
        out.setdefault(key, value)
    return out


def read_payload(raw: Any) -> Dict[str, Any]:
    """
    Audit payloads are JSON text or objects. Status changes used to be written by string formatting around a
    free-text reason, so a quote in the reason could break the JSON or repeat a key. The statuses were always
    written first: the first occurrence of a key wins, and a broken record is read by its fixed prefix.
    """
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return {}
    legacy = _OLD_FORMAT.match(raw)
    try:
        value = json.loads(raw, object_pairs_hook=_first_wins)
    except ValueError:
        return {"old_status": legacy[1], "new_status": legacy[2], "reason": legacy[3]} if legacy else {}
    return value if isinstance(value, dict) else {}


async def get_order_status_history(
    db: AsyncSession, tenant_id: str, order_id: str, scope: AccessScope = TENANT_WIDE
) -> Optional[Tuple[SalesOrder, List[Dict[str, Any]], bool]]:
    """Returns (order, events oldest first, complete), or None when no such order exists within `scope`."""
    order = (await db.execute(select(SalesOrder).where(and_(
        SalesOrder.id == order_id, SalesOrder.tenant_id == tenant_id, *scope.orders())))).scalar_one_or_none()
    if order is None:
        return None

    refund_ids = select(RefundRequest.id).where(and_(
        RefundRequest.tenant_id == tenant_id, RefundRequest.order_id == order_id))
    rows = (await db.execute(
        select(AuditEvent, User.full_name)
        .outerjoin(User, and_(User.id == AuditEvent.actor_id, User.tenant_id == tenant_id))
        .where(AuditEvent.tenant_id == tenant_id, or_(
            and_(AuditEvent.resource_type == "SALES_ORDER", AuditEvent.resource_id == order_id,
                 AuditEvent.event_type.in_(ORDER_EVENTS)),
            and_(AuditEvent.resource_type == "REFUND_REQUEST", AuditEvent.event_type == "REFUND_PROCESSED",
                 AuditEvent.resource_id.in_(refund_ids))))
        .order_by(AuditEvent.timestamp, AuditEvent.chain_seq)
    )).all()

    events: List[Dict[str, Any]] = []
    status: Optional[str] = None
    refunded = 0
    for event, actor_name in rows:
        payload = read_payload(event.payload)
        before, after, reason, amount = status, status, None, None
        if event.event_type in ("ORDER_CREATED", "ORDER_CREATED_FROM_QUOTE"):
            before, after = None, INITIAL_STATUS
        elif event.event_type == "ORDER_STATUS_CHANGED":
            before, after = payload.get("old_status") or status, payload.get("new_status")
            reason = payload.get("reason") if payload.get("reason") != "None" else None
        elif event.event_type == "ORDER_PAID":
            after = "PAID"
        else:  # REFUND_PROCESSED: only a full refund changes the order's status (PaymentService._finalize_refund)
            amount = int(payload.get("amount_cents") or 0)
            refunded += amount
            if refunded >= order.grand_total_cents:
                after = "REFUNDED"
        events.append({
            "id": event.id, "event_type": event.event_type, "from_status": before,
            "to_status": after if after != before else None, "reason": reason, "amount_cents": amount,
            "actor_name": actor_name, "occurred_at": event.timestamp})
        status = after
    started = bool(events) and events[0]["event_type"].startswith("ORDER_CREATED")
    return order, events, started and status == order.status
