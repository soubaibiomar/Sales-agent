"""
Shared rate limits (inspection finding F-29, group C follow-up).

Counters live in Redis so every API worker and process enforces the same limit (the former
limiters were per-process dictionaries: N workers multiplied every limit by N). Redis stays
ephemeral, as AGENTS.md requires: losing it only resets counters.

Keys are namespaced by environment, scope and tenant, and the identifier (caller number,
client IP, e-mail) is stored only as a truncated SHA-256: no phone number or address is
written to Redis.

Redis failure policy (explicit, never a silent fail-open; docs/security/RATE_LIMIT_POLICY.md):
  fail_closed   (default outside development) every limiter call raises
                RateLimitUnavailable. Authentication endpoints answer 503 + Retry-After and
                inbound calls are refused as busy until Redis is reachable again. Already
                issued access tokens keep working; nothing is admitted unmetered.
  local_strict  per-process counters where each process enforces floor(limit / P) (P =
                RATE_LIMIT_LOCAL_PROCESSES, all replicas x workers, minimum 1 per process),
                so the sum over every process stays within the configured limit.
Every degraded decision is logged at ERROR (once per outage) and counted in
`degraded_events` for the readiness endpoint and metrics.
"""
import asyncio
import hashlib
import json
import logging
import time
from typing import Dict, Optional, Tuple

logger = logging.getLogger("SalesAI.RateLimit")

# INCR the window counter; the first hit sets its expiry. Returns the new count.
_HIT = """
local c = redis.call('INCR', KEYS[1])
if c == 1 or redis.call('TTL', KEYS[1]) < 0 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
return c
"""
# Take a concurrency slot unless the limit is reached; the TTL frees slots of crashed holders.
_ACQUIRE = """
local c = redis.call('INCR', KEYS[1])
redis.call('EXPIRE', KEYS[1], ARGV[2])
if c > tonumber(ARGV[1]) then redis.call('DECR', KEYS[1]) return 0 end
return c
"""
_RELEASE = """
local c = redis.call('DECR', KEYS[1])
if c <= 0 then redis.call('DEL', KEYS[1]) end
return c
"""

# Take or renew one named lease unless the limit is reached. Each lease expires by itself, so the leases of a
# crashed process end soon, even while new ones keep arriving (a plain counter would keep them alive).
_LEASE = """
local now = tonumber(redis.call('TIME')[1])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now)
if not redis.call('ZSCORE', KEYS[1], ARGV[1]) and redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[2]) then return 0 end
redis.call('ZADD', KEYS[1], now + tonumber(ARGV[3]), ARGV[1])
redis.call('EXPIRE', KEYS[1], ARGV[3])
return 1
"""

FAIL_CLOSED = "fail_closed"
LOCAL_STRICT = "local_strict"


class RateLimitUnavailable(RuntimeError):
    """The shared counter store is unreachable and the policy is fail_closed."""


def _digest(identifier: str) -> str:
    return hashlib.sha256(identifier.encode("utf-8")).hexdigest()[:24]


class RateLimiter:
    def __init__(self, redis_url: Optional[str] = None, password: Optional[str] = None,
                 environment: Optional[str] = None, client=None,
                 policy: Optional[str] = None, local_processes: Optional[int] = None):
        from src.backend.core.config import settings
        self._url = redis_url or settings.redis_url
        self._password = password if password is not None else settings.redis_password
        self._env = environment or settings.environment
        self._client = client
        self.policy = policy or settings.effective_rate_limit_policy
        if self.policy not in (FAIL_CLOSED, LOCAL_STRICT):
            raise ValueError(f"unknown rate-limit failure policy {self.policy!r}")
        self.local_processes = max(1, int(local_processes or settings.rate_limit_local_processes))
        self._local_hits: Dict[str, Tuple[float, int]] = {}
        self._local_slots: Dict[str, int] = {}
        self._local_leases: Dict[str, Dict[str, float]] = {}
        self._degraded_logged = False
        self.degraded_events = 0
        self._lock = asyncio.Lock()

    def key(self, scope: str, identifier: str, tenant_id: Optional[str] = None) -> str:
        return f"selia:rl:{self._env}:{scope}:{tenant_id or '-'}:{_digest(identifier)}"

    def _redis(self):
        if self._client is None:
            import redis.asyncio as aioredis
            self._client = aioredis.Redis.from_url(self._url, password=self._password or None,
                                                   socket_timeout=0.5, socket_connect_timeout=0.5)
        return self._client

    def _degraded(self, exc: Exception) -> None:
        """Records the outage and enforces the policy: raises under fail_closed."""
        self.degraded_events += 1
        from src.backend.core.operations import RATE_LIMIT_REDIS_ERRORS
        RATE_LIMIT_REDIS_ERRORS.inc()
        if not self._degraded_logged:
            logger.error(f"Redis unavailable for rate limiting ({type(exc).__name__}); policy={self.policy}: "
                         + ("refusing authentication and call admission until it is back." if self.policy == FAIL_CLOSED
                            else f"per-process counters at 1/{self.local_processes} of each limit."))
            self._degraded_logged = True
        if self.policy == FAIL_CLOSED:
            raise RateLimitUnavailable("rate-limit store unavailable") from exc

    def _recovered(self) -> None:
        if self._degraded_logged:
            logger.warning("Redis reachable again for rate limiting; shared counters restored.")
            self._degraded_logged = False

    async def hit(self, key: str, window_s: int) -> int:
        """Counts one event in the current window; returns the count including this one.
        Under local_strict the returned count is scaled by the process count, so callers'
        `count > limit` comparisons trip at limit / processes in each process."""
        try:
            count = int(await self._redis().eval(_HIT, 1, key, int(window_s)))
            self._recovered()
            return count
        except Exception as exc:  # noqa: BLE001
            self._degraded(exc)
            async with self._lock:
                now = time.monotonic()
                start, count = self._local_hits.get(key, (now, 0))
                if now - start >= window_s:
                    start, count = now, 0
                self._local_hits[key] = (start, count + 1)
                return (count + 1) * self.local_processes

    async def count(self, key: str) -> int:
        try:
            v = await self._redis().get(key)
            self._recovered()
            return int(v or 0)
        except Exception as exc:  # noqa: BLE001
            self._degraded(exc)
            start, count = self._local_hits.get(key, (0.0, 0))
            return count * self.local_processes

    async def acquire_slot(self, key: str, max_concurrent: int, ttl_s: int = 3600) -> bool:
        try:
            ok = int(await self._redis().eval(_ACQUIRE, 1, key, int(max_concurrent), int(ttl_s))) > 0
            self._recovered()
            return ok
        except Exception as exc:  # noqa: BLE001
            self._degraded(exc)
            per_process = max(1, max_concurrent // self.local_processes)
            async with self._lock:
                if self._local_slots.get(key, 0) >= per_process:
                    return False
                self._local_slots[key] = self._local_slots.get(key, 0) + 1
                return True

    async def release_slot(self, key: str) -> None:
        """Best effort under every policy: a slot that cannot be released in Redis expires
        through its TTL, so release never raises."""
        try:
            await self._redis().eval(_RELEASE, 1, key)
        except Exception as exc:  # noqa: BLE001
            try:
                self._degraded(exc)
            except RateLimitUnavailable:
                return
            async with self._lock:
                self._local_slots[key] = max(0, self._local_slots.get(key, 0) - 1)

    async def acquire_lease(self, key: str, holder: str, max_concurrent: int, ttl_s: int) -> bool:
        """Takes a concurrency place for `holder`, or renews the one it has. False when all places are taken."""
        try:
            ok = int(await self._redis().eval(_LEASE, 1, key, holder, int(max_concurrent), int(ttl_s))) > 0
            self._recovered()
            return ok
        except Exception as exc:  # noqa: BLE001
            self._degraded(exc)
            async with self._lock:
                now = time.monotonic()
                held = {h: end for h, end in self._local_leases.get(key, {}).items() if end > now}
                ok = holder in held or len(held) < max(1, max_concurrent // self.local_processes)
                if ok:
                    held[holder] = now + ttl_s
                self._local_leases[key] = held
                return ok

    async def release_lease(self, key: str, holder: str) -> None:
        """Best effort: a lease that cannot be released in Redis expires."""
        held = self._local_leases.get(key)
        if held is not None:
            held.pop(holder, None)
            if not held:
                self._local_leases.pop(key, None)
        try:
            await self._redis().zrem(key, holder)
        except Exception as exc:  # noqa: BLE001
            logger.debug("lease not released, it will expire: %s", type(exc).__name__)

    async def healthy(self) -> bool:
        try:
            return bool(await self._redis().ping())
        except Exception:  # noqa: BLE001
            return False


_limiter: Optional[RateLimiter] = None


def get_rate_limiter() -> RateLimiter:
    global _limiter
    if _limiter is None:
        _limiter = RateLimiter()
    return _limiter


# ---------------------------------------------------------------- authentication brute force
AUTH_LIMITED_PATHS = frozenset({
    "/api/v1/auth/login", "/api/v1/auth/mfa/verify", "/api/v1/auth/refresh", "/api/v1/tenants/switch",
})
AUTH_FAILURE_WINDOW_S = 300
# Two dimensions (docs/security/RATE_LIMIT_POLICY.md):
#  - per client IP + credential subject: stops guessing one account / one MFA challenge /
#    one refresh token from one address without touching anyone else behind that address;
#  - per client IP overall, set high: stops password spraying over many accounts while a
#    shared office NAT survives ordinary typos of many colleagues.
# The per-account database lockout (5 failures -> 15 minutes, any IP) still applies.
AUTH_FAILURES_PER_IP_SUBJECT = 10
AUTH_FAILURES_PER_IP = 100
AUTH_BODY_LIMIT = 64 * 1024


def _auth_subject(path: str, body: bytes, headers: Dict[bytes, bytes]) -> str:
    """What the request tries to authenticate as: e-mail, MFA challenge, refresh token or
    bearer token. Only ever stored hashed."""
    try:
        data = json.loads(body or b"{}")
    except ValueError:
        data = {}
    if isinstance(data, dict):
        for field in ("email", "temp_token", "refresh_token"):
            v = data.get(field)
            if isinstance(v, str) and v:
                return f"{field}:{v.strip().lower() if field == 'email' else v}"
    auth = headers.get(b"authorization", b"").decode("latin-1")
    if auth:
        return "bearer:" + auth
    cookie = headers.get(b"cookie", b"").decode("latin-1")
    return ("cookie:" + cookie) if cookie else f"path:{path}"


class AuthFailureLimitMiddleware:
    """
    Caps FAILED authentication attempts (401) across all workers, per client IP + subject
    and per client IP. Successful logins never count. Once a cap is reached the client gets
    429 with Retry-After until the window ends. If the shared counter store is unavailable
    under the fail_closed policy, the endpoint answers 503 + Retry-After instead of
    admitting unmetered attempts.
    Client IP: behind the proxy it is the X-Forwarded-For value Caddy sets from the real
    peer (Caddy discards client-supplied X-Forwarded-For; uvicorn --proxy-headers).
    """

    def __init__(self, app, limiter: Optional[RateLimiter] = None,
                 max_failures: int = AUTH_FAILURES_PER_IP, window_s: int = AUTH_FAILURE_WINDOW_S,
                 max_failures_per_subject: int = AUTH_FAILURES_PER_IP_SUBJECT):
        self.app, self._limiter = app, limiter
        self.max_failures, self.window_s = max_failures, window_s
        self.max_failures_per_subject = max_failures_per_subject

    @property
    def limiter(self) -> RateLimiter:
        return self._limiter or get_rate_limiter()

    async def _respond(self, send, status: int, message: str, retry_after: int) -> None:
        body = json.dumps({"detail": {"error": message}}).encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"retry-after", str(retry_after).encode()),
                                (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "POST" or scope.get("path") not in AUTH_LIMITED_PATHS:
            return await self.app(scope, receive, send)
        # Buffer the (small) body to learn the subject, then replay it to the application.
        chunks, size, more = [], 0, True
        while more:
            message = await receive()
            if message["type"] != "http.request":
                break
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > AUTH_BODY_LIMIT:
                return await self._respond(send, 413, "Request body too large.", 0)
            chunks.append(chunk)
            more = message.get("more_body", False)
        body = b"".join(chunks)
        replayed = False

        async def replay():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        client_ip = (scope.get("client") or ("unknown", 0))[0]
        headers = dict(scope.get("headers") or [])
        rl = self.limiter
        ip_key = rl.key("auth-failures", client_ip)
        subject_key = rl.key("auth-failures-subject", client_ip + "|" + _auth_subject(scope["path"], body, headers))
        try:
            if (await rl.count(subject_key) >= self.max_failures_per_subject
                    or await rl.count(ip_key) >= self.max_failures):
                return await self._respond(send, 429, "Too many failed authentication attempts. Try again later.",
                                           self.window_s)
        except RateLimitUnavailable:
            return await self._respond(send, 503, "Authentication is temporarily unavailable. Try again shortly.", 30)

        status_holder = {}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
            await send(message)

        await self.app(scope, replay, send_wrapper)
        if status_holder.get("status") == 401:
            try:
                await rl.hit(subject_key, self.window_s)
                await rl.hit(ip_key, self.window_s)
            except RateLimitUnavailable:
                pass  # the response is already sent; the next attempt is refused with 503


# ---------------------------------------------------------------- public web chat (control 28)
# Per address before anything else is read, then per verified session. The address limits are
# higher so that several visitors behind one office NAT can chat at the same time.
WEBCHAT_WINDOW_S = 60
WEBCHAT_SESSIONS_PER_IP = 30
WEBCHAT_MESSAGES_PER_IP = 60
WEBCHAT_MESSAGES_PER_SESSION = 20


class TenantApiRateLimitMiddleware:
    """
    General per-tenant API rate limiter across all workers (F-29 completion, Phase C02).
    Applies to authenticated `/api/v1/*` requests (excluding auth endpoints handled by
    AuthFailureLimitMiddleware). Resolves `tenant_id` strictly from the cryptographically
    verified RS256 Bearer JWT — never from client-supplied `X-Tenant-ID`.
    """

    def __init__(
        self,
        app,
        limiter: Optional[RateLimiter] = None,
        max_requests: Optional[int] = None,
        window_s: Optional[int] = None,
    ):
        self.app = app
        self._limiter = limiter
        self._max_requests = max_requests
        self._window_s = window_s

    @property
    def limiter(self) -> RateLimiter:
        return self._limiter or get_rate_limiter()

    def _effective_limits(self) -> Tuple[int, int]:
        from src.backend.core.config import settings
        limit = self._max_requests if self._max_requests is not None else settings.api_rate_limit_per_tenant_per_minute
        window = self._window_s if self._window_s is not None else settings.api_rate_limit_window_seconds
        return max(1, int(limit)), max(1, int(window))

    async def _respond(self, send, status_code: int, message: str, retry_after: int, limit: int) -> None:
        body = json.dumps({"detail": {"error": message}}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": status_code,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"retry-after", str(retry_after).encode()),
                    (b"x-ratelimit-limit", str(limit).encode()),
                    (b"x-ratelimit-remaining", b"0"),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path") or ""
        if not path.startswith("/api/v1/") or path in AUTH_LIMITED_PATHS:
            return await self.app(scope, receive, send)

        headers = dict(scope.get("headers") or [])
        auth = headers.get(b"authorization", b"").decode("latin-1").strip()
        if not auth.lower().startswith("bearer "):
            return await self.app(scope, receive, send)
        raw_token = auth[7:].strip()
        if not raw_token:
            return await self.app(scope, receive, send)

        # Verify token signature cryptographically; invalid tokens fall through to
        # get_security_context so they receive the standard 401 response.
        tenant_id: Optional[str] = None
        try:
            from src.backend.core.security import SecurityService
            payload = SecurityService.decode_token(raw_token)
            if payload.get("type") == "access" and payload.get("tenant_id"):
                tenant_id = str(payload["tenant_id"])
        except Exception:  # noqa: BLE001
            return await self.app(scope, receive, send)

        if not tenant_id:
            return await self.app(scope, receive, send)

        limit, window_s = self._effective_limits()
        rl = self.limiter
        key = rl.key("api-tenant", tenant_id, tenant_id)
        try:
            count = await rl.hit(key, window_s)
        except RateLimitUnavailable:
            return await self._respond(
                send,
                503,
                "Rate limiting store unavailable; request refused under fail_closed policy.",
                30,
                limit,
            )

        if count > limit:
            return await self._respond(
                send,
                429,
                "Tenant API rate limit exceeded. Please retry later.",
                window_s,
                limit,
            )

        remaining = max(0, limit - count)

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                hdrs = list(message.get("headers") or [])
                hdrs.append((b"x-ratelimit-limit", str(limit).encode()))
                hdrs.append((b"x-ratelimit-remaining", str(remaining).encode()))
                message = {**message, "headers": hdrs}
            await send(message)

        await self.app(scope, receive, send_wrapper)


def reset_rate_limiter_for_tests(limiter: Optional[RateLimiter] = None) -> None:
    """Test isolation: a fresh limiter (each test starts with empty counters)."""
    global _limiter
    _limiter = limiter
