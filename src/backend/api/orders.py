"""
Sales Orders API Endpoints.
Order Creation, Idempotent Quote-to-Order Conversion, State Transitions, and Cancellation.
Step 05: Sprint 3 - Transact
"""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.core.database import get_db_session
from src.backend.core.access_scope import order_hidden_or_missing, require_order_access
from src.backend.core.auth_middleware import get_security_context, SecurityContext, require_permission
from src.backend.domains.orders.service import (
    OrderService, OrderError, OptimisticLockError,
    IdempotencyConflictError, InvalidOrderStateTransitionError, QuoteNotAcceptableError, OrderNotFoundError, OrderOutOfScopeError
)
from src.backend.core.refusal_audit import AccessRefused
from src.backend.domains.orders.history import get_order_status_history
from src.backend.domains.inventory.service import InsufficientStockError, InventoryError, UnknownSkuError
from src.backend.schemas.orders import (
    OrderCreateRequest, QuoteAcceptOrderRequest, OrderResponse,
    OrderItemResponse, OrderCancelRequest, OrderStatusHistoryResponse
)
from src.backend.models.entities import SalesOrder

router = APIRouter(prefix="/orders", tags=["Sales Orders"])


def map_order_to_response(order: SalesOrder) -> OrderResponse:
    item_responses = [
        OrderItemResponse(
            id=it.id,
            tenant_id=it.tenant_id,
            order_id=it.order_id,
            product_id=it.product_id,
            variant_id=it.variant_id,
            sku=it.sku,
            name=it.name,
            quantity=it.quantity,
            uom=it.uom,
            unit_price_cents=it.unit_price_cents,
            unit_cost_cents=it.unit_cost_cents,
            discount_percent=float(it.discount_percent),
            discount_cents=it.discount_cents,
            tax_rate_percent=float(it.tax_rate_percent),
            tax_cents=it.tax_cents,
            subtotal_cents=it.subtotal_cents,
            total_cents=it.total_cents,
            fulfillment_status=it.fulfillment_status,
            created_at=it.created_at
        )
        for it in (order.items or [])
    ]
    return OrderResponse(
        id=order.id,
        tenant_id=order.tenant_id,
        order_number=order.order_number,
        quote_id=order.quote_id,
        account_id=order.account_id,
        contact_id=order.contact_id,
        status=order.status,
        version=order.version,
        currency=order.currency,
        subtotal_cents=order.subtotal_cents,
        discount_total_cents=order.discount_total_cents,
        tax_total_cents=order.tax_total_cents,
        grand_total_cents=order.grand_total_cents,
        terms_hash=order.terms_hash,
        payment_status=order.payment_status,
        fulfillment_status=order.fulfillment_status,
        shipping_address_json=order.shipping_address_json,
        billing_address_json=order.billing_address_json,
        idempotency_key=order.idempotency_key,
        created_by_user_id=order.created_by_user_id,
        site_id=order.site_id,
        created_at=order.created_at,
        updated_at=order.updated_at,
        items=item_responses
    )


@router.post("", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
async def create_order(
    req: OrderCreateRequest,
    ctx: SecurityContext = Depends(require_permission("orders:manage")),
    db: AsyncSession = Depends(get_db_session)
):
    service = OrderService(db)
    items_data = [it.model_dump() for it in req.items]
    site_id = ctx.resolve_site(req.site_id)
    try:
        order = await service.create_order(
            tenant_id=ctx.tenant_id,
            account_id=req.account_id,
            contact_id=req.contact_id,
            currency=req.currency,
            items_data=items_data,
            shipping_address_json=req.shipping_address_json or "{}",
            billing_address_json=req.billing_address_json or "{}",
            idempotency_key=req.idempotency_key,
            user_id=ctx.user_id,
            site_id=site_id
        )
        return map_order_to_response(order)
    except (InsufficientStockError, IdempotencyConflictError) as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    except UnknownSkuError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except (OrderError, InventoryError) as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/from-quote", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
async def create_order_from_quote(
    req: QuoteAcceptOrderRequest,
    ctx: SecurityContext = Depends(require_permission("quotes:create")),
    db: AsyncSession = Depends(get_db_session)
):
    service = OrderService(db)
    try:
        order = await service.create_order_from_quote(
            tenant_id=ctx.tenant_id,
            quote_id=req.quote_id,
            expected_quote_version=req.expected_quote_version,
            shipping_address_json=req.shipping_address_json or "{}",
            billing_address_json=req.billing_address_json or "{}",
            idempotency_key=req.idempotency_key,
            user_id=ctx.user_id,
            scope=ctx.scope
        )
        return map_order_to_response(order)
    except OrderOutOfScopeError:
        raise AccessRefused("ORDER_NOT_ASSIGNED", correlation_id=ctx.correlation_id)
    except (OptimisticLockError, InsufficientStockError, IdempotencyConflictError) as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    except UnknownSkuError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except (OrderError, InventoryError) as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("", response_model=List[OrderResponse])
async def list_orders(
    status_filter: Optional[str] = Query(None, alias="status"),
    site_id: Optional[str] = Query(None),
    ctx: SecurityContext = Depends(require_permission("orders:read")),
    db: AsyncSession = Depends(get_db_session)
):
    """Without orders:read_all, only the orders the caller created or whose account is assigned to it."""
    service = OrderService(db)
    orders = await service.list_orders(tenant_id=ctx.tenant_id, status=status_filter, scope=ctx.scope,
                                       site_id=ctx.resolve_site(site_id))
    return [map_order_to_response(o) for o in orders]


@router.get("/{order_id}", response_model=OrderResponse)
async def get_order(
    order_id: str,
    ctx: SecurityContext = Depends(require_permission("orders:read")),
    db: AsyncSession = Depends(get_db_session)
):
    service = OrderService(db)
    order = await service.get_order_by_id(tenant_id=ctx.tenant_id, order_id=order_id, scope=ctx.scope)
    if not order:
        raise await order_hidden_or_missing(db, ctx, order_id)
    return map_order_to_response(order)


@router.get("/{order_id}/history", response_model=OrderStatusHistoryResponse)
async def get_order_history(
    order_id: str,
    ctx: SecurityContext = Depends(require_permission("orders:read")),
    db: AsyncSession = Depends(get_db_session)
):
    """Timestamped status transitions of one order, from the audit trail. Same visibility as the order itself."""
    found = await get_order_status_history(db, ctx.tenant_id, order_id, ctx.scope)
    if found is None:
        raise await order_hidden_or_missing(db, ctx, order_id)
    order, events, complete = found
    return OrderStatusHistoryResponse(
        order_id=order.id, order_number=order.order_number, current_status=order.status,
        payment_status=order.payment_status, currency=order.currency, complete=complete, events=events)


@router.post("/{order_id}/cancel", response_model=OrderResponse)
async def cancel_order(
    order_id: str,
    req: OrderCancelRequest,
    ctx: SecurityContext = Depends(require_permission("orders:manage")),
    db: AsyncSession = Depends(get_db_session)
):
    await require_order_access(db, ctx, order_id, ctx.operations_scope)
    service = OrderService(db)
    try:
        order = await service.cancel_order(
            tenant_id=ctx.tenant_id,
            order_id=order_id,
            expected_version=req.expected_version,
            reason=req.reason,
            user_id=ctx.user_id
        )
        return map_order_to_response(order)
    except OptimisticLockError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    except OrderNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    except OrderError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
