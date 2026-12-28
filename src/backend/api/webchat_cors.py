"""
CORS for the public web chat widget (C16, controls 16, 28 and 34), on its two routes only.

A widget runs on a customer's own site, so the browser needs a cross-origin answer. The global CORS list is
the wrong place for it: that list covers the whole API and allows credentials. Here the origin is echoed only
when it is on the allowlist of the active widget named in `?widget_id=`. The ID is in the URL because a
preflight has no body. Never `*`, never credentials; the global headers are removed from these two routes.

This decides what a browser may read, not who may write: the routes still check the widget, its origin and the
session token on every call. See docs/security/WEB_CHAT_SESSIONS.md.
"""
import logging
import time
from typing import Optional
from urllib.parse import parse_qs

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import Response

import src.backend.core.database as database
from src.backend.api.channels import WEBCHAT_WINDOW_S, _webchat_widget_allowed
from src.backend.core.rate_limit import RateLimitUnavailable, get_rate_limiter
from src.backend.core.refusal_audit import AccessRefused, refused_request_handler
from src.backend.core.webchat_tokens import TOKEN_HEADER

logger = logging.getLogger("SalesAI.WebChatCors")

WEBCHAT_CORS_PATHS = frozenset({"/api/v1/channels/webchat/session", "/api/v1/channels/webchat/send"})
ALLOWED_HEADERS = ("Content-Type", TOKEN_HEADER)
PREFLIGHT_MAX_AGE_S = 600
# Each lookup reads the database before the routes' own limits apply, so it has its own. Set above what those
# limits let one address do (30 sessions + 60 messages, each with a preflight): a visitor who reaches them can
# still read the 429.
CORS_LOOKUPS_PER_IP = 240
# Redis down: the routes answer 503 and the widget must be able to read it. Lookups go on, capped per process.
CORS_LOOKUPS_WITHOUT_REDIS = 60


class WebChatCorsMiddleware:
    """Must be the outermost middleware: the global CORSMiddleware answers every preflight it sees."""

    def __init__(self, app):
        self.app = app
        self._outage = (0.0, 0)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] not in WEBCHAT_CORS_PATHS:
            return await self.app(scope, receive, send)

        headers = Headers(scope=scope)
        origins = headers.getlist("origin")
        origin = origins[0] if len(origins) == 1 else ""
        if scope["method"] == "OPTIONS":
            allowed = self._acceptable_preflight(headers) and await self._allowed(scope, origin)
            if allowed:
                answer = Response(status_code=204)
                answer.headers["Access-Control-Allow-Methods"] = "POST"
                answer.headers["Access-Control-Allow-Headers"] = ", ".join(ALLOWED_HEADERS)
                answer.headers["Access-Control-Max-Age"] = str(PREFLIGHT_MAX_AGE_S)
            else:  # outside the exception handlers here, so the audited refusal (control 05) is called directly
                answer = await refused_request_handler(Request(scope), AccessRefused("ORIGIN_NOT_ALLOWED"))
            answer.headers["X-Content-Type-Options"] = "nosniff"
            self._mark(answer.headers, origin if allowed else None)
            return await answer(scope, receive, send)

        # Decided before the route runs, so that one request never holds two database connections.
        allowed = scope["method"] == "POST" and await self._allowed(scope, origin)

        async def send_marked(message):
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                for name in {k for k in response_headers.keys() if k.lower().startswith("access-control-")}:
                    del response_headers[name]
                self._mark(response_headers, origin if allowed else None)
            await send(message)

        await self.app(scope, receive, send_marked)

    @staticmethod
    def _mark(headers: MutableHeaders, origin: Optional[str]) -> None:
        headers.add_vary_header("Origin")
        if origin:
            headers["Access-Control-Allow-Origin"] = origin
            headers["Access-Control-Expose-Headers"] = "Retry-After"

    @staticmethod
    def _acceptable_preflight(headers: Headers) -> bool:
        asked = {h.strip().lower() for h in headers.get("access-control-request-headers", "").split(",") if h.strip()}
        return headers.get("access-control-request-method") == "POST" and asked <= {h.lower() for h in ALLOWED_HEADERS}

    async def _allowed(self, scope, origin: str) -> bool:
        ids = parse_qs(scope.get("query_string", b"").decode("latin-1")).get("widget_id", [])
        if not origin or len(ids) != 1 or len(ids[0]) > 255 or "\x00" in ids[0]:
            return False
        if not await self._within_budget(scope):
            return False
        # The lookup binds the widget's tenant; the request that follows must not inherit it.
        previous = database.current_tenant_id_ctx.set(None)
        try:
            async with database.AsyncSessionLocal() as session:
                owner = await database.resolve_channel_tenant(session, "WEB_CHAT", ids[0])
                return owner is not None and await _webchat_widget_allowed(session, owner[0], ids[0], origin)
        except Exception as exc:  # noqa: BLE001 - no answer from the database: no header
            logger.error(f"web chat origin lookup failed ({type(exc).__name__}); cross-origin access refused")
            return False
        finally:
            database.current_tenant_id_ctx.reset(previous)

    async def _within_budget(self, scope) -> bool:
        limiter = get_rate_limiter()
        address = scope["client"][0] if scope.get("client") else "unknown"
        try:
            return await limiter.hit(limiter.key("webchat-cors-ip", address), WEBCHAT_WINDOW_S) <= CORS_LOOKUPS_PER_IP
        except RateLimitUnavailable:
            start, count = self._outage
            now = time.monotonic()
            self._outage = (now, 1) if now - start >= WEBCHAT_WINDOW_S else (start, count + 1)
            return self._outage[1] <= CORS_LOOKUPS_WITHOUT_REDIS
