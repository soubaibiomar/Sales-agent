"""
C13 inbound webhook authentication helpers (shared by the email relay, SMS and dedup paths).

* Signed relay (email inbound + email delivery events): the same scheme as payment and n8n
  webhooks - HMAC-SHA256 over "<unix-ts>.<raw body>", hex, compared in constant time, with the
  timestamp inside the signed message and a bounded tolerance window (replay protection).
      X-Selia-Timestamp: 1734600000
      X-Selia-Signature: sha256=<hex>
* Twilio-style SMS status callbacks: base64(HMAC-SHA1(auth_token, full_url + sorted k+v of the
  form fields)), header X-Twilio-Signature. This is the provider's published scheme; it has no
  timestamp, so replays are stopped by deterministic dedup + monotonic status transitions.
* Deterministic dedup keys: SHA-256 of the raw body (never Python's per-process salted hash()).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import time
from typing import Mapping, Optional, Tuple

RELAY_SIGNATURE_HEADER = "X-Selia-Signature"
RELAY_TIMESTAMP_HEADER = "X-Selia-Timestamp"


def body_digest(raw_body: bytes) -> str:
    """Stable across processes, restarts and workers (unlike hash())."""
    return hashlib.sha256(raw_body or b"").hexdigest()


def _header(headers: Mapping[str, str], name: str) -> Optional[str]:
    lower = name.lower()
    for k, v in headers.items():
        if k.lower() == lower:
            return v
    return None


def sign_relay(secret: str, raw_body: bytes, timestamp: int) -> str:
    msg = f"{int(timestamp)}.".encode("utf-8") + (raw_body or b"")
    return "sha256=" + hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def verify_relay_signature(headers: Mapping[str, str], raw_body: bytes, secret: str,
                           tolerance_seconds: int = 300, now: Optional[float] = None) -> Tuple[bool, str]:
    """Returns (ok, reason). Fails closed on a missing secret, header, timestamp or stale window."""
    if not secret:
        return False, "no_secret_configured"
    sig = _header(headers, RELAY_SIGNATURE_HEADER)
    ts_raw = _header(headers, RELAY_TIMESTAMP_HEADER)
    if not sig or not ts_raw:
        return False, "missing_signature_or_timestamp"
    if not ts_raw.strip().isdigit():
        return False, "malformed_timestamp"
    ts = int(ts_raw.strip())
    current = int(now if now is not None else time.time())
    if abs(current - ts) > tolerance_seconds:
        return False, "timestamp_outside_tolerance"
    expected = sign_relay(secret, raw_body, ts)
    if not hmac.compare_digest(expected.encode("utf-8"), sig.strip().encode("utf-8")):
        return False, "signature_mismatch"
    return True, "ok"


def twilio_signature(auth_token: str, url: str, params: Mapping[str, str]) -> str:
    data = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    digest = hmac.new(auth_token.encode("utf-8"), data.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def verify_twilio_signature(headers: Mapping[str, str], url: str, params: Mapping[str, str],
                            auth_token: str) -> bool:
    if not auth_token:
        return False
    sig = _header(headers, "X-Twilio-Signature")
    if not sig:
        return False
    expected = twilio_signature(auth_token, url, params)
    return hmac.compare_digest(expected.encode("ascii"), sig.strip().encode("ascii", "ignore"))
