"""
Channel Delivery Adapters for Notifications.
Step 07: Durable Workflows, Notifications and Peripheral Integrations
(Controls 28, 31, 42-44, 57-59, 63-64; SAI-11; ADR-007)

C13: these used to be log-only "simulated" senders that reported success for everything. They
now delegate to the configured provider (integrations/providers/registry.py) and return its
ProviderReceipt; a disabled channel raises ProviderDisabledError (fail closed). The PostgreSQL
outbox remains the normal path - this map is for direct, synchronous callers.
"""
from typing import Dict, Any, Optional
import logging
import uuid

from src.backend.integrations.providers.base import ProviderReceipt

logger = logging.getLogger("notifications.channels")


class BaseNotificationChannel:
    """Delivery through the configured provider for one channel."""
    channel = ""

    async def deliver(
        self,
        recipient: str,
        content: str,
        subject: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None
    ) -> ProviderReceipt:
        from src.backend.integrations.providers.registry import get_provider_registry
        provider = get_provider_registry().provider_for(self.channel)
        return await provider.send(
            recipient=recipient, content=content, subject=subject,
            idempotency_key=str((metadata or {}).get("idempotency_key") or uuid.uuid4()),
            metadata=metadata or {},
        )


class EmailNotificationChannel(BaseNotificationChannel):
    channel = "EMAIL"


class WhatsAppNotificationChannel(BaseNotificationChannel):
    channel = "WHATSAPP"


class SmsNotificationChannel(BaseNotificationChannel):
    channel = "SMS"


class InAppNotificationChannel(BaseNotificationChannel):
    """In-app alerts are stored rows; no external provider is involved."""
    channel = "IN_APP"

    async def deliver(self, recipient, content, subject=None, metadata=None) -> ProviderReceipt:
        return ProviderReceipt(provider="in_app", channel="IN_APP", mode="internal",
                               provider_message_id=f"inapp_{uuid.uuid4().hex}", provider_status="stored")


NOTIFICATION_CHANNELS: Dict[str, BaseNotificationChannel] = {
    "EMAIL": EmailNotificationChannel(),
    "WHATSAPP": WhatsAppNotificationChannel(),
    "SMS": SmsNotificationChannel(),
    "IN_APP": InAppNotificationChannel()
}
