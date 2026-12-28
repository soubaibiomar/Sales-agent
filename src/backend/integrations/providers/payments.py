"""
C13 payment gateway adapters.

The gateway only moves money-related requests to the provider and returns what the provider
said; it never decides that an order is paid. Paid state still comes only from a signed,
deduplicated, amount-matched webhook processed by PaymentService (Step 05 invariants).

* StripeShapedPaymentGateway - real async HTTP client for the Stripe REST shape
  (POST /v1/payment_intents, GET /v1/payment_intents/search, POST /v1/refunds, GET /v1/refunds),
  form-encoded, Bearer key, Idempotency-Key on every POST. Amounts are integer minor units with
  an explicit ISO 4217 code; floats are refused.
  Ambiguous outcomes (read timeout after the request was sent) are reconciled by looking the
  object up by its Selia reference before one retry with the SAME idempotency key - the
  provider is asked what happened instead of guessing.
* SimulatorPaymentGateway - the historical in-process sandbox (pi_test_ ids), development only.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, Optional

from src.backend.integrations.providers.base import (
    HttpPolicy, ProviderError, ProviderMode, ResilientHttpClient, validate_provider_endpoint,
)

# Stripe answers a declined payment with HTTP 402: one customer's card, not an outage or our own billing. It must
# not open the breaker shared by every tenant's payments. Messaging and n8n keep 402 as an account-level failure.
PAYMENT_DECLINE_STATUSES = frozenset({402})

_ISO4217 = re.compile(r"^[A-Z]{3}$")
# ISO 4217 minor-unit exponents that differ from 2 (subset relevant to the platform).
_EXPONENT = {"JPY": 0, "KRW": 0, "XOF": 0, "XAF": 0, "TND": 3, "KWD": 3, "BHD": 3, "OMR": 3, "JOD": 3}


def currency_exponent(currency: str) -> int:
    return _EXPONENT.get(currency.upper(), 2)


def validate_money(amount_minor: Any, currency: str) -> tuple[int, str]:
    """Integer minor units only (no binary floats, no booleans) + an explicit ISO 4217 code."""
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int):
        raise ProviderError("amount must be an integer number of minor units", terminal=True)
    if amount_minor <= 0:
        raise ProviderError("amount must be positive", terminal=True)
    code = (currency or "").upper()
    if not _ISO4217.match(code):
        raise ProviderError("currency must be an ISO 4217 code", terminal=True)
    return amount_minor, code


def to_minor_units(amount: Decimal, currency: str) -> int:
    """Exact Decimal -> minor units (half-up); refuses float input."""
    if not isinstance(amount, Decimal):
        raise TypeError("amount must be a Decimal")
    exp = currency_exponent(currency)
    return int((amount * (Decimal(10) ** exp)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


_INTENT_STATUS = {
    "requires_payment_method": "REQUIRES_PAYMENT_METHOD",
    "requires_confirmation": "REQUIRES_CONFIRMATION",
    "requires_action": "REQUIRES_CONFIRMATION",
    "processing": "PROCESSING",
    "requires_capture": "REQUIRES_CAPTURE",
    "succeeded": "SUCCEEDED",
    "canceled": "CANCELLED",
}


@dataclass
class GatewayIntent:
    provider_intent_id: str
    client_secret: Optional[str]
    status: str  # platform vocabulary (PaymentIntent.status)
    amount_minor: int
    currency: str
    reconciled: bool = False
    attempts: int = 1
    latency_ms: float = 0.0
    raw_status: str = ""


@dataclass
class GatewayRefund:
    provider_refund_id: str
    status: str  # succeeded | pending | failed
    amount_minor: int
    reconciled: bool = False
    extra: Dict[str, Any] = field(default_factory=dict)


class PaymentGateway:
    name = "payment"
    mode = ProviderMode.DISABLED

    @property
    def networked(self) -> bool:
        return self.mode in ProviderMode.NETWORKED

    async def create_intent(self, *, amount_minor: int, currency: str, selia_ref: str,
                            idempotency_key: str) -> GatewayIntent:
        raise ProviderError("payment provider disabled")

    async def create_refund(self, *, provider_intent_id: str, amount_minor: int, currency: str,
                            selia_ref: str, idempotency_key: str) -> GatewayRefund:
        raise ProviderError("payment provider disabled")

    async def find_refund_by_ref(self, provider_intent_id: str, selia_ref: str) -> Optional[GatewayRefund]:
        """The refund the provider holds for this Selia reference, or None when it has none."""
        raise ProviderError("payment provider disabled")


class SimulatorPaymentGateway(PaymentGateway):
    name = "simulator"
    mode = ProviderMode.SIMULATOR

    async def create_intent(self, *, amount_minor: int, currency: str, selia_ref: str,
                            idempotency_key: str) -> GatewayIntent:
        validate_money(amount_minor, currency)
        pid = f"pi_test_{uuid.uuid4().hex[:16]}"
        return GatewayIntent(pid, f"{pid}_secret_{uuid.uuid4().hex[:8]}", "REQUIRES_PAYMENT_METHOD",
                             amount_minor, currency.upper(), raw_status="simulated")

    async def create_refund(self, *, provider_intent_id: str, amount_minor: int, currency: str,
                            selia_ref: str, idempotency_key: str) -> GatewayRefund:
        validate_money(amount_minor, currency)
        return GatewayRefund(f"re_{uuid.uuid4().hex[:16]}", "succeeded", amount_minor, extra={"simulated": True})


class StripeShapedPaymentGateway(PaymentGateway):
    name = "stripe"

    def __init__(self, *, base_url: str, api_key: str, mode: str, policy: HttpPolicy,
                 development: bool, transport=None, sleep=None):
        self.mode = mode
        self.base_url = validate_provider_endpoint(base_url, mode, development=development).rstrip("/")
        self._api_key = api_key
        kw = {"transport": transport}
        if sleep is not None:
            kw["sleep"] = sleep
        self.http = ResilientHttpClient("stripe", policy, decline_statuses=PAYMENT_DECLINE_STATUSES, **kw)

    def _auth(self) -> Dict[str, str]:
        if not self._api_key:
            raise ProviderError("stripe: api key not configured")
        return {"Authorization": f"Bearer {self._api_key}"}

    # -- intents ---------------------------------------------------------------
    @staticmethod
    def _intent(obj: Dict[str, Any], **kw) -> GatewayIntent:
        raw = str(obj.get("status", ""))
        return GatewayIntent(
            provider_intent_id=str(obj["id"]), client_secret=obj.get("client_secret"),
            status=_INTENT_STATUS.get(raw, "PROCESSING"), amount_minor=int(obj.get("amount", 0)),
            currency=str(obj.get("currency", "")).upper(), raw_status=raw, **kw)

    async def find_intent_by_ref(self, selia_ref: str) -> Optional[GatewayIntent]:
        resp, _, _ = await self.http.request(
            "GET", f"{self.base_url}/v1/payment_intents/search",
            params={"query": f"metadata['selia_ref']:'{selia_ref}'"}, headers=self._auth())
        data = resp.json().get("data") or []
        return self._intent(data[0], reconciled=True) if data else None

    async def create_intent(self, *, amount_minor: int, currency: str, selia_ref: str,
                            idempotency_key: str) -> GatewayIntent:
        amount_minor, code = validate_money(amount_minor, currency)
        form = {"amount": str(amount_minor), "currency": code.lower(),
                "metadata[selia_ref]": selia_ref, "automatic_payment_methods[enabled]": "true"}
        url = f"{self.base_url}/v1/payment_intents"
        try:
            resp, attempts, latency = await self.http.request(
                "POST", url, data=form, headers=self._auth(), idempotency_key=idempotency_key, retry_ambiguous=False)
        except ProviderError as exc:
            if not exc.ambiguous:
                raise
            # Unknown outcome: ask the provider before retrying the side effect.
            found = await self.find_intent_by_ref(selia_ref)
            if found:
                return found
            resp, attempts, latency = await self.http.request(
                "POST", url, data=form, headers=self._auth(), idempotency_key=idempotency_key, retry_ambiguous=False)
        intent = self._intent(resp.json(), attempts=attempts, latency_ms=latency)
        if intent.amount_minor != amount_minor or intent.currency != code:
            raise ProviderError("stripe: created intent amount/currency mismatch", terminal=True)
        return intent

    # -- refunds ---------------------------------------------------------------
    async def find_refund_by_ref(self, provider_intent_id: str, selia_ref: str) -> Optional[GatewayRefund]:
        resp, _, _ = await self.http.request(
            "GET", f"{self.base_url}/v1/refunds", params={"payment_intent": provider_intent_id},
            headers=self._auth())
        for obj in resp.json().get("data") or []:
            if (obj.get("metadata") or {}).get("selia_ref") == selia_ref:
                return GatewayRefund(str(obj["id"]), str(obj.get("status", "pending")),
                                     int(obj.get("amount", 0)), reconciled=True)
        return None

    async def create_refund(self, *, provider_intent_id: str, amount_minor: int, currency: str,
                            selia_ref: str, idempotency_key: str) -> GatewayRefund:
        amount_minor, _ = validate_money(amount_minor, currency)
        form = {"payment_intent": provider_intent_id, "amount": str(amount_minor), "metadata[selia_ref]": selia_ref}
        url = f"{self.base_url}/v1/refunds"
        try:
            resp, _, _ = await self.http.request(
                "POST", url, data=form, headers=self._auth(), idempotency_key=idempotency_key, retry_ambiguous=False)
        except ProviderError as exc:
            if exc.status == 409:  # the same idempotency key is still being processed: outcome unknown
                raise ProviderError(exc.reason, status=409, ambiguous=True) from exc
            if not exc.ambiguous:
                raise
            # The first attempt may have moved money: whatever fails from here on, the outcome stays ambiguous.
            try:
                found = await self.find_refund_by_ref(provider_intent_id, selia_ref)
                if found:
                    return self._checked_refund(found, amount_minor)
                resp, _, _ = await self.http.request(
                    "POST", url, data=form, headers=self._auth(), idempotency_key=idempotency_key,
                    retry_ambiguous=False)
            except ProviderError as later:
                raise ProviderError(later.reason, status=later.status, retry_after=later.retry_after,
                                    ambiguous=True) from later
        obj = resp.json()
        return self._checked_refund(
            GatewayRefund(str(obj["id"]), str(obj.get("status", "pending")), int(obj.get("amount", 0))), amount_minor)

    @staticmethod
    def _checked_refund(refund: GatewayRefund, amount_minor: int) -> GatewayRefund:
        if refund.amount_minor != amount_minor:
            # A refund exists at the provider for another amount: never treat it as "nothing was refunded".
            raise ProviderError("stripe: refund amount mismatch", ambiguous=True)
        return refund
