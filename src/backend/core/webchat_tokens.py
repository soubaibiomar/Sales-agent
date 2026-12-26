"""
Signed web chat session tokens (controls 16, 28 and 34).

A visitor of a tenant's website has no user account, and anything placed in a public page (a
tenant ID, a widget ID, a shared token) is not a secret. So the server issues the credential:
`POST /channels/webchat/session` resolves the tenant from a registered widget, checks the page's
Origin against that widget's allowlist and returns this short-lived token. It binds the tenant,
the widget, a server-made session ID, the origin and an expiry with HMAC-SHA256.
Same pattern as `voice/session_tokens.py`; see docs/security/WEB_CHAT_SESSIONS.md.
"""
import base64
import hashlib
import hmac
import json
import time
import uuid
from dataclasses import asdict, dataclass
from typing import Optional

from src.backend.core.config import settings

TOKEN_VERSION = "webchat-v1"
TOKEN_HEADER = "X-WebChat-Session-Token"
# A session can be renewed while its token is valid, but never beyond this age.
MAX_SESSION_AGE_S = 24 * 3600


class WebChatTokenError(Exception):
    """Missing, malformed, forged or expired web chat session token."""


@dataclass(frozen=True)
class WebChatClaims:
    tenant_id: str
    widget_id: str
    session_id: str
    origin: str
    started_at: int
    expires_at: int


def _sign(payload_b64: str, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), f"{TOKEN_VERSION}.{payload_b64}".encode("utf-8"), hashlib.sha256).hexdigest()


def new_webchat_claims(tenant_id: str, widget_id: str, origin: str,
                       renew: Optional[WebChatClaims] = None) -> WebChatClaims:
    """Claims of a new session, or of the same session when `renew` belongs to this widget and origin."""
    now = int(time.time())
    same = renew is not None and (renew.tenant_id, renew.widget_id, renew.origin) == (tenant_id, widget_id, origin)
    started_at = renew.started_at if same else now
    return WebChatClaims(
        tenant_id=tenant_id, widget_id=widget_id, origin=origin,
        session_id=renew.session_id if same else uuid.uuid4().hex, started_at=started_at,
        expires_at=min(now + settings.webchat_session_ttl_seconds, started_at + MAX_SESSION_AGE_S))


def sign_webchat_token(claims: WebChatClaims, secret: Optional[str] = None) -> str:
    raw = json.dumps(asdict(claims), separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{TOKEN_VERSION}.{payload_b64}.{_sign(payload_b64, secret or settings.webchat_shared_token)}"


def verify_webchat_token(token: Optional[str], secret: Optional[str] = None) -> WebChatClaims:
    if not token:
        raise WebChatTokenError("Missing web chat session token.")
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != TOKEN_VERSION:
        raise WebChatTokenError("Malformed web chat session token.")
    expected = _sign(parts[1], secret or settings.webchat_shared_token)
    if not hmac.compare_digest(expected.encode("utf-8"), parts[2].encode("utf-8")):
        raise WebChatTokenError("Invalid web chat session token signature.")
    try:
        claims = WebChatClaims(**json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4))))
        expired = claims.expires_at <= int(time.time())
    except Exception as exc:  # noqa: BLE001 - any decoding problem is a rejection
        raise WebChatTokenError("Malformed web chat session token.") from exc
    if expired:
        raise WebChatTokenError("Web chat session token has expired.")
    return claims
