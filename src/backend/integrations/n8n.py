"""
n8n Restricted Peripheral Integration Gateway & Security Barrier.
Step 07: Durable Workflows, Notifications and Peripheral Integrations
(Controls 28, 31, 42-44, 57-59, 63-64; SAI-11; ADR-007, Invariant 7)
Enforces:
1. n8n service identity is strictly restricted to peripheral read-only notification and external sync roles.
2. Absolute prohibition on n8n mutating core commerce state: inventory, orders, prices, refunds, or approvals.
3. Cryptographic HMAC-SHA256 webhook dispatch with timestamp replay defense and idempotency.
"""
import hmac
import re
import time
import json
import hashlib
import logging
from typing import Dict, Any, Optional, Tuple
from fastapi import HTTPException, status

logger = logging.getLogger("integrations.n8n")


class N8NSecurityViolationError(HTTPException):
    """Raised when an n8n peripheral service identity attempts a prohibited commercial mutation."""
    def __init__(self, action: str):
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Invariant 7 Violation: n8n peripheral integration is prohibited from executing "
                f"commercial mutation '{action}'. Financial, inventory, pricing, and approval "
                f"authority is reserved exclusively for deterministic domain services (ADR-007, Invariant 7)."
            )
        )


class N8NIntegrationGateway:
    """Manages restricted outbound webhook dispatch and incoming signature verification for n8n."""

    PROHIBITED_ROLES = {"peripheral_integration", "n8n_integration", "n8n_service_account"}

    PROHIBITED_ACTIONS = {
        "quotes:approve",
        "refunds:approve",
        "invoices:credit_note",
        "quotes:reject",
        "orders:mark_paid",
        "orders:cancel",
        "payments:refund",
        "inventory:adjust",
        "inventory:commit",
        "prices:modify",
        "po:approve"
    }

    @classmethod
    def assert_action_permitted(cls, roles: list[str], permission_code: str):
        """
        Guards core commerce truth: Rejects n8n service identity if it attempts to execute financial/inventory mutations.
        (ADR-007, Invariant 7)
        """
        is_n8n = any(r in cls.PROHIBITED_ROLES for r in roles)
        if is_n8n and permission_code in cls.PROHIBITED_ACTIONS:
            raise N8NSecurityViolationError(permission_code)

    @classmethod
    def validate_peripheral_action(cls, role: str, action: str) -> bool:
        """Alias for single-role action permission check."""
        cls.assert_action_permitted([role], action)
        return True

    @classmethod
    def sign_payload(cls, secret_key: str, payload_bytes: bytes, timestamp: int) -> str:
        """Generates HMAC-SHA256 signature combining timestamp and payload."""
        message = f"v1:{timestamp}:".encode("utf-8") + payload_bytes
        return hmac.new(secret_key.encode("utf-8"), message, hashlib.sha256).hexdigest()

    @classmethod
    def generate_signature(cls, secret: str, payload_bytes: bytes, timestamp: int) -> str:
        """Alias for sign_payload."""
        return cls.sign_payload(secret, payload_bytes, timestamp)

    @classmethod
    def verify_webhook_signature(
        cls,
        secret_key: str,
        payload_bytes: bytes,
        signature: str,
        timestamp: int,
        tolerance_seconds: int = 300
    ) -> Tuple[bool, Optional[str]]:
        """Verifies signature freshness and cryptographic validity."""
        now = int(time.time())
        if abs(now - timestamp) > tolerance_seconds:
            return False, "Timestamp outside acceptable tolerance window (replay protection)"

        expected = cls.sign_payload(secret_key, payload_bytes, timestamp)
        if not hmac.compare_digest(expected, signature):
            return False, "Invalid cryptographic HMAC signature"

        return True, None

    @classmethod
    def verify_signature(
        cls,
        secret: str,
        payload_bytes: bytes,
        signature_header: str,
        timestamp_header: int,
        max_drift_seconds: int = 300
    ) -> bool:
        """Alias returning bool for verify_webhook_signature."""
        valid, _ = cls.verify_webhook_signature(
            secret_key=secret,
            payload_bytes=payload_bytes,
            signature=signature_header,
            timestamp=timestamp_header,
            tolerance_seconds=max_drift_seconds
        )
        return valid

    # Outbound events must be immutable facts ("order.paid"), never commands ("orders:mark_paid").
    _EVENT_TYPE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")

    @classmethod
    def assert_event_dispatchable(cls, event_type: str, payload: Dict[str, Any]) -> None:
        """
        Runs before any byte leaves Selia: a dispatch that names a prohibited commercial action
        (inventory, price, refund, approval, payment) as its type or as a requested action is
        refused with N8NSecurityViolationError, and only fact-shaped event types are accepted.
        """
        requested = str(payload.get("requested_action") or payload.get("action") or "")
        for candidate in (event_type, requested):
            if candidate in cls.PROHIBITED_ACTIONS:
                raise N8NSecurityViolationError(candidate)
        if not cls._EVENT_TYPE.match(event_type or ""):
            raise N8NSecurityViolationError(event_type or "<empty>")

    @classmethod
    async def dispatch_event_to_n8n(
        cls,
        webhook_url: Optional[str],
        secret_key: str,
        event_type: str,
        payload: Dict[str, Any],
        idempotency_key: str,
        *,
        cfg: Any = None,
        transport: Any = None,
        sleep: Any = None,
    ) -> Dict[str, Any]:
        """
        Dispatches an immutable domain event to the configured n8n webhook over HTTP (C13).
        Order of checks: denylist (no request is made for a prohibited action) -> channel mode
        -> destination policy (only the configured URL; SSRF policy) -> signed POST with timeout,
        bounded retries, circuit breaker and idempotency key. Returns a receipt; the payload and
        the signature are not echoed back.
        """
        from src.backend.core.config import settings as _settings
        from src.backend.integrations.providers.base import (
            HttpPolicy, ProviderError, ProviderMode, validate_provider_endpoint,
        )
        cfg = cfg or _settings
        cls.assert_event_dispatchable(event_type, payload)
        mode = cfg.n8n_provider_mode
        if mode == ProviderMode.DISABLED:
            raise ProviderError("n8n: dispatch disabled")
        configured = (cfg.n8n_webhook_url or "").strip()
        if not configured:
            raise ProviderError("n8n: webhook url not configured")
        if webhook_url and webhook_url.strip() != configured:
            # The destination is server configuration, never caller input (SSRF).
            raise ProviderError("n8n: destination differs from the configured webhook", terminal=True)
        timestamp = int(time.time())
        payload_bytes = json.dumps(payload, default=str, sort_keys=True).encode("utf-8")
        signature = cls.sign_payload(secret_key, payload_bytes, timestamp)
        if mode == ProviderMode.SIMULATOR:
            return {"dispatched": False, "simulated": True, "event_type": event_type,
                    "idempotency_key": idempotency_key}
        validate_provider_endpoint(configured, mode, development=cfg.is_development)
        headers = {
            "Content-Type": "application/json",
            "X-Sales-AI-Event": event_type,
            "X-Sales-AI-Timestamp": str(timestamp),
            "X-Sales-AI-Signature": signature,
        }
        api_key = cfg.n8n_api_key.get_secret_value() if hasattr(cfg.n8n_api_key, "get_secret_value") else ""
        if api_key:
            headers["X-N8N-API-KEY"] = api_key
        client = cls._client(cfg, transport, sleep)
        resp, attempts, latency = await client.request(
            "POST", configured, content=payload_bytes, headers=headers, idempotency_key=idempotency_key)
        logger.info(f"[n8n DISPATCH] event={event_type} status={resp.status_code} attempts={attempts}")
        return {"dispatched": True, "event_type": event_type, "idempotency_key": idempotency_key,
                "status_code": resp.status_code, "attempts": attempts, "latency_ms": round(latency, 2)}

    _clients: Dict[str, Any] = {}

    @classmethod
    def _client(cls, cfg: Any, transport: Any, sleep: Any):
        from src.backend.integrations.providers.base import HttpPolicy, ResilientHttpClient
        if transport is not None or sleep is not None:
            kw = {"transport": transport}
            if sleep is not None:
                kw["sleep"] = sleep
            return ResilientHttpClient("n8n", HttpPolicy.from_settings(cfg), **kw)
        # One breaker per process for the configured destination.
        client = cls._clients.get("default")
        if client is None:
            client = cls._clients["default"] = ResilientHttpClient("n8n", HttpPolicy.from_settings(cfg))
        return client
