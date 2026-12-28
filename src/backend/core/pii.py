"""
PII minimisation for records that can never be rewritten (C14).

audit_logs is hash-chained and refuses UPDATE/DELETE (migration 014), so a phone number or e-mail written there
could never be erased for a data-subject request (Law 09-08 / GDPR art. 17). Such records carry instead:
  * a masked display form ("***1234", "a***@client.ma") that is enough for an operator to recognise the case;
  * a keyed HMAC-SHA256 digest, scoped to the tenant, so the same recipient can still be correlated and
    de-duplicated inside one tenant. The key is derived from INTEGRATION_SECRET_KEY with a fixed label (domain
    separation), so it is never the raw secret and digests of one tenant cannot be matched in another.
Once the cleartext is erased from the mutable tables, the digest alone does not reveal the recipient.
"""
from __future__ import annotations

import hashlib
import hmac
import re

_LABEL = b"selia-pii-recipient:v1"
_EMAIL = re.compile(r"^\s*([^@\s]+)@([^@\s]+)\s*$")


def _key() -> bytes:
    from src.backend.core.config import settings
    return hmac.new(settings.integration_secret_key.encode("utf-8"), _LABEL, hashlib.sha256).digest()


def normalize_recipient(value: str) -> str:
    v = (value or "").strip()
    if _EMAIL.match(v):
        return v.lower()
    digits = re.sub(r"[^\d+]", "", v)
    return digits or v.lower()


def recipient_hmac(tenant_id: str, value: str) -> str:
    msg = f"{tenant_id}\x1f{normalize_recipient(value)}".encode("utf-8")
    return hmac.new(_key(), msg, hashlib.sha256).hexdigest()


def mask_recipient(value: str) -> str:
    v = (value or "").strip()
    if not v:
        return ""
    m = _EMAIL.match(v)
    if m:
        local, domain = m.groups()
        return f"{local[0]}***@{domain.lower()}"
    digits = re.sub(r"\D", "", v)
    if len(digits) >= 6:
        return f"***{digits[-4:]}"
    return "***"


def recipient_reference(tenant_id: str, value: str) -> dict:
    """The only recipient fields allowed in an immutable record."""
    return {"recipient_masked": mask_recipient(value), "recipient_hmac": recipient_hmac(tenant_id, value)}
