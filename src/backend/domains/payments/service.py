"""
Payment Domain Service & Sandbox Adapter.
Handles Payment Intent Lifecycle, Cryptographic Webhook HMAC Signatures,
Payment Deduplication, Independent Reconciliation, and Safe Refund Authorization.
(Controls 31, 32, 48, 57, 58, 59; SAI-07, SAI-08)
Step 05: Sprint 3 - Transact

C13: the provider side goes through a PaymentGateway (integrations/providers/payments.py) chosen
by settings.payment_provider_mode. In simulator mode the historical sandbox behaviour is kept
(pi_test_ intents, tok_sandbox_* confirmation). In adapter/sandbox/live mode intents and refunds
are created at the provider over HTTP with idempotency keys and timeout reconciliation, the
sandbox confirm endpoint is refused, and paid state comes ONLY from the signed webhook.
"""
import hmac
import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Optional, Dict, Any, List
from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.backend.models.entities import (
    PaymentIntent, PaymentTransaction, RefundRequest, SalesOrder,
    InboundRawEvent, AuditEvent
)
from src.backend.domains.orders.service import PAYABLE_ORDER_STATUSES, OrderService

logger = logging.getLogger("SalesAI.Payments")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class PaymentError(Exception):
    pass


class InvalidWebhookSignatureError(PaymentError):
    pass


class DuplicateWebhookEventError(PaymentError):
    pass


class PaymentFailedError(PaymentError):
    pass


class PaymentProviderError(PaymentError):
    def __init__(self, reason: str, retryable: bool = False):
        super().__init__(reason)
        self.retryable = retryable


class RefundExceedsPaidAmountError(PaymentError):
    pass


class UnauthorizedRefundError(PaymentError):
    pass


class PaymentService:
    def __init__(self, db: AsyncSession, order_service: Optional[OrderService] = None, gateway=None):
        self.db = db
        self.order_service = order_service or OrderService(db)
        if gateway is None:
            from src.backend.integrations.providers.registry import get_provider_registry
            gateway = get_provider_registry().payment
        self.gateway = gateway

    @property
    def _networked(self) -> bool:
        return bool(getattr(self.gateway, "networked", False))

    async def _provider_call(self, coro):
        """Provider errors surface as PaymentError with a safe reason (no secrets, no bodies)."""
        from src.backend.integrations.providers.base import ProviderError
        try:
            return await coro
        except ProviderError as exc:
            raise PaymentProviderError(exc.reason, retryable=exc.retryable or exc.ambiguous) from None

    @staticmethod
    def verify_webhook_signature(
        raw_payload: str,
        signature: str,
        secret: str
    ) -> bool:
        """
        Cryptographically verifies HMAC-SHA256 signature for inbound payment webhooks.
        Rejects tampered or unauthenticated payloads (Control 31).
        """
        if not signature or not secret:
            return False

        computed = hmac.new(
            secret.encode("utf-8"),
            raw_payload.encode("utf-8"),
            hashlib.sha256
        ).hexdigest()

        return hmac.compare_digest(computed.lower(), signature.lower())

    async def create_payment_intent(
        self,
        tenant_id: str,
        order_id: str,
        provider: str = "STRIPE_SANDBOX",
        idempotency_key: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None
    ) -> PaymentIntent:
        # Idempotency check
        if idempotency_key:
            stmt = select(PaymentIntent).where(
                and_(
                    PaymentIntent.tenant_id == tenant_id,
                    PaymentIntent.idempotency_key == idempotency_key
                )
            )
            res = await self.db.execute(stmt)
            existing = res.scalar_one_or_none()
            if existing:
                return existing

        order_stmt = select(SalesOrder).where(
            and_(SalesOrder.id == order_id, SalesOrder.tenant_id == tenant_id)
        )
        order_res = await self.db.execute(order_stmt)
        order = order_res.scalar_one_or_none()
        if not order:
            raise PaymentError(f"Order {order_id} not found")

        if order.status not in ("PENDING_PAYMENT", "PAYMENT_AUTHORIZED"):
            raise PaymentError(f"Cannot create payment intent for order in status {order.status}")

        local_id = str(uuid.uuid4())
        meta = dict(metadata or {})
        if self._networked:
            # Real provider call: integer minor units + ISO 4217, Idempotency-Key, and an
            # ambiguous timeout is reconciled at the provider (lookup by selia_ref) before retry.
            gw = await self._provider_call(self.gateway.create_intent(
                amount_minor=int(order.grand_total_cents), currency=order.currency, selia_ref=local_id,
                idempotency_key=f"pi-{idempotency_key or local_id}"))
            provider_intent_id, client_secret, initial_status = gw.provider_intent_id, gw.client_secret, gw.status
            if initial_status == "SUCCEEDED":
                initial_status = "PROCESSING"  # paid state is only ever taken from the signed webhook
            meta["provider"] = {"name": self.gateway.name, "mode": self.gateway.mode, "attempts": gw.attempts,
                                "reconciled": gw.reconciled, "latency_ms": round(gw.latency_ms, 2)}
        elif getattr(self.gateway, "mode", "simulator") == "simulator":
            provider_intent_id = f"pi_test_{uuid.uuid4().hex[:16]}"
            client_secret = f"{provider_intent_id}_secret_{uuid.uuid4().hex[:8]}"
            initial_status = "REQUIRES_PAYMENT_METHOD"
        else:
            raise PaymentProviderError("payment provider disabled")

        intent = PaymentIntent(
            id=local_id,
            tenant_id=tenant_id,
            order_id=order.id,
            provider=provider.upper(),
            provider_intent_id=provider_intent_id,
            client_secret=client_secret,
            amount_cents=order.grand_total_cents,
            currency=order.currency,
            status=initial_status,
            idempotency_key=idempotency_key,
            metadata_json=json.dumps(meta)
        )
        self.db.add(intent)
        await self.db.flush()
        return intent

    async def confirm_payment_intent(
        self,
        tenant_id: str,
        intent_id: str,
        payment_method_token: str = "tok_sandbox_valid_card",
        payment_method_type: str = "CARD",
        idempotency_key: Optional[str] = None
    ) -> PaymentTransaction:
        if self._networked:
            # With a real provider the card is confirmed client-side (provider SDK) and the
            # paid transition comes only from the signed webhook - never from this endpoint.
            raise PaymentError("Direct confirmation is only available with the payment simulator; "
                               "the provider webhook confirms payment")
        # Lock intent
        stmt = select(PaymentIntent).where(
            and_(PaymentIntent.id == intent_id, PaymentIntent.tenant_id == tenant_id)
        ).with_for_update()
        res = await self.db.execute(stmt)
        intent = res.scalar_one_or_none()
        if not intent:
            raise PaymentError("Payment intent not found")

        if intent.status == "SUCCEEDED":
            # Idempotent return of existing successful transaction
            tx_stmt = select(PaymentTransaction).where(
                and_(
                    PaymentTransaction.payment_intent_id == intent.id,
                    PaymentTransaction.tenant_id == tenant_id,
                    PaymentTransaction.status == "SUCCESS"
                )
            )
            tx_res = await self.db.execute(tx_stmt)
            existing_tx = tx_res.scalar_one_or_none()
            if existing_tx:
                return existing_tx

        order_stmt = select(SalesOrder).where(SalesOrder.id == intent.order_id).with_for_update()
        order_res = await self.db.execute(order_stmt)
        order = order_res.scalar_one()
        # Before any capture is written: a caller may turn this refusal into an answer and still commit.
        if order.status not in PAYABLE_ORDER_STATUSES:
            raise PaymentError(f"Cannot confirm payment for order in status {order.status}")

        # Evaluate sandbox token
        if payment_method_token == "tok_sandbox_fail_card":
            intent.status = "FAILED"
            tx = PaymentTransaction(
                tenant_id=tenant_id,
                payment_intent_id=intent.id,
                order_id=intent.order_id,
                transaction_type="CAPTURE",
                amount_cents=intent.amount_cents,
                currency=intent.currency,
                provider_transaction_id=f"tx_fail_{uuid.uuid4().hex[:12]}",
                payment_method_type=payment_method_type,
                status="FAILED",
                raw_response_json='{"error": "card_declined", "code": "insufficient_funds"}'
            )
            self.db.add(tx)
            await self.db.flush()
            raise PaymentFailedError("Payment card was declined in sandbox simulation")

        # Success path
        provider_tx_id = f"tx_{uuid.uuid4().hex[:16]}"
        receipt_url = f"https://payments.sales-ai.local/receipts/{provider_tx_id}.pdf"

        intent.status = "SUCCEEDED"
        tx = PaymentTransaction(
            tenant_id=tenant_id,
            payment_intent_id=intent.id,
            order_id=intent.order_id,
            transaction_type="CAPTURE",
            amount_cents=intent.amount_cents,
            currency=intent.currency,
            provider_transaction_id=provider_tx_id,
            payment_method_type=payment_method_type,
            status="SUCCESS",
            receipt_url=receipt_url,
            raw_response_json='{"status": "succeeded", "captured": true}'
        )
        self.db.add(tx)

        # Transition order to PAID and commit stock holds
        await self.order_service.mark_order_paid(
            tenant_id=tenant_id,
            order_id=order.id,
            expected_version=order.version,
            transaction_id=provider_tx_id
        )

        await self.db.flush()
        return tx

    async def process_webhook_event(
        self,
        tenant_id: str,
        provider: str,
        raw_payload_str: str,
        signature: str,
        webhook_secret: str,
        timestamp: Optional[int] = None,
        require_timestamp: bool = False,
        tolerance_seconds: int = 300,
        require_amount_match: bool = False
    ) -> Dict[str, Any]:
        """
        Processes verified inbound payment webhook callbacks.
        Guarantees deduplication, cryptographic signature verification,
        and authoritative state transition (Controls 31, 32, 59).
        """
        # 1. Cryptographic HMAC verification
        # F-02: when a timestamp is used it is part of the signed message ("<ts>.<body>"),
        # so it cannot be altered, and stale deliveries are rejected.
        if require_timestamp and timestamp is None:
            raise InvalidWebhookSignatureError("Missing signed webhook timestamp")
        if timestamp is not None:
            import time as _time
            if abs(int(_time.time()) - int(timestamp)) > tolerance_seconds:
                raise InvalidWebhookSignatureError("Webhook timestamp outside tolerance window (replay protection)")
            signed_message = f"{int(timestamp)}.{raw_payload_str}"
        else:
            signed_message = raw_payload_str
        if not self.verify_webhook_signature(signed_message, signature, webhook_secret):
            raise InvalidWebhookSignatureError("Inbound webhook HMAC signature verification failed")

        payload = json.loads(raw_payload_str)
        event_id = payload.get("event_id") or payload.get("id")
        event_type = payload.get("event_type") or payload.get("type")

        if not event_id:
            raise PaymentError("Missing event identifier in payment webhook")

        # 2. Replay Deduplication via inbound_raw_events
        dedup_stmt = select(InboundRawEvent).where(
            and_(
                InboundRawEvent.tenant_id == tenant_id,
                InboundRawEvent.channel_type == f"PAYMENT_{provider.upper()}",
                InboundRawEvent.provider_event_id == event_id
            )
        )
        dedup_res = await self.db.execute(dedup_stmt)
        if dedup_res.scalar_one_or_none():
            return {"status": "duplicate_ignored", "event_id": event_id}

        raw_event = InboundRawEvent(
            tenant_id=tenant_id,
            channel_type=f"PAYMENT_{provider.upper()}",
            provider_event_id=event_id,
            payload_json=raw_payload_str,
            signature_verified=True,
            processing_status="PROCESSED"
        )
        self.db.add(raw_event)

        # 3. Handle Event Types
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        data_object = data.get("object") if isinstance(data.get("object"), dict) else {}
        if event_type == "payment_intent.succeeded":
            provider_intent_id = (payload.get("provider_intent_id") or data_object.get("id")
                                  or data.get("id"))
            stmt = select(PaymentIntent).where(
                and_(
                    PaymentIntent.tenant_id == tenant_id,
                    PaymentIntent.provider_intent_id == provider_intent_id
                )
            ).with_for_update()
            res = await self.db.execute(stmt)
            intent = res.scalar_one_or_none()
            if intent and require_amount_match:
                # F-02: the provider-reported amount/currency must match the intent exactly.
                data_obj = payload.get("data", {}) if isinstance(payload.get("data"), dict) else {}
                data_obj = data_obj.get("object", data_obj) if isinstance(data_obj.get("object"), dict) else data_obj
                reported_amount = payload.get("amount_cents", data_obj.get("amount"))
                reported_currency = (payload.get("currency") or data_obj.get("currency") or "").upper()
                if reported_amount is None or int(reported_amount) != int(intent.amount_cents):
                    raise PaymentError("Webhook amount does not match the payment intent amount")
                if reported_currency and reported_currency != (intent.currency or "").upper():
                    raise PaymentError("Webhook currency does not match the payment intent currency")
            if intent and intent.status != "SUCCEEDED":
                intent.status = "SUCCEEDED"
                provider_tx_id = f"tx_wh_{uuid.uuid4().hex[:12]}"

                tx = PaymentTransaction(
                    tenant_id=tenant_id,
                    payment_intent_id=intent.id,
                    order_id=intent.order_id,
                    transaction_type="CAPTURE",
                    amount_cents=intent.amount_cents,
                    currency=intent.currency,
                    provider_transaction_id=provider_tx_id,
                    payment_method_type="WEBHOOK_CAPTURED",
                    status="SUCCESS",
                    receipt_url=f"https://payments.sales-ai.local/receipts/{provider_tx_id}.pdf",
                    raw_response_json=raw_payload_str
                )
                self.db.add(tx)

                order_stmt = select(SalesOrder).where(SalesOrder.id == intent.order_id).with_for_update()
                order_res = await self.db.execute(order_stmt)
                order = order_res.scalar_one()

                if order.status in PAYABLE_ORDER_STATUSES:
                    await self.order_service.mark_order_paid(
                        tenant_id=tenant_id,
                        order_id=order.id,
                        expected_version=order.version,
                        transaction_id=provider_tx_id
                    )
                else:
                    self._record_capture_to_refund(order, intent, provider_tx_id)

        elif event_type == "payment_intent.payment_failed":
            provider_intent_id = (payload.get("provider_intent_id") or data_object.get("id")
                                  or data.get("id"))
            stmt = select(PaymentIntent).where(
                and_(
                    PaymentIntent.tenant_id == tenant_id,
                    PaymentIntent.provider_intent_id == provider_intent_id
                )
            ).with_for_update()
            res = await self.db.execute(stmt)
            intent = res.scalar_one_or_none()
            if intent and intent.status != "SUCCEEDED":
                # A late failure never downgrades a captured payment.
                intent.status = "FAILED"

        elif event_type in ("charge.refunded", "refund.updated", "refund.succeeded"):
            # C13: provider confirmation of a refund created by approve_and_process_refund.
            if event_type == "charge.refunded":
                refunds = ((data_object.get("refunds") or {}).get("data") or [])
            else:
                refunds = [data_object]
            for r in refunds:
                if str(r.get("status", "")) != "succeeded" or not r.get("id"):
                    continue
                refund = (await self.db.execute(select(RefundRequest).where(and_(
                    RefundRequest.tenant_id == tenant_id,
                    RefundRequest.provider_refund_id == str(r["id"]),
                )).with_for_update())).scalar_one_or_none()
                ref = str(((r.get("metadata") or {}).get("selia_ref")) or "")
                if refund is None and ref:
                    # C14: the webhook can overtake phase 3 of approve_and_process_refund (provider id not
                    # stored yet): match the refund by the Selia reference sent with the provider call.
                    refund = (await self.db.execute(select(RefundRequest).where(and_(
                        RefundRequest.tenant_id == tenant_id, RefundRequest.id == ref,
                    )).with_for_update())).scalar_one_or_none()
                if refund is None or refund.status not in ("SUBMITTING", "PROCESSING"):
                    continue
                if r.get("amount") is not None and int(r["amount"]) != int(refund.amount_cents):
                    raise PaymentError("Webhook refund amount does not match the refund request")
                await self._finalize_refund(tenant_id, refund, refund.approved_by_user_id or "provider_webhook",
                                            str(r["id"]), raw_response_json=raw_payload_str)

        await self.db.flush()
        return {"status": "processed", "event_id": event_id, "event_type": event_type}

    def _record_capture_to_refund(self, order: SalesOrder, intent: PaymentIntent, transaction_id: str) -> None:
        """
        The provider took money for an order that no longer waits for payment (cancelled meanwhile, or already
        paid). Refusing the webhook would only lose the record of that money: the capture is kept, the order
        does not move, and the audit event tells a person to refund it.
        """
        if order.payment_status == "UNPAID":
            order.payment_status = "PAID"  # true, and what the refund flow requires
            order.version += 1
        logger.warning("Payment captured for an order in status %s: refund review needed (order_id=%s)",
                       order.status, order.id)
        self.db.add(AuditEvent(
            id=str(uuid.uuid4()), tenant_id=order.tenant_id, event_type="PAYMENT_CAPTURED_ORDER_NOT_PAYABLE",
            resource_type="SALES_ORDER", resource_id=order.id, action="REFUND_REVIEW", status="PENDING",
            payload_json=json.dumps({"order_status": order.status, "transaction_id": transaction_id,
                                     "amount_cents": intent.amount_cents, "currency": intent.currency})))

    async def create_refund_request(
        self,
        tenant_id: str,
        order_id: str,
        amount_cents: int,
        reason: str,
        requested_by_user_id: Optional[str] = None,
        idempotency_key: Optional[str] = None
    ) -> RefundRequest:
        if amount_cents <= 0:
            raise PaymentError("Refund amount must be greater than zero")

        # Lock the order so concurrent refund requests are serialised (F-03).
        order_stmt = select(SalesOrder).where(
            and_(SalesOrder.id == order_id, SalesOrder.tenant_id == tenant_id)
        ).with_for_update()
        order_res = await self.db.execute(order_stmt)
        order = order_res.scalar_one_or_none()
        if not order:
            raise PaymentError("Order not found")

        # Idempotency: replaying the same key returns the original request; reusing it
        # for different terms is rejected (F-03).
        if idempotency_key:
            existing = (await self.db.execute(select(RefundRequest).where(and_(
                RefundRequest.tenant_id == tenant_id,
                RefundRequest.idempotency_key == idempotency_key
            )))).scalars().first()
            if existing:
                if existing.order_id == order.id and existing.amount_cents == amount_cents:
                    return existing
                raise PaymentError("Idempotency key already used for a different refund request")

        if order.payment_status not in ("PAID", "PARTIALLY_REFUNDED"):
            raise PaymentError(f"Cannot refund order with payment_status {order.payment_status}. Must be PAID.")

        if amount_cents > order.grand_total_cents:
            raise RefundExceedsPaidAmountError(
                f"Refund amount {amount_cents} cents exceeds order total {order.grand_total_cents} cents"
            )

        # Cumulative ceiling: open + completed refunds can never exceed the paid amount (F-03).
        already_committed = await self._committed_refund_cents(tenant_id, order.id)
        if already_committed + amount_cents > order.grand_total_cents:
            raise RefundExceedsPaidAmountError(
                f"Refund amount {amount_cents} cents plus existing refunds {already_committed} cents "
                f"exceeds order total {order.grand_total_cents} cents"
            )

        refund = RefundRequest(
            tenant_id=tenant_id,
            order_id=order.id,
            amount_cents=amount_cents,
            currency=order.currency,
            reason=reason,
            status="REQUESTED",
            requested_by_user_id=requested_by_user_id,
            idempotency_key=idempotency_key
        )
        self.db.add(refund)
        await self.db.flush()
        return refund

    async def _committed_refund_cents(
        self, tenant_id: str, order_id: str,
        statuses: tuple = ("REQUESTED", "APPROVED", "SUBMITTING", "PROCESSING", "COMPLETED")
    ) -> int:
        from sqlalchemy import func
        total = (await self.db.execute(
            select(func.coalesce(func.sum(RefundRequest.amount_cents), 0)).where(and_(
                RefundRequest.tenant_id == tenant_id,
                RefundRequest.order_id == order_id,
                RefundRequest.status.in_(statuses)
            ))
        )).scalar()
        return int(total or 0)

    async def _refundable_intent(self, tenant_id: str, refund: RefundRequest) -> PaymentIntent:
        """The payment a refund gives back: its linked intent, else the order's captured one. Never an invented id."""
        intent = None
        if refund.payment_intent_id:
            intent = (await self.db.execute(select(PaymentIntent).where(and_(
                PaymentIntent.id == refund.payment_intent_id, PaymentIntent.tenant_id == tenant_id)))).scalar_one_or_none()
        if intent is None:
            intent = (await self.db.execute(select(PaymentIntent).where(and_(
                PaymentIntent.order_id == refund.order_id, PaymentIntent.tenant_id == tenant_id,
                PaymentIntent.status == "SUCCEEDED")))).scalars().first()
        if intent is None:
            raise PaymentError("Cannot refund: the order has no captured payment")
        return intent

    async def approve_and_process_refund(
        self,
        tenant_id: str,
        refund_id: str,
        approved_by_user_id: str,
        step_up_mfa_verified: bool = False
    ) -> RefundRequest:
        """
        C14: three phases so no PostgreSQL row lock is held across provider network I/O.
          1. short transaction: lock refund + order, enforce MFA / four-eyes / ceiling, mark SUBMITTING
             (counted against the ceiling, so a concurrent approval cannot double-refund), COMMIT;
          2. provider refund call with the deterministic idempotency key, no transaction open;
          3. short transaction: re-lock the refund and record the outcome (COMPLETED / PROCESSING / FAILED).
        A SUBMITTING refund whose outcome is unknown (timeout, crash) stays counted against the ceiling and is
        resumed by approving it again: the same idempotency key plus the gateway's lookup-by-reference means the
        provider never refunds twice.
        """
        # Step-up MFA authorization enforcement (Control 15, SAI-08)
        if not step_up_mfa_verified:
            raise UnauthorizedRefundError("Step-up MFA verification required to approve financial refunds")

        stmt = select(RefundRequest).where(
            and_(RefundRequest.id == refund_id, RefundRequest.tenant_id == tenant_id)
        ).with_for_update().execution_options(populate_existing=True)
        res = await self.db.execute(stmt)
        refund = res.scalar_one_or_none()
        if not refund:
            raise PaymentError("Refund request not found")

        resuming = refund.status == "SUBMITTING" and self._networked
        if refund.status != "REQUESTED" and not resuming:
            return refund

        # Four-eyes principle: the requester can never approve their own refund (F-03).
        if refund.requested_by_user_id and refund.requested_by_user_id == approved_by_user_id:
            raise UnauthorizedRefundError("Segregation of duties: a refund cannot be approved by its requester")

        if not resuming:
            # Defence in depth: re-check the cumulative ceiling at approval time.
            order_lock = (await self.db.execute(
                select(SalesOrder).where(SalesOrder.id == refund.order_id, SalesOrder.tenant_id == tenant_id).with_for_update()
            )).scalar_one()
            # SUBMITTING / PROCESSING refunds (provider call in flight or confirmation pending) count too.
            completed = await self._committed_refund_cents(
                tenant_id, refund.order_id, statuses=("SUBMITTING", "PROCESSING", "COMPLETED"))
            if completed + refund.amount_cents > order_lock.grand_total_cents:
                raise RefundExceedsPaidAmountError(
                    f"Approving would refund {completed + refund.amount_cents} cents, "
                    f"exceeding order total {order_lock.grand_total_cents} cents"
                )
            # Before any change to the refund: a caller may turn this refusal into an answer and still commit.
            intent = await self._refundable_intent(tenant_id, refund)
            refund.payment_intent_id = intent.id
            refund.approved_by_user_id = approved_by_user_id

        if not self._networked:
            if getattr(self.gateway, "mode", "simulator") != "simulator":
                raise PaymentProviderError("payment provider disabled")
            # Simulator: no network I/O, so it completes inside the locked transaction (development only).
            provider_refund_id = f"re_{uuid.uuid4().hex[:16]}"
            return await self._finalize_refund(
                tenant_id, refund, approved_by_user_id, provider_refund_id,
                raw_response_json=f'{{"refund_id": "{provider_refund_id}", "status": "succeeded", "simulated": true}}')

        # ---- phase 1: reserve the amount (SUBMITTING) and release every lock before any network I/O
        if not resuming:
            refund.status = "SUBMITTING"
            self.db.add(AuditEvent(
                id=str(uuid.uuid4()), tenant_id=tenant_id, actor_id=approved_by_user_id,
                event_type="REFUND_APPROVED", resource_type="REFUND_REQUEST", resource_id=refund.id,
                action="REFUND", status="PENDING",
                payload_json=json.dumps({"amount_cents": refund.amount_cents, "phase": "SUBMITTING"})))
        intent = (await self.db.execute(select(PaymentIntent).where(and_(
            PaymentIntent.id == refund.payment_intent_id, PaymentIntent.tenant_id == tenant_id)))).scalar_one()
        call = dict(provider_intent_id=intent.provider_intent_id, amount_minor=int(refund.amount_cents),
                    currency=refund.currency, selia_ref=refund.id, idempotency_key=f"refund-{refund.id}")
        refund_pk = refund.id
        await self.db.commit()  # releases the refund and order row locks

        # ---- phase 2: provider call, no transaction and no row lock held
        outcome, gw = None, None
        try:
            gw = await self._provider_call(self.gateway.create_refund(**call))
        except PaymentProviderError as exc:
            if exc.retryable:
                # Unknown outcome or provider unavailable: the refund stays SUBMITTING (still reserved against
                # the ceiling) and is resumed with the same idempotency key.
                await self._rebind(tenant_id)
                raise
            outcome = exc
            if resuming:
                # An earlier attempt had an unknown outcome, so a refusal now (expired key, already refunded...)
                # does not prove that no refund exists: ask the provider before releasing the reserved amount.
                try:
                    gw = await self._provider_call(self.gateway.find_refund_by_ref(
                        call["provider_intent_id"], refund_pk))
                except PaymentProviderError as lookup_exc:
                    await self._rebind(tenant_id)
                    raise PaymentProviderError(f"refund outcome unknown: {lookup_exc}", retryable=True) from None
                if gw is not None:
                    if gw.amount_minor != call["amount_minor"]:
                        await self._rebind(tenant_id)
                        raise PaymentProviderError("provider holds a refund for a different amount", retryable=True)
                    outcome = None

        # ---- phase 3: short transaction to record the outcome
        await self._rebind(tenant_id)
        # populate_existing: re-read the committed row, never the session's cached copy (a webhook or a parallel
        # approval may have recorded the outcome while the provider call was in flight).
        refund = (await self.db.execute(select(RefundRequest).where(and_(
            RefundRequest.id == refund_pk, RefundRequest.tenant_id == tenant_id)).with_for_update()
            .execution_options(populate_existing=True))).scalar_one()
        if refund.status != "SUBMITTING":
            return refund  # a signed provider webhook already recorded the outcome
        if outcome is not None:
            await self._record_refund_failure(tenant_id, refund, approved_by_user_id, str(outcome))
            raise outcome
        refund.provider_refund_id = gw.provider_refund_id
        if gw.status == "succeeded":
            return await self._finalize_refund(tenant_id, refund, refund.approved_by_user_id or approved_by_user_id,
                                               gw.provider_refund_id,
                                               raw_response_json=json.dumps({"refund_id": gw.provider_refund_id,
                                                                             "status": gw.status,
                                                                             "reconciled": gw.reconciled}))
        if gw.status in ("failed", "canceled"):
            await self._record_refund_failure(tenant_id, refund, approved_by_user_id, f"provider refund {gw.status}")
            raise PaymentProviderError(f"provider refund {gw.status}")
        # pending: the signed charge.refunded / refund.updated webhook completes it.
        refund.status = "PROCESSING"
        self.db.add(AuditEvent(
            id=str(uuid.uuid4()), tenant_id=tenant_id, actor_id=approved_by_user_id,
            event_type="REFUND_SUBMITTED", resource_type="REFUND_REQUEST", resource_id=refund.id,
            action="REFUND", status="PENDING",
            payload_json=json.dumps({"amount_cents": refund.amount_cents, "provider_refund_id": gw.provider_refund_id})))
        await self.db.flush()
        return refund

    async def _record_refund_failure(self, tenant_id: str, refund: RefundRequest, actor_id: str, reason: str) -> None:
        """Commits FAILED before the caller raises: the request's rollback would otherwise undo it and leave the
        refund SUBMITTING, reserving the order's refund ceiling for money the provider never moved."""
        refund.status = "FAILED"
        self.db.add(AuditEvent(
            id=str(uuid.uuid4()), tenant_id=tenant_id, actor_id=actor_id,
            event_type="REFUND_FAILED", resource_type="REFUND_REQUEST", resource_id=refund.id,
            action="REFUND", status="FAILURE",
            payload_json=json.dumps({"amount_cents": refund.amount_cents, "reason": reason})))
        await self.db.commit()
        await self._rebind(tenant_id)

    async def _rebind(self, tenant_id: str) -> None:
        """The RLS tenant GUC is transaction-local: bind it again after a COMMIT."""
        from src.backend.core.database import bind_tenant_context
        await bind_tenant_context(self.db, tenant_id)

    async def _finalize_refund(self, tenant_id: str, refund: RefundRequest, approved_by_user_id: str,
                               provider_refund_id: str, raw_response_json: str) -> RefundRequest:
        """Marks a refund COMPLETED with its ledger transaction, order status and audit event."""
        completed = await self._committed_refund_cents(tenant_id, refund.order_id, statuses=("COMPLETED",))
        if not refund.payment_intent_id:
            refund.payment_intent_id = (await self._refundable_intent(tenant_id, refund)).id
        refund.status = "COMPLETED"
        refund.provider_refund_id = provider_refund_id

        # Record refund transaction
        tx = PaymentTransaction(
            tenant_id=tenant_id,
            payment_intent_id=refund.payment_intent_id,
            order_id=refund.order_id,
            transaction_type="REFUND",
            amount_cents=refund.amount_cents,
            currency=refund.currency,
            provider_transaction_id=provider_refund_id,
            payment_method_type="REFUND",
            status="SUCCESS",
            raw_response_json=raw_response_json
        )
        self.db.add(tx)

        # Update order status
        order_stmt = select(SalesOrder).where(SalesOrder.id == refund.order_id).with_for_update()
        order_res = await self.db.execute(order_stmt)
        order = order_res.scalar_one()

        # Only a full refund refunds the order; partial refunds are tracked as such.
        total_refunded = completed + refund.amount_cents
        if total_refunded >= order.grand_total_cents:
            order.payment_status = "REFUNDED"
            order.status = "REFUNDED"
        else:
            order.payment_status = "PARTIALLY_REFUNDED"
        order.version += 1

        audit = AuditEvent(
            id=str(uuid.uuid4()),
            tenant_id=tenant_id,
            actor_id=approved_by_user_id,
            event_type="REFUND_PROCESSED",
            resource_type="REFUND_REQUEST",
            resource_id=refund.id,
            action="REFUND",
            status="SUCCESS",
            payload_json=json.dumps({"amount_cents": refund.amount_cents, "provider_refund_id": provider_refund_id})
        )
        self.db.add(audit)
        await self.db.flush()
        return refund
