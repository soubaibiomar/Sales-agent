r"""
C13 truthful notification lifecycle.

    QUEUED -> PROCESSING -> SENT -> DELIVERED -> READ
                    \          \-> FAILED / BOUNCED (provider callback)
                     \-> FAILED (dead-lettered by the outbox)

* QUEUED is written when the orchestrator enqueues the outbox event - nothing is claimed as sent.
* PROCESSING / SENT / QUEUED-for-retry / FAILED are written by the outbox worker, which owns them.
* DELIVERED / READ / BOUNCED (and provider FAILED) come only from a verified provider callback.
  Callbacks are applied monotonically: a late or replayed "sent" never downgrades "delivered" or
  "read", and nothing ever moves a log that ended as SIMULATED, CANCELLED or SUPPRESSED.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

QUEUED = "QUEUED"
PROCESSING = "PROCESSING"
SENT = "SENT"
DELIVERED = "DELIVERED"
READ = "READ"
FAILED = "FAILED"
BOUNCED = "BOUNCED"
SIMULATED = "SIMULATED"  # accepted by the in-process simulator: nothing left the platform
CANCELLED = "CANCELLED"

_RANK = {QUEUED: 10, PROCESSING: 20, SENT: 30, FAILED: 35, BOUNCED: 36, DELIVERED: 40, READ: 50}
_FROZEN = {SIMULATED, CANCELLED, "SUPPRESSED"}

# Provider vocabularies -> platform status
_PROVIDER_STATUS = {
    # WhatsApp Cloud API statuses[].status
    "sent": SENT, "delivered": DELIVERED, "read": READ, "failed": FAILED,
    # Twilio MessageStatus
    "queued": None, "accepted": None, "sending": None, "scheduled": None,
    "undelivered": FAILED,
    # email delivery events
    "bounced": BOUNCED, "bounce": BOUNCED, "complained": BOUNCED, "dropped": FAILED, "deferred": None,
}


def map_provider_status(raw: Optional[str]) -> Optional[str]:
    """Maps a provider status word to a platform status (None = informational, no transition)."""
    return _PROVIDER_STATUS.get((raw or "").strip().lower())


def apply_provider_status(log, new_status: Optional[str], at: Optional[datetime] = None,
                          error_reason: Optional[str] = None) -> bool:
    """Monotonic transition of a NotificationLog from a verified provider callback. Returns True if changed."""
    if not new_status or log.status in _FROZEN:
        return False
    current = _RANK.get(log.status, 0)
    target = _RANK.get(new_status)
    if target is None or target <= current:
        return False
    when = at or datetime.now(timezone.utc)
    log.status = new_status
    log.provider_status = new_status.lower()
    if new_status == DELIVERED:
        log.delivered_at = when
    elif new_status == READ:
        log.read_at = when
        if log.delivered_at is None:
            log.delivered_at = when
    elif new_status in (FAILED, BOUNCED):
        log.failed_at = when
        if error_reason:
            log.error_reason = error_reason[:500]
    elif new_status == SENT and log.sent_at is None:
        log.sent_at = when
    return True
