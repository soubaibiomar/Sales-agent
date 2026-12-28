"""
C13 provider registry: builds one adapter per channel from settings and exposes
  * OutboxChannelDispatcher - what the PostgreSQL outbox worker calls for each claimed event;
  * SmsOtpDeliveryAdapter   - out-of-band caller OTP over the same SMS provider;
  * payment gateway          - for PaymentService.

Mode resolution (settings.<channel>_provider_mode):
  disabled  -> no adapter: dispatch raises ProviderDisabledError (the outbox retries, then
               dead-letters - the pre-C13 fail-closed behaviour)
  simulator -> labelled in-process fake (receipts are SIMULATED, never SENT)
  adapter / sandbox / live -> the real HTTP/SMTP client
The registry is rebuilt from settings; tests pass explicit transports / settings.
"""
from __future__ import annotations

import json
import logging
import uuid
from typing import Any, Dict, Optional

from src.backend.integrations.providers.base import (
    HttpPolicy, ProviderDisabledError, ProviderError, ProviderMode, ProviderReceipt,
)
from src.backend.integrations.providers.messaging import (
    MessageProvider, SimulatorMessageProvider, SmtpEmailProvider, TwilioSmsProvider, WhatsAppCloudProvider,
)
from src.backend.integrations.providers.payments import (
    PaymentGateway, SimulatorPaymentGateway, StripeShapedPaymentGateway,
)

logger = logging.getLogger("providers.registry")

_CHANNEL_SETTING = {"WHATSAPP": "whatsapp", "SMS": "sms", "EMAIL": "email"}


def _secret(value: Any) -> str:
    return value.get_secret_value() if hasattr(value, "get_secret_value") else str(value or "")


class ProviderRegistry:
    def __init__(self, cfg: Any, *, transports: Optional[Dict[str, Any]] = None, sleep=None):
        self.cfg = cfg
        self.policy = HttpPolicy.from_settings(cfg)
        self._transports = transports or {}
        self._sleep = sleep
        self.messaging: Dict[str, MessageProvider] = {}
        self.payment: PaymentGateway = PaymentGateway()
        self._build()

    def _kw(self, name: str) -> Dict[str, Any]:
        kw: Dict[str, Any] = {"transport": self._transports.get(name)}
        if self._sleep is not None:
            kw["sleep"] = self._sleep
        return kw

    def _build(self) -> None:
        c, dev = self.cfg, self.cfg.is_development
        # payments
        pm = c.payment_provider_mode
        if pm == ProviderMode.SIMULATOR:
            self.payment = SimulatorPaymentGateway()
        elif pm in ProviderMode.NETWORKED:
            self.payment = StripeShapedPaymentGateway(
                base_url=c.payment_api_base_url, api_key=_secret(c.payment_api_key), mode=pm,
                policy=self.policy, development=dev, **self._kw("payment"))
        # messaging
        wm = c.whatsapp_provider_mode
        if wm == ProviderMode.SIMULATOR:
            self.messaging["WHATSAPP"] = SimulatorMessageProvider("WHATSAPP")
        elif wm in ProviderMode.NETWORKED:
            self.messaging["WHATSAPP"] = WhatsAppCloudProvider(
                base_url=c.whatsapp_api_base_url, api_version=c.whatsapp_api_version,
                phone_number_id=c.whatsapp_phone_number_id, token=_secret(c.whatsapp_api_token), mode=wm,
                policy=self.policy, development=dev, **self._kw("whatsapp"))
        sm = c.sms_provider_mode
        if sm == ProviderMode.SIMULATOR:
            self.messaging["SMS"] = SimulatorMessageProvider("SMS")
        elif sm in ProviderMode.NETWORKED:
            self.messaging["SMS"] = TwilioSmsProvider(
                base_url=c.sms_api_base_url, account_sid=c.twilio_account_sid,
                auth_token=_secret(c.twilio_auth_token), from_number=c.sms_from_number,
                status_callback_base=c.public_webhook_base_url, mode=sm, policy=self.policy,
                development=dev, **self._kw("sms"))
        em = c.email_provider_mode
        if em == ProviderMode.SIMULATOR:
            self.messaging["EMAIL"] = SimulatorMessageProvider("EMAIL")
        elif em in ProviderMode.NETWORKED:
            self.messaging["EMAIL"] = SmtpEmailProvider(
                host=c.smtp_host, port=c.smtp_port, username=c.smtp_username,
                password=_secret(c.smtp_password), security=c.smtp_security,
                from_address=c.smtp_from_address, timeout=c.provider_read_timeout_seconds, mode=em,
                development=dev, breaker_threshold=c.provider_breaker_threshold,
                breaker_cooldown=c.provider_breaker_cooldown_seconds)

    def provider_for(self, channel: str) -> MessageProvider:
        provider = self.messaging.get((channel or "").upper())
        if provider is None:
            raise ProviderDisabledError(f"No outbound provider enabled for channel {(channel or '?').upper()}")
        return provider

    def describe(self) -> Dict[str, str]:
        """Mode per channel, for health/evidence (never credentials)."""
        c = self.cfg
        return {ch: getattr(c, f"{ch}_provider_mode") for ch in ("payment", "whatsapp", "sms", "email", "n8n")}


class OutboxChannelDispatcher:
    """
    Called by OutboxService.dispatch_pending_events for each leased event (no DB transaction held).
    Returns a ProviderReceipt or raises ProviderError (retryable / terminal / retry_after).
    IN_APP notifications are stored rows already; they need no external provider.
    """

    def __init__(self, registry: ProviderRegistry):
        self.registry = registry

    async def __call__(self, event) -> ProviderReceipt:
        channel = (event.channel_type or "").upper()
        try:
            payload = json.loads(event.payload_json or "{}")
        except ValueError:
            raise ProviderError("outbox payload is not valid JSON", terminal=True) from None
        if channel == "IN_APP":
            return ProviderReceipt(provider="in_app", channel="IN_APP", mode="internal",
                                   provider_message_id=f"inapp_{event.id}", provider_status="stored")
        provider = self.registry.provider_for(channel)
        metadata = dict(payload.get("provider_metadata") or {})
        metadata["tenant_id"] = event.tenant_id
        return await provider.send(
            recipient=event.recipient_identifier,
            content=str(payload.get("content") or payload.get("text") or ""),
            subject=payload.get("subject"),
            idempotency_key=f"outbox-{event.id}",
            metadata=metadata,
        )


class SmsOtpDeliveryAdapter:
    """
    voice/otp_delivery.OtpDeliveryAdapter over the SMS provider. SECURITY class: never subject to
    marketing opt-outs, quiet hours or frequency caps. The code goes to the provider only; it is
    never logged, stored in a notification log, or returned.
    """

    def __init__(self, provider: MessageProvider):
        self.provider = provider

    async def deliver(self, tenant_id: str, recipient: str, code: str, session_id: str) -> None:
        receipt = await self.provider.send(
            recipient=recipient,
            content=f"Selia: votre code de verification est {code}. Il expire dans 5 minutes.",
            idempotency_key=f"otp-{session_id}-{uuid.uuid4().hex}",  # one key per issued code
            metadata={"tenant_id": tenant_id, "message_class": "SECURITY"},
        )
        if receipt.simulated:
            raise ProviderDisabledError("sms: simulator cannot deliver a real verification code")
        logger.info(f"[OTP] delivered via {receipt.provider} status={receipt.provider_status}")


_registry: Optional[ProviderRegistry] = None


def get_provider_registry() -> ProviderRegistry:
    global _registry
    if _registry is None:
        from src.backend.core.config import settings
        _registry = ProviderRegistry(settings)
    return _registry


def set_provider_registry(registry: Optional[ProviderRegistry]) -> None:
    global _registry
    _registry = registry


def register_configured_otp_delivery() -> bool:
    """Registers SMS OTP delivery when an SMS provider is enabled (non-simulator); else keeps fail-closed."""
    from src.backend.voice.otp_delivery import register_otp_delivery_adapter
    provider = get_provider_registry().messaging.get("SMS")
    if provider is None or provider.mode == ProviderMode.SIMULATOR:
        register_otp_delivery_adapter(None)
        return False
    register_otp_delivery_adapter(SmsOtpDeliveryAdapter(provider))
    return True
