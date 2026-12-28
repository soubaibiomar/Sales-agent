"""
C13 provider status callbacks -> notification lifecycle.

Called by the signed webhook routes (WhatsApp statuses, SMS status callbacks, email delivery
events) after the signature check and raw-event persistence. Each update is applied
monotonically (notifications/lifecycle.py), so replays and out-of-order deliveries are harmless.
Email complaints and hard bounces also record a MARKETING suppression for the address.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Iterable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.models.entities import NotificationLog
from src.backend.notifications import lifecycle


async def apply_status_updates(session: AsyncSession, tenant_id: str,
                               updates: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    """
    updates: {"provider_message_id", "status" (platform status), "at" (datetime|None), "reason"}.
    The session must already be bound to tenant_id (RLS); the tenant filter is repeated anyway.
    """
    counts = {"applied": 0, "ignored": 0, "unknown_message": 0}
    for u in updates:
        pmid = str(u.get("provider_message_id") or "")
        status: Optional[str] = u.get("status")
        if not pmid or not status:
            counts["ignored"] += 1
            continue
        log = (await session.execute(select(NotificationLog).where(
            NotificationLog.tenant_id == tenant_id,
            NotificationLog.provider_message_id == pmid,
        ).with_for_update())).scalars().first()
        if log is None:
            counts["unknown_message"] += 1
            continue
        if lifecycle.apply_provider_status(log, status, u.get("at"), u.get("reason")):
            counts["applied"] += 1
        else:
            counts["ignored"] += 1
    await session.flush()
    return counts


def epoch_to_dt(value: Any) -> Optional[datetime]:
    try:
        return datetime.fromtimestamp(int(str(value)), tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None
