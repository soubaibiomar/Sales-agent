"""
Shared rate limits (inspection finding F-29, group C follow-up).

Counters live in Redis so every API worker and process enforces the same limit (the former
limiters were per-process dictionaries: N workers multiplied every limit by N). Redis stays
ephemeral, as AGENTS.md requires: losing it only resets counters.

Keys are namespaced by environment, scope and tenant, and the identifier (caller number,
client IP, e-mail) is stored only as a truncated SHA-256: no phone number or address is
written to Redis.

If Redis is unreachable the limiter degrades to an in-process counter (per worker, logged
once) instead of either blocking everyone or dropping the protection entirely.
"""
import asyncio
import hashlib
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


def _digest(identifier: str) -> str:
    return hashlib.sha256(identifier.encode("utf-8")).hexdigest()[:24]


class RateLimiter:
    def __init__(self, redis_url: Optional[str] = None, password: Optional[str] = None,
                 environment: Optional[str] = None, client=None):
        from src.backend.core.config import settings
        self._url = redis_url or settings.redis_url
        self._password = password if password is not None else settings.redis_password
        self._env = environment or settings.environment
        self._client = client
        self._local_hits: Dict[str, Tuple[float, int]] = {}
        self._local_slots: Dict[str, int] = {}
        self._degraded_logged = False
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
        if not self._degraded_logged:
            logger.warning(f"Redis unavailable for rate limiting ({type(exc).__name__}); "
                           "using per-process counters until it is back.")
            self._degraded_logged = True

    async def hit(self, key: str, window_s: int) -> int:
        """Counts one event in the current window; returns the count including this one."""
        try:
            count = int(await self._redis().eval(_HIT, 1, key, int(window_s)))
            self._degraded_logged = False
            return count
        except Exception as exc:  # noqa: BLE001
            self._degraded(exc)
            async with self._lock:
                now = time.monotonic()
                start, count = self._local_hits.get(key, (now, 0))
                if now - start >= window_s:
                    start, count = now, 0
                self._local_hits[key] = (start, count + 1)
                return count + 1

    async def count(self, key: str) -> int:
        try:
            v = await self._redis().get(key)
            return int(v or 0)
        except Exception as exc:  # noqa: BLE001
            self._degraded(exc)
            start, count = self._local_hits.get(key, (0.0, 0))
            return count

    async def acquire_slot(self, key: str, max_concurrent: int, ttl_s: int = 3600) -> bool:
        try:
            return int(await self._redis().eval(_ACQUIRE, 1, key, int(max_concurrent), int(ttl_s))) > 0
        except Exception as exc:  # noqa: BLE001
            self._degraded(exc)
            async with self._lock:
                if self._local_slots.get(key, 0) >= max_concurrent:
                    return False
                self._local_slots[key] = self._local_slots.get(key, 0) + 1
                return True

    async def release_slot(self, key: str) -> None:
        try:
            await self._redis().eval(_RELEASE, 1, key)
        except Exception as exc:  # noqa: BLE001
            self._degraded(exc)
            async with self._lock:
                self._local_slots[key] = max(0, self._local_slots.get(key, 0) - 1)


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
AUTH_FAILURES_PER_IP = 30  # per 5 minutes; per-account lockout (5 attempts) still applies


class AuthFailureLimitMiddleware:
    """
    Caps FAILED authentication attempts (401) per client IP across all workers: password
    spraying over many accounts, TOTP guessing and refresh-token probing all count. Successful
    logins never count, so a busy office behind one NAT is unaffected by its own traffic.
    Once the cap is reached the client gets 429 with Retry-After until the window ends.
    Behind the proxy, the client IP is the X-Forwarded-For value Caddy sets from the real peer
    (uvicorn trusts it only from the internal network).
    """

    def __init__(self, app, limiter: Optional[RateLimiter] = None,
                 max_failures: int = AUTH_FAILURES_PER_IP, window_s: int = AUTH_FAILURE_WINDOW_S):
        self.app, self._limiter = app, limiter
        self.max_failures, self.window_s = max_failures, window_s

    @property
    def limiter(self) -> RateLimiter:
        return self._limiter or get_rate_limiter()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "POST" or scope.get("path") not in AUTH_LIMITED_PATHS:
            return await self.app(scope, receive, send)
        client_ip = (scope.get("client") or ("unknown", 0))[0]
        key = self.limiter.key("auth-failures", client_ip)
        if await self.limiter.count(key) >= self.max_failures:
            import json as _json
            body = _json.dumps({"detail": {"error": "Too many failed authentication attempts. Try again later."}}).encode()
            await send({"type": "http.response.start", "status": 429,
                        "headers": [(b"content-type", b"application/json"), (b"retry-after", str(self.window_s).encode()),
                                    (b"cache-control", b"no-store")]})
            await send({"type": "http.response.body", "body": body})
            return
        status_holder = {}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
            await send(message)

        await self.app(scope, receive, send_wrapper)
        if status_holder.get("status") == 401:
            await self.limiter.hit(key, self.window_s)


def reset_rate_limiter_for_tests(limiter: Optional[RateLimiter] = None) -> None:
    """Test isolation: a fresh limiter (each test starts with empty counters)."""
    global _limiter
    _limiter = limiter
