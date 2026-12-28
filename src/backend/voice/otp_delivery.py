"""
Out-of-band OTP delivery for customer voice verification (inspection finding F-05).

Verification codes must reach the customer through a channel the attacker does not
control (SMS to the number on file). The default adapter refuses to deliver, so
verification fails closed instead of falling back to a static code. C13: at API startup
`integrations.providers.registry.register_configured_otp_delivery()` registers
`SmsOtpDeliveryAdapter` when an SMS provider is enabled in adapter/sandbox/live mode (never
the simulator: a simulated SMS cannot carry a real code). OTPs are SECURITY class: never
subject to marketing opt-outs, quiet hours or frequency caps.
"""
from typing import Optional, Protocol


class OtpDeliveryUnavailableError(Exception):
    """Raised when no OTP delivery provider is configured."""


class OtpDeliveryAdapter(Protocol):
    async def deliver(self, tenant_id: str, recipient: str, code: str, session_id: str) -> None: ...


class UnconfiguredOtpDelivery:
    async def deliver(self, tenant_id: str, recipient: str, code: str, session_id: str) -> None:
        raise OtpDeliveryUnavailableError(
            "No OTP delivery provider (SMS/WhatsApp) is configured; caller verification is unavailable."
        )


_adapter: OtpDeliveryAdapter = UnconfiguredOtpDelivery()


def register_otp_delivery_adapter(adapter: Optional[OtpDeliveryAdapter]) -> None:
    """Registers the process-wide OTP delivery adapter (None restores the fail-closed default)."""
    global _adapter
    _adapter = adapter or UnconfiguredOtpDelivery()


def get_otp_delivery_adapter() -> OtpDeliveryAdapter:
    return _adapter
