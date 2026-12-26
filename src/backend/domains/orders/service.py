"""
Sales Order Domain Service.
Handles Idempotent Quote Acceptance, Sales Order State Machine,
Optimistic Version Concurrency, Stock Reservation Orchestration, and Audit Logging.
Step 05: Sprint 3 - Transact
"""
import json
import uuid
import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from typing import List, Optional, Dict, Any

_quote_locks: Dict[str, asyncio.Lock] = {}

def get_quote_lock(key: str) -> asyncio.Lock:
    if key not in _quote_locks:
        _quote_locks[key] = asyncio.Lock()
    return _quote_locks[key]
from sqlalchemy import func, select, and_, or_
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.backend.core.access_scope import AccessScope, TENANT_WIDE
from src.backend.core.database import access_limits_lifted, current_access_limits_ctx
from src.backend.models.entities import (
    SalesOrder, OrderItem, Quote, QuoteItem, Shipment, ShipmentItem, StockReservation, AuditEvent
)
from src.backend.domains.pricing.money import Money, calculate_tax, calculate_discount
from src.backend.domains.pricing.service import PricingService
from src.backend.domains.inventory.service import InventoryService, InsufficientStockError


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class OrderError(Exception):
    pass


class OptimisticLockError(OrderError):
    pass


class InvalidOrderStateTransitionError(OrderError):
    pass


class QuoteNotAcceptableError(OrderError):
    pass


class OrderNotFoundError(OrderError):
    pass


class OrderOutOfScopeError(OrderError):
    """The order exists, but not within the caller's site or among its own orders."""


class IdempotencyConflictError(OrderError):
    """The idempotency key belongs to a different request. Says nothing about that other order."""
    def __init__(self):
        super().__init__("This idempotency key was already used for a different order request.")


def new_order_number() -> str:
    # 10 hex digits: with 6, a tenant with 5,000 orders in a month had a 53% chance of two equal numbers.
    return f"ORD-{datetime.now().strftime('%Y%m')}-{uuid.uuid4().hex[:10].upper()}"


ORDER_NUMBER_ATTEMPTS = 5


VALID_ORDER_TRANSITIONS: Dict[str, List[str]] = {
    "DRAFT": ["PENDING_PAYMENT", "CANCELLED"],
    "PENDING_PAYMENT": ["PAYMENT_AUTHORIZED", "PAID", "CANCELLED"],
    "PAYMENT_AUTHORIZED": ["PAID", "CANCELLED"],
    "PAID": ["PROCESSING", "PARTIALLY_FULFILLED", "FULFILLED", "REFUNDED"],
    "PROCESSING": ["PARTIALLY_FULFILLED", "FULFILLED", "CANCELLED"],
    "PARTIALLY_FULFILLED": ["FULFILLED", "REFUNDED"],
    "FULFILLED": ["REFUNDED"],
    "CANCELLED": [],
    "REFUNDED": []
}
PAYABLE_ORDER_STATUSES = tuple(s for s, following in VALID_ORDER_TRANSITIONS.items() if "PAID" in following)


class OrderService:
    def __init__(self, db: AsyncSession, inventory_service: Optional[InventoryService] = None):
        self.db = db
        self.inventory_service = inventory_service or InventoryService(db)

    async def _load_order(self, *conditions) -> Optional[SalesOrder]:
        return (await self.db.execute(
            select(SalesOrder).where(*conditions).options(selectinload(SalesOrder.items))
        )).scalar_one_or_none()

    async def _replay(self, request: Dict[str, Any]) -> Optional[SalesOrder]:
        """
        The order this idempotency key already created, or None. `request` holds the columns the request decides;
        if one differs, the key was used for something else (or by somebody else) and nothing is returned.
        """
        key = and_(SalesOrder.tenant_id == request["tenant_id"], SalesOrder.idempotency_key == request["idempotency_key"])
        names = list(request)
        # The key may belong to an order that the row limits hide from the caller: that is a conflict, not "no order".
        async with access_limits_lifted(self.db):
            stored = (await self.db.execute(select(*(getattr(SalesOrder, n) for n in names)).where(key))).one_or_none()
        if stored is None:
            return None
        order = await self._load_order(key) if tuple(stored) == tuple(request[n] for n in names) else None
        if order is None:
            raise IdempotencyConflictError()
        return order

    async def _insert_order(self, **columns) -> Optional[SalesOrder]:
        """
        Inserts the order under a new number. None when the database already has an order for this idempotency key
        or quote: the unique indexes decide, and a concurrent insert waits there until the first one commits.
        """
        insert = postgresql_insert if self.db.get_bind().dialect.name == "postgresql" else sqlite_insert
        taken = [getattr(SalesOrder, n) == columns[n] for n in ("idempotency_key", "quote_id") if columns.get(n)]
        for _ in range(ORDER_NUMBER_ATTEMPTS):
            order = (await self.db.execute(
                insert(SalesOrder).values(order_number=new_order_number(), **columns)
                .on_conflict_do_nothing().returning(SalesOrder)
            )).scalar_one_or_none()
            if order is not None:
                return order
            if taken:
                async with access_limits_lifted(self.db):
                    if (await self.db.execute(select(SalesOrder.id).where(
                            SalesOrder.tenant_id == columns["tenant_id"], or_(*taken)))).first():
                        return None
            # otherwise the number was taken: draw another one
        raise OrderError("No free order number could be found. Please retry.")

    async def create_order(
        self,
        tenant_id: str,
        account_id: Optional[str],
        contact_id: Optional[str],
        currency: str,
        items_data: List[Dict[str, Any]],
        shipping_address_json: str = "{}",
        billing_address_json: str = "{}",
        idempotency_key: Optional[str] = None,
        user_id: Optional[str] = None,
        site_id: Optional[str] = None
    ) -> SalesOrder:
        subtotal_cents = 0
        discount_total_cents = 0
        tax_total_cents = 0
        lines = []
        for it in items_data:
            qty = it["quantity"]
            unit_price = it["unit_price_cents"]
            disc_pct = Decimal(str(it.get("discount_percent", 0.0)))
            tax_pct = Decimal(str(it.get("tax_rate_percent", 20.0)))

            item_subtotal = unit_price * qty
            item_discount = calculate_discount(item_subtotal, disc_pct)
            net_item_subtotal = item_subtotal - item_discount
            item_tax = calculate_tax(net_item_subtotal, tax_pct)

            subtotal_cents += item_subtotal
            discount_total_cents += item_discount
            tax_total_cents += item_tax
            lines.append(dict(
                product_id=it.get("product_id"),
                variant_id=it.get("variant_id"),
                sku=it["sku"].upper(),
                name=it["name"],
                quantity=qty,
                uom=it.get("uom", "UNIT"),
                unit_price_cents=unit_price,
                unit_cost_cents=it.get("unit_cost_cents", 0),
                discount_percent=disc_pct,
                discount_cents=item_discount,
                tax_rate_percent=tax_pct,
                tax_cents=item_tax,
                subtotal_cents=net_item_subtotal,
                total_cents=net_item_subtotal + item_tax,
            ))

        grand_total_cents = subtotal_cents - discount_total_cents + tax_total_cents
        terms_hash = PricingService.compute_terms_hash(
            items=[{**line, "sku_snapshot": line["sku"]} for line in lines],
            subtotal_cents=subtotal_cents,
            discount_total_cents=discount_total_cents,
            tax_total_cents=tax_total_cents,
            grand_total_cents=grand_total_cents,
            currency=currency,
            payment_terms="IMMEDIATE"
        )
        request = dict(
            tenant_id=tenant_id,
            quote_id=None,
            account_id=account_id,
            contact_id=contact_id,
            currency=currency.upper(),
            terms_hash=terms_hash,
            shipping_address_json=shipping_address_json,
            billing_address_json=billing_address_json,
            idempotency_key=idempotency_key or None,
            created_by_user_id=user_id,
            site_id=site_id or current_access_limits_ctx.get()[0],
        )
        if idempotency_key and (existing := await self._replay(request)):
            return existing
        order = await self._insert_order(
            **request,
            status="PENDING_PAYMENT",
            version=1,
            payment_status="UNPAID",
            fulfillment_status="UNFULFILLED",
            subtotal_cents=subtotal_cents,
            discount_total_cents=discount_total_cents,
            tax_total_cents=tax_total_cents,
            grand_total_cents=grand_total_cents,
        )
        if order is None:  # the same request, sent twice at once: the other one was first
            return await self._replay(request)

        for line in lines:
            self.db.add(OrderItem(tenant_id=tenant_id, order_id=order.id, fulfillment_status="UNFULFILLED", **line))

            # Attempt atomic stock reservation
            await self.inventory_service.reserve_stock(
                tenant_id=tenant_id,
                sku=line["sku"],
                quantity=line["quantity"],
                order_id=order.id,
                duration_seconds=1800,
                idempotency_key=f"res_{order.id}_{line['sku']}"
            )

        audit = AuditEvent(
            id=str(uuid.uuid4()),
            tenant_id=tenant_id,
            actor_id=user_id,
            event_type="ORDER_CREATED",
            resource_type="SALES_ORDER",
            resource_id=order.id,
            action="CREATE",
            status="SUCCESS",
            payload_json=f'{{"order_number": "{order.order_number}", "grand_total_cents": {grand_total_cents}}}'
        )
        self.db.add(audit)
        await self.db.flush()
        return await self._load_order(SalesOrder.id == order.id)

    async def create_order_from_quote(
        self,
        tenant_id: str,
        quote_id: str,
        expected_quote_version: int,
        shipping_address_json: str = "{}",
        billing_address_json: str = "{}",
        idempotency_key: Optional[str] = None,
        user_id: Optional[str] = None,
        scope: AccessScope = TENANT_WIDE
    ) -> SalesOrder:
        async with get_quote_lock(f"{tenant_id}_{quote_id}"):
            # The quote may already have an order the caller cannot see. Without this check a replay would
            # hand back a colleague's order, or fail later on the one-order-per-quote index.
            if scope.limits_orders:
                same_request = [SalesOrder.quote_id == quote_id]
                if idempotency_key:
                    same_request.append(SalesOrder.idempotency_key == idempotency_key)
                wanted = select(SalesOrder.id).where(SalesOrder.tenant_id == tenant_id, or_(*same_request))
                async with access_limits_lifted(self.db):
                    existing_ids = set((await self.db.execute(wanted)).scalars())
                visible_ids = set((await self.db.execute(wanted.where(*scope.orders()))).scalars())
                if existing_ids - visible_ids:
                    raise OrderOutOfScopeError("Quote already converted outside the caller's scope")

            # Check idempotency first (Control 51, Control 58), then whether the quote already has an order
            request = dict(tenant_id=tenant_id, quote_id=quote_id, idempotency_key=idempotency_key or None,
                           shipping_address_json=shipping_address_json, billing_address_json=billing_address_json,
                           created_by_user_id=user_id)
            of_quote = and_(SalesOrder.tenant_id == tenant_id, SalesOrder.quote_id == quote_id)
            if idempotency_key and (existing := await self._replay(request)):
                return existing
            if existing := await self._load_order(of_quote):
                return existing

            # Lock and validate quote
            q_stmt = select(Quote).where(
                and_(Quote.id == quote_id, Quote.tenant_id == tenant_id, *scope.quotes())
            ).options(selectinload(Quote.items)).with_for_update()
            q_res = await self.db.execute(q_stmt)
            quote = q_res.scalar_one_or_none()
            if not quote:
                raise OrderError("Quote not found")
            # Another process may have converted the quote while this one waited for the lock.
            if existing := await self._load_order(of_quote):
                return existing

            if quote.version != expected_quote_version:
                raise OptimisticLockError(
                    f"Quote version conflict: current={quote.version}, expected={expected_quote_version}"
                )

            now = utc_now()
            quote_valid_until = quote.valid_until
            if quote_valid_until.tzinfo is None:
                quote_valid_until = quote_valid_until.replace(tzinfo=timezone.utc)
            if quote_valid_until < now:
                raise QuoteNotAcceptableError(f"Quote {quote.quote_number} has expired on {quote.valid_until}")

            if quote.status not in ("ISSUED", "SENT", "ACCEPTED"):
                raise QuoteNotAcceptableError(
                    f"Cannot create order from quote with status {quote.status}. Must be ISSUED, SENT, or ACCEPTED."
                )

            # Transition quote to ACCEPTED if not already
            if quote.status != "ACCEPTED":
                quote.status = "ACCEPTED"
                quote.accepted_at = now
                quote.version += 1

            order = await self._insert_order(
                **request,
                account_id=quote.account_id,
                contact_id=quote.contact_id,
                currency=quote.currency,
                status="PENDING_PAYMENT",
                version=1,
                subtotal_cents=quote.subtotal_cents,
                discount_total_cents=quote.discount_total_cents,
                tax_total_cents=quote.tax_total_cents,
                grand_total_cents=quote.grand_total_cents,
                terms_hash=quote.terms_hash,
                payment_status="UNPAID",
                fulfillment_status="UNFULFILLED",
                site_id=quote.site_id or scope.site_id
            )
            if order is None:  # the quote is locked, so only the key can be taken: by another request
                raise IdempotencyConflictError()

            # Copy line items and hold stock atomically
            for qi in quote.items:
                order_item = OrderItem(
                    tenant_id=tenant_id,
                    order_id=order.id,
                    product_id=qi.product_id,
                    variant_id=qi.variant_id,
                    sku=qi.sku_snapshot,
                    name=qi.name_snapshot,
                    quantity=qi.quantity,
                    uom=qi.uom_snapshot,
                    unit_price_cents=qi.unit_price_cents,
                    unit_cost_cents=qi.unit_cost_cents,
                    discount_percent=qi.discount_percent,
                    discount_cents=qi.discount_cents,
                    tax_rate_percent=qi.tax_rate_percent,
                    tax_cents=qi.tax_cents,
                    subtotal_cents=qi.subtotal_cents,
                    total_cents=qi.total_cents,
                    fulfillment_status="UNFULFILLED"
                )
                self.db.add(order_item)

                # Atomic stock hold per line item
                await self.inventory_service.reserve_stock(
                    tenant_id=tenant_id,
                    sku=qi.sku_snapshot,
                    quantity=qi.quantity,
                    order_id=order.id,
                    quote_id=quote.id,
                    duration_seconds=1800,
                    idempotency_key=f"res_{order.id}_{qi.sku_snapshot}"
                )

            audit = AuditEvent(
                id=str(uuid.uuid4()),
                tenant_id=tenant_id,
                actor_id=user_id,
                event_type="ORDER_CREATED_FROM_QUOTE",
                resource_type="SALES_ORDER",
                resource_id=order.id,
                action="CREATE",
                status="SUCCESS",
                payload_json=f'{{"quote_id": "{quote.id}", "order_number": "{order.order_number}"}}'
            )
            self.db.add(audit)
            await self.db.flush()

            stmt = select(SalesOrder).where(SalesOrder.id == order.id).options(selectinload(SalesOrder.items))
            res = await self.db.execute(stmt)
            return res.scalar_one()

    async def transition_order_status(
        self,
        tenant_id: str,
        order_id: str,
        new_status: str,
        expected_version: int,
        reason: Optional[str] = None,
        user_id: Optional[str] = None
    ) -> SalesOrder:
        new_status = new_status.upper()
        stmt = select(SalesOrder).where(
            and_(SalesOrder.id == order_id, SalesOrder.tenant_id == tenant_id)
        ).options(selectinload(SalesOrder.items)).with_for_update()
        res = await self.db.execute(stmt)
        order = res.scalar_one_or_none()
        if not order:
            raise OrderNotFoundError("Order not found")

        if order.version != expected_version:
            raise OptimisticLockError(
                f"Order version conflict: current={order.version}, expected={expected_version}"
            )

        allowed = VALID_ORDER_TRANSITIONS.get(order.status, [])
        if new_status not in allowed:
            raise InvalidOrderStateTransitionError(
                f"Cannot transition order from {order.status} to {new_status}. Allowed: {allowed}"
            )

        old_status = order.status
        order.status = new_status
        order.version += 1

        audit = AuditEvent(
            id=str(uuid.uuid4()),
            tenant_id=tenant_id,
            actor_id=user_id,
            event_type="ORDER_STATUS_CHANGED",
            resource_type="SALES_ORDER",
            resource_id=order.id,
            action="UPDATE",
            status="SUCCESS",
            # json.dumps, never string formatting: `reason` is free text, and the order history is read from here.
            payload_json=json.dumps({"old_status": old_status, "new_status": new_status, "reason": reason})
        )
        self.db.add(audit)
        await self.db.flush()
        return order

    async def cancel_order(
        self,
        tenant_id: str,
        order_id: str,
        expected_version: int,
        reason: str,
        user_id: Optional[str] = None
    ) -> SalesOrder:
        order = await self.transition_order_status(
            tenant_id=tenant_id,
            order_id=order_id,
            new_status="CANCELLED",
            expected_version=expected_version,
            reason=reason,
            user_id=user_id
        )

        # Release all active reservations for this order
        res_stmt = select(StockReservation).where(
            and_(
                StockReservation.order_id == order_id,
                StockReservation.tenant_id == tenant_id,
                StockReservation.status == "ACTIVE"
            )
        )
        res_out = await self.db.execute(res_stmt)
        for res in res_out.scalars().all():
            await self.inventory_service.release_reservation(
                tenant_id=tenant_id,
                reservation_id=res.id,
                reason="ORDER_CANCELLED"
            )

        return order

    async def mark_order_paid(
        self,
        tenant_id: str,
        order_id: str,
        expected_version: int,
        transaction_id: str,
        user_id: Optional[str] = None
    ) -> SalesOrder:
        """Only an order waiting for payment becomes PAID. An order that is already PAID is returned unchanged."""
        order = await self._lock_order(tenant_id, order_id)
        if not order:
            raise OrderNotFoundError("Order not found")

        if order.version != expected_version:
            raise OptimisticLockError(
                f"Order version conflict: current={order.version}, expected={expected_version}"
            )

        if order.status == "PAID":
            return order
        if order.status not in PAYABLE_ORDER_STATUSES:
            raise InvalidOrderStateTransitionError(f"Cannot mark order as paid from status {order.status}")

        order.status = "PAID"
        order.payment_status = "PAID"
        order.version += 1

        # Commit stock reservations
        res_stmt = select(StockReservation).where(
            and_(
                StockReservation.order_id == order_id,
                StockReservation.tenant_id == tenant_id,
                StockReservation.status == "ACTIVE"
            )
        )
        res_out = await self.db.execute(res_stmt)
        for reservation in res_out.scalars().all():
            await self.inventory_service.commit_reservation(
                tenant_id=tenant_id,
                reservation_id=reservation.id,
                reference_id=order.order_number,
                user_id=user_id
            )

        audit = AuditEvent(
            id=str(uuid.uuid4()),
            tenant_id=tenant_id,
            actor_id=user_id,
            event_type="ORDER_PAID",
            resource_type="SALES_ORDER",
            resource_id=order.id,
            action="UPDATE",
            status="SUCCESS",
            payload_json=f'{{"transaction_id": "{transaction_id}", "order_number": "{order.order_number}"}}'
        )
        self.db.add(audit)
        await self.db.flush()
        await self.fulfill_if_delivered(tenant_id, order_id, user_id)  # goods can arrive before the payment does
        return order

    async def fulfill_if_delivered(self, tenant_id: str, order_id: str, user_id: Optional[str] = None) -> bool:
        """
        Moves a paid order to FULFILLED once every ordered unit is in a DELIVERED shipment. An unpaid, cancelled
        or refunded order keeps its status: the delivery happened, but it does not settle the order.
        """
        # Lock before counting: of two last parcels delivered at once, the second must see the first.
        order = await self._lock_order(tenant_id, order_id)
        if order is None or "FULFILLED" not in VALID_ORDER_TRANSITIONS.get(order.status, []):
            return False
        delivered = dict((await self.db.execute(
            select(ShipmentItem.order_item_id, func.sum(ShipmentItem.quantity))
            .join(Shipment, Shipment.id == ShipmentItem.shipment_id)
            .where(Shipment.tenant_id == tenant_id, Shipment.order_id == order_id, Shipment.status == "DELIVERED")
            .group_by(ShipmentItem.order_item_id))).tuples().all())
        if not order.items or any(delivered.get(item.id, 0) < item.quantity for item in order.items):
            return False
        order.fulfillment_status = "FULFILLED"
        for item in order.items:
            item.fulfillment_status = "FULFILLED"
        await self.transition_order_status(tenant_id, order_id, "FULFILLED", order.version,
                                           reason="Livraison complète confirmée", user_id=user_id)
        return True

    async def _lock_order(self, tenant_id: str, order_id: str) -> Optional[SalesOrder]:
        """The committed row, locked: a copy already loaded in this session could hide a cancellation."""
        await self.db.flush()  # re-reading the row would drop changes this session has not written yet
        return (await self.db.execute(select(SalesOrder).where(
            and_(SalesOrder.id == order_id, SalesOrder.tenant_id == tenant_id)
        ).options(selectinload(SalesOrder.items)).with_for_update()
            .execution_options(populate_existing=True))).scalar_one_or_none()

    async def get_order_by_id(self, tenant_id: str, order_id: str,
                              scope: AccessScope = TENANT_WIDE) -> Optional[SalesOrder]:
        stmt = select(SalesOrder).where(
            and_(SalesOrder.id == order_id, SalesOrder.tenant_id == tenant_id, *scope.orders())
        ).options(selectinload(SalesOrder.items))
        res = await self.db.execute(stmt)
        return res.scalar_one_or_none()

    async def list_orders(
        self,
        tenant_id: str,
        status: Optional[str] = None,
        scope: AccessScope = TENANT_WIDE,
        site_id: Optional[str] = None
    ) -> List[SalesOrder]:
        query = select(SalesOrder).where(SalesOrder.tenant_id == tenant_id, *scope.orders())
        if site_id:
            query = query.where(SalesOrder.site_id == site_id)
        if status:
            query = query.where(SalesOrder.status == status.upper())
        query = query.options(selectinload(SalesOrder.items)).order_by(SalesOrder.created_at.desc())
        res = await self.db.execute(query)
        return list(res.scalars().all())
