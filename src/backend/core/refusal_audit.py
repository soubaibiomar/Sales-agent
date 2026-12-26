"""
Audit trail of refused requests (control 05).

Every 403 passes through `refused_request_handler`, the application's HTTPException handler, so a
new route is covered without doing anything. The refusal goes to the append-only, hash-chained
`audit_logs` table of the tenant proved by the caller's token.

What is stored: reason code, route template, method, permission asked for, roles and user id.
Path values and a claimed tenant id are stored as keyed digests, the address is truncated. The raw
path, query string, body, headers, token and e-mail are never stored: an audit row cannot be erased.

Limits, so that a flood of refusals cannot flood PostgreSQL:
  * per user, route and reason: MAX_PER_KEY rows a minute, and MAX_PER_ACTOR a minute over all
    routes. The first refusal over a limit writes one last row marked `throttled`; the next row
    after the pause carries the number left out;
  * at most MAX_CONCURRENT writes at once, each cut off after WRITE_TIMEOUT_S.
Counters are per process: with N API workers the caps are N times higher.

A failure to write never changes the 403. It is logged at ERROR and counted in
salesai_authz_refusals_total{outcome="failed"}. A 403 without a proven identity (webhook, login)
has no tenant to file it under, so it is only logged and counted.
"""
import asyncio
import hashlib
import hmac
import ipaddress
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

from fastapi import HTTPException, Request, status
from fastapi.exception_handlers import http_exception_handler
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.backend.core.operations import AUTHZ_REFUSALS, CROSS_TENANT_REASONS, CROSS_TENANT_REFUSALS

logger = logging.getLogger("SalesAI.Authz")

EVENT_TYPE = "AUTHZ_REFUSED"
WINDOW_S = 60.0
MAX_PER_KEY = 5
MAX_PER_ACTOR = 30
MAX_TRACKED = 10_000
MAX_CONCURRENT = 4
WRITE_TIMEOUT_S = 2.0


class AccessRefused(HTTPException):
    """A 403 with a reason code for the audit log. The response body stays generic."""

    def __init__(self, reason: str, error: str = "Access denied.", *, correlation_id: Optional[str] = None,
                 permission: Optional[str] = None, claimed_tenant: Optional[str] = None, **extra: Any):
        super().__init__(status_code=status.HTTP_403_FORBIDDEN,
                         detail={"error": error, "correlation_id": correlation_id, **extra})
        self.reason, self.permission, self.claimed_tenant = reason, permission, claimed_tenant


@dataclass(frozen=True)
class Principal:
    """Who is asking, taken from the signature-checked token. `session_factory` is the one that
    verified the identity, so the refusal is written to the same database."""
    tenant_id: str
    user_id: str
    roles: Tuple[str, ...]
    session_factory: Callable


def reference(tenant_id: str, value: str) -> str:
    """Keyed digest: lets an auditor match repeated attempts without storing the value."""
    from src.backend.core.config import settings
    key = hmac.new(settings.integration_secret_key.encode(), b"selia-refusal-reference:v1", hashlib.sha256).digest()
    return hmac.new(key, f"{tenant_id}\x1f{value}".encode(), hashlib.sha256).hexdigest()[:32]


def truncate_ip(value: Optional[str]) -> Optional[str]:
    try:
        ip = ipaddress.ip_address(value or "")
    except ValueError:
        return None
    return str(ipaddress.ip_network(f"{ip}/{24 if ip.version == 4 else 48}", strict=False))


class RefusalThrottle:
    """Fixed windows per key. `admit` returns None to skip the row, or the fields to add to it."""

    def __init__(self):
        self._windows: Dict[tuple, list] = {}  # key -> [window start, seen, left out]

    def _window(self, key: tuple, now: float) -> Tuple[list, int]:
        w = self._windows.pop(key, None)
        left_out = 0
        if w is None or now - w[0] >= WINDOW_S:
            left_out = w[2] if w else 0
            w = [now, 0, 0]
        self._windows[key] = w  # reinserted last: the dict stays ordered by last use
        while len(self._windows) > MAX_TRACKED:
            self._windows.pop(next(iter(self._windows)))
        return w, left_out

    def admit(self, actor: tuple, what: tuple, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        now = time.monotonic() if now is None else now
        extra: Dict[str, Any] = {}
        # The narrow limit comes first and stops there: hammering one route must not use up the user's
        # overall budget and so hide a refusal on another route.
        for key, limit in ((actor + what, MAX_PER_KEY), (actor, MAX_PER_ACTOR)):
            w, left_out = self._window(key, now)
            if left_out:
                extra["left_out_before"] = max(left_out, extra.get("left_out_before", 0))
            w[1] += 1
            if w[1] > limit + 1:
                w[2] += 1
                return None
            if w[1] == limit + 1:
                extra["throttled"] = True
        return extra


_throttle = RefusalThrottle()
_slots: Tuple[Optional[asyncio.AbstractEventLoop], Optional[asyncio.Semaphore]] = (None, None)


def reset_for_tests() -> None:
    global _throttle, _slots
    _throttle, _slots = RefusalThrottle(), (None, None)


def _write_slots() -> asyncio.Semaphore:
    global _slots
    loop = asyncio.get_running_loop()
    if _slots[0] is not loop:
        _slots = (loop, asyncio.Semaphore(MAX_CONCURRENT))
    return _slots[1]


def _correlation_uuid(request: Request, exc: StarletteHTTPException) -> Optional[str]:
    """The correlation id may be a client header with any text in it: keep it only if it is a UUID."""
    cid = (exc.detail.get("correlation_id") if isinstance(exc.detail, dict) else None) or request.headers.get("X-Correlation-ID")
    try:
        return str(uuid.UUID(str(cid)))
    except ValueError:
        return None


async def _insert(who: Principal, row: Dict[str, Any]) -> None:
    from src.backend.models.entities import AuditEvent
    async with _write_slots():
        async with who.session_factory() as session:
            if session.bind.dialect.name == "postgresql":
                # The chain trigger takes a per-tenant lock: never wait on it longer than the request may.
                await session.execute(text(
                    "SELECT set_config('app.current_tenant_id', :t, true), set_config('lock_timeout', :ms, true), "
                    "set_config('statement_timeout', :ms, true)"), {"t": who.tenant_id, "ms": f"{int(WRITE_TIMEOUT_S * 1000)}ms"})
            session.add(AuditEvent(**row))
            await session.commit()


async def record_refusal(request: Request, exc: StarletteHTTPException) -> str:
    """Writes one refused request to audit_logs. Returns the outcome and never raises."""
    reason, route, outcome = getattr(exc, "reason", "POLICY_DENIED"), "unmatched", "failed"
    if reason in CROSS_TENANT_REASONS:  # counted here, before the throttle: an attack is what gets throttled
        CROSS_TENANT_REFUSALS.labels(reason).inc()
    try:
        route = getattr(request.scope.get("route"), "path", None) or route
        who: Optional[Principal] = getattr(request.state, "principal", None)
        if who is None:
            outcome = "unattributed"
            logger.warning("Request refused without a proven identity: reason=%s method=%s route=%s", reason, request.method, route)
            return outcome
        extra = _throttle.admit((who.tenant_id, who.user_id), (request.method, route, reason))
        if extra is None:
            outcome = "throttled"
            return outcome
        payload: Dict[str, Any] = {"reason": reason, "method": request.method, "route": route,
                                   "roles": [str(r)[:50] for r in who.roles[:10]], **extra}
        if getattr(exc, "permission", None):
            payload["permission"] = exc.permission
        if getattr(exc, "claimed_tenant", None):
            payload["claimed_tenant_ref"] = reference(who.tenant_id, exc.claimed_tenant)
        if request.path_params:
            payload["path_refs"] = {k: reference(who.tenant_id, str(v)) for k, v in request.path_params.items()}
        cid = _correlation_uuid(request, exc)
        if cid:
            payload["correlation_id"] = cid
        await asyncio.wait_for(_insert(who, dict(
            tenant_id=who.tenant_id, actor_id=who.user_id, event_type=EVENT_TYPE, resource_type="HTTP_ROUTE",
            resource_id=route[:255], action=reason[:50], status="DENIED", payload=payload,
            ip_address=truncate_ip(request.client.host if request.client else None))), WRITE_TIMEOUT_S)
        outcome = "recorded"
    except Exception as err:  # noqa: BLE001 - the refusal must stand even when it cannot be recorded
        # Type only: a database error message can quote the row it was given.
        logger.error("Refused request not written to audit_logs (%s): reason=%s method=%s route=%s",
                     type(err).__name__, reason, request.method, route)
    finally:
        AUTHZ_REFUSALS.labels(outcome).inc()
    return outcome


async def refused_request_handler(request: Request, exc: StarletteHTTPException):
    if exc.status_code == status.HTTP_403_FORBIDDEN:
        await record_refusal(request, exc)
    return await http_exception_handler(request, exc)


def install_refusal_audit(app) -> None:
    app.add_exception_handler(StarletteHTTPException, refused_request_handler)


__all__: Sequence[str] = ("AccessRefused", "Principal", "install_refusal_audit", "record_refusal", "reference", "truncate_ip")
