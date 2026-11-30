"""
Executor for manager voice actions confirmed with a fresh step-up TOTP
(remediation plan A4 / finding F-06: "make execute call the domain service").

Invariants kept:
  * voice never decides money or state itself: every action is executed by the owning
    deterministic domain service, which re-applies its own rules (four-eyes on refunds,
    refund caps, PO and order state machines, optimistic locking);
  * the confirming user must hold the domain permission at execution time, exactly as if
    they had used the console; a voice-only permission is not enough;
  * the target is a typed reference extracted deterministically from the spoken command
    (an order or purchase-order number), never a model guess; anything ambiguous or not
    found is left for the console;
  * discount overrides and bulk mutations are never executed from voice;
  * every outcome (executed or not) is written to the audit log with the action token.
"""
import json
import re
import uuid
from typing import Any, Dict, Optional, Tuple

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.core.policy_service import policy_service
from src.backend.models.entities import AuditEvent, PurchaseOrder, RefundRequest, SalesOrder

# Business document numbers as spoken/typed: "SO-2026-0012", "PO-2026-0003", "CMD-778".
_REF = re.compile(r"\b([A-Z]{2,4}-[A-Z0-9]+(?:-[A-Z0-9]+)*)\b", re.IGNORECASE)

EXECUTABLE_PERMISSION = {
    "ISSUE_REFUND": "refunds:approve",
    "APPROVE_PURCHASE_ORDER": "procurement:manage",
    "CANCEL_ORDER": "orders:manage",
}
CONSOLE_ONLY = {"APPLY_OVERRIDE_DISCOUNT", "BULK_DATA_MUTATION"}


class VoiceActionPermissionError(Exception):
    """The confirming user lacks the domain permission the action needs."""


def extract_target_ref(command_text: str) -> Optional[str]:
    """Returns the single document number in the command, or None if there is none or several."""
    refs = {m.group(1).upper() for m in _REF.finditer(command_text or "")}
    return refs.pop() if len(refs) == 1 else None


def _pending(reason: str, action_type: str, **extra) -> Tuple[bool, Dict[str, Any], str]:
    return False, {"status": "AUTHORIZED_PENDING_EXECUTION", "action_type": action_type, "reason": reason, **extra}, (
        f"Action '{action_type}' authorized with verified step-up MFA, but not executed by voice ({reason}). "
        "Complete it from the management console."
    )


class VoiceActionExecutor:
    def __init__(self, db: AsyncSession, ctx):
        self.db = db
        self.ctx = ctx

    def _has(self, permission: str) -> bool:
        return permission in (self.ctx.permissions or []) or policy_service.check_permission(self.ctx.roles, permission)

    async def execute(self, action: Dict[str, Any]) -> Tuple[bool, Dict[str, Any], str]:
        action_type = action["action_type"]
        target = (action.get("parameters") or {}).get("target_ref")
        if action_type in CONSOLE_ONLY or action_type not in EXECUTABLE_PERMISSION:
            outcome = _pending("CONSOLE_ONLY", action_type)
        elif not target:
            outcome = _pending("TARGET_REQUIRED", action_type)
        elif not self._has(EXECUTABLE_PERMISSION[action_type]):
            await self._audit(action, "DENIED", {"missing_permission": EXECUTABLE_PERMISSION[action_type]})
            raise VoiceActionPermissionError(f"Missing required permission: {EXECUTABLE_PERMISSION[action_type]}")
        else:
            outcome = await getattr(self, "_" + action_type.lower())(target, action_type)
        executed, result, _ = outcome
        await self._audit(action, "SUCCESS" if executed else "NOT_EXECUTED", result)
        return outcome

    # -- executable actions: each delegates to the owning domain service ------------------
    async def _issue_refund(self, ref: str, action_type: str):
        from src.backend.domains.payments.service import PaymentError, PaymentService
        order = await self._order(ref)
        if not order:
            return _pending("TARGET_NOT_FOUND", action_type, target_ref=ref)
        pending = (await self.db.execute(select(RefundRequest).where(and_(
            RefundRequest.tenant_id == self.ctx.tenant_id, RefundRequest.order_id == order.id,
            RefundRequest.status == "REQUESTED")))).scalars().all()
        if len(pending) != 1:
            return _pending("NO_SINGLE_PENDING_REFUND", action_type, target_ref=ref, pending_count=len(pending))
        try:
            refund = await PaymentService(self.db).approve_and_process_refund(
                tenant_id=self.ctx.tenant_id, refund_id=pending[0].id,
                approved_by_user_id=self.ctx.user_id, step_up_mfa_verified=True)  # fresh TOTP verified by caller
        except PaymentError as e:
            return _pending("DOMAIN_REFUSED", action_type, target_ref=ref, detail=str(e))
        return True, {"status": "EXECUTED", "action_type": action_type, "target_ref": ref,
                      "refund_id": refund.id, "refund_status": refund.status, "amount_cents": refund.amount_cents}, (
            f"Remboursement {refund.amount_cents / 100:.2f} {refund.currency} approuvé pour la commande {ref}.")

    async def _approve_purchase_order(self, ref: str, action_type: str):
        from src.backend.domains.procurement.service import ProcurementError, ProcurementService
        po = (await self.db.execute(select(PurchaseOrder).where(and_(
            PurchaseOrder.tenant_id == self.ctx.tenant_id, PurchaseOrder.po_number == ref)))).scalars().first()
        if not po:
            return _pending("TARGET_NOT_FOUND", action_type, target_ref=ref)
        try:
            po = await ProcurementService(self.db).approve_purchase_order(
                self.ctx.tenant_id, po.id, approved_by_user_id=self.ctx.user_id)
        except ProcurementError as e:
            return _pending("DOMAIN_REFUSED", action_type, target_ref=ref, detail=str(e))
        return True, {"status": "EXECUTED", "action_type": action_type, "target_ref": ref,
                      "purchase_order_id": po.id, "po_status": po.status}, f"Bon de commande {ref} approuvé."

    async def _cancel_order(self, ref: str, action_type: str):
        from src.backend.domains.orders.service import OrderError, OrderService
        order = await self._order(ref)
        if not order:
            return _pending("TARGET_NOT_FOUND", action_type, target_ref=ref)
        try:
            order = await OrderService(self.db).cancel_order(
                tenant_id=self.ctx.tenant_id, order_id=order.id, expected_version=order.version,
                reason="Annulation confirmée par le copilote vocal (MFA)", user_id=self.ctx.user_id)
        except OrderError as e:
            return _pending("DOMAIN_REFUSED", action_type, target_ref=ref, detail=str(e))
        return True, {"status": "EXECUTED", "action_type": action_type, "target_ref": ref,
                      "order_id": order.id, "order_status": order.status}, f"Commande {ref} annulée."

    async def _order(self, ref: str) -> Optional[SalesOrder]:
        return (await self.db.execute(select(SalesOrder).where(and_(
            SalesOrder.tenant_id == self.ctx.tenant_id, SalesOrder.order_number == ref)))).scalars().first()

    async def _audit(self, action: Dict[str, Any], status: str, result: Dict[str, Any]) -> None:
        self.db.add(AuditEvent(
            id=str(uuid.uuid4()), tenant_id=self.ctx.tenant_id, actor_id=self.ctx.user_id,
            event_type="VOICE_ACTION_EXECUTION", resource_type="MANAGER_ACTION_PREVIEW",
            resource_id=action.get("action_token"), action=action["action_type"], status=status,
            payload_json=json.dumps({"result": result, "summary": action.get("summary")}, default=str)))
        await self.db.flush()
