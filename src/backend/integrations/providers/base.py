"""
C13 external provider foundation: modes, receipts, typed errors, outbound endpoint policy and a
resilient HTTP client shared by every provider adapter.

Domain services never talk HTTP themselves. They call a typed provider interface (payments,
WhatsApp, SMS, email, n8n) that returns a ProviderReceipt or raises a ProviderError whose
flags tell the outbox what to do next:

  * retryable + retry_after -> schedule the next attempt no earlier than retry_after
  * terminal                -> the request can never succeed (bad recipient, 4xx): dead-letter now
  * ambiguous               -> the request may have reached the provider (read timeout after the
                               body was sent): the caller must reconcile before retrying a side effect

Error messages carry status codes and exception classes only, never URLs with credentials,
headers, bodies, recipients or codes.
"""
from __future__ import annotations

import asyncio
import email.utils
import ipaddress
import logging
import random
import time
import urllib.parse
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, FrozenSet, Optional

import httpx

from src.backend.voice.tts_providers import CircuitBreaker

logger = logging.getLogger("providers")


class ProviderMode:
    DISABLED = "disabled"
    SIMULATOR = "simulator"
    ADAPTER = "adapter"
    SANDBOX = "sandbox"
    LIVE = "live"
    NETWORKED = ("adapter", "sandbox", "live")


@dataclass
class ProviderReceipt:
    """What a provider accepted. `simulated` receipts are never reported as SENT."""
    provider: str
    channel: str
    mode: str
    provider_message_id: str
    provider_status: str
    external_request_id: Optional[str] = None
    latency_ms: float = 0.0
    attempts: int = 1
    simulated: bool = False
    extra: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ProviderError(Exception):
    def __init__(self, reason: str, *, status: Optional[int] = None, retryable: bool = False,
                 terminal: bool = False, retry_after: Optional[float] = None, ambiguous: bool = False):
        super().__init__(reason)
        self.reason, self.status = reason, status
        self.retryable, self.terminal = retryable, terminal
        self.retry_after, self.ambiguous = retry_after, ambiguous


class ProviderDisabledError(ProviderError):
    """The channel is not configured: fail closed (the outbox retries, then dead-letters)."""


class CircuitOpenError(ProviderError):
    def __init__(self, provider: str, retry_after: Optional[float] = None):
        super().__init__(f"{provider}: circuit open", retryable=True, retry_after=retry_after)


class EndpointPolicyError(ProviderError):
    def __init__(self, reason: str):
        super().__init__(reason, terminal=True)


_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def validate_provider_endpoint(url: str, mode: str, *, development: bool) -> str:
    """
    Outbound endpoint policy (SSRF). Configured provider endpoints must be https on a public host.
    Only the local wire lab (adapter mode, development) may use plain http on loopback; private,
    link-local and metadata ranges are always refused. Hosts are not resolved here: production
    endpoints are operator configuration, and user-supplied URLs (media, links) go through
    core.media_security.validate_media_url, which resolves and pins.
    """
    parsed = urllib.parse.urlparse(url or "")
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not host:
        raise EndpointPolicyError("provider endpoint must be an absolute http(s) URL")
    if parsed.username or parsed.password:
        raise EndpointPolicyError("provider endpoint must not embed credentials")
    is_loopback = host in _LOOPBACK_HOSTS
    if is_loopback:
        if not (development and mode == ProviderMode.ADAPTER):
            raise EndpointPolicyError("loopback provider endpoints are allowed only for the development wire lab")
        return url
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise EndpointPolicyError("provider endpoint resolves to a non-public address")
    except ValueError:
        pass  # hostname
    if parsed.scheme != "https":
        raise EndpointPolicyError("provider endpoint must use https")
    return url


def parse_retry_after(value: Optional[str], cap: float) -> Optional[float]:
    """Retry-After as delta-seconds or HTTP-date, clamped to [0, cap]."""
    if not value:
        return None
    value = value.strip()
    try:
        secs = float(value)
    except ValueError:
        try:
            when = email.utils.parsedate_to_datetime(value)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            secs = (when - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError):
            return None
    return max(0.0, min(secs, cap))


def backoff_with_jitter(attempt: int, base: float = 0.25, cap: float = 8.0) -> float:
    """Exponential backoff with 50-100 % jitter (attempt starts at 1)."""
    return min(cap, base * (2 ** (attempt - 1))) * random.uniform(0.5, 1.0)


@dataclass
class HttpPolicy:
    connect_timeout: float = 3.0
    read_timeout: float = 10.0
    max_retries: int = 2
    retry_after_cap: float = 60.0
    inline_retry_after_cap: float = 2.0  # longer Retry-After values go back to the outbox scheduler
    breaker_threshold: int = 3
    breaker_cooldown: float = 30.0

    @classmethod
    def from_settings(cls, cfg: Any) -> "HttpPolicy":
        return cls(
            connect_timeout=cfg.provider_connect_timeout_seconds,
            read_timeout=cfg.provider_read_timeout_seconds,
            max_retries=cfg.provider_max_retries,
            retry_after_cap=cfg.provider_retry_after_cap_seconds,
            breaker_threshold=cfg.provider_breaker_threshold,
            breaker_cooldown=cfg.provider_breaker_cooldown_seconds,
        )


_FATAL = frozenset({401, 402, 403})
_TERMINAL = frozenset({400, 404, 405, 409, 410, 413, 415, 422})


class ResilientHttpClient:
    """
    Bounded, observable HTTP for one provider: explicit connect/read timeouts, retries only on
    transient outcomes (429, 5xx, connection failures), Retry-After honoured with jitter, a
    closed/open/half-open circuit breaker, and an Idempotency-Key on every side-effecting call.
    Ambiguous outcomes (the request may have been processed) are retried only when the caller
    says the call is idempotent at the provider; otherwise they are raised for reconciliation.

    401/402/403 normally mean our account or credentials are broken, so they open the breaker for long and stay
    non-terminal (the outbox retries later). `decline_statuses` lists the codes that at this provider refuse one
    request only (a card decline is HTTP 402): terminal for that request, and proof that the provider is healthy.
    """

    def __init__(self, provider: str, policy: HttpPolicy, *, transport: Optional[httpx.AsyncBaseTransport] = None,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 decline_statuses: FrozenSet[int] = frozenset()):
        self.provider = provider
        self.decline_statuses = decline_statuses
        self.policy = policy
        self.breaker = CircuitBreaker(policy.breaker_threshold, policy.breaker_cooldown)
        self._transport = transport
        self._sleep = sleep

    def _client(self) -> httpx.AsyncClient:
        timeout = httpx.Timeout(self.policy.read_timeout, connect=self.policy.connect_timeout)
        return httpx.AsyncClient(timeout=timeout, transport=self._transport, follow_redirects=False)

    async def request(self, method: str, url: str, *, idempotency_key: Optional[str] = None,
                      retry_ambiguous: bool = True, **kwargs: Any) -> tuple[httpx.Response, int, float]:
        """Returns (2xx response, attempts, latency_ms of the successful attempt)."""
        if not self.breaker.allow():
            raise CircuitOpenError(self.provider, retry_after=self.policy.breaker_cooldown)
        headers = dict(kwargs.pop("headers", None) or {})
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        attempts_allowed = 1 + max(0, self.policy.max_retries)
        last: Optional[ProviderError] = None
        async with self._client() as client:
            for attempt in range(1, attempts_allowed + 1):
                started = time.perf_counter()
                try:
                    resp = await client.request(method, url, headers=headers, **kwargs)
                except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
                    # Never reached the provider: always safe to retry.
                    last = ProviderError(f"{self.provider}: transport_{type(exc).__name__}", retryable=True)
                except (httpx.ReadTimeout, httpx.WriteTimeout, httpx.ReadError, httpx.WriteError,
                        httpx.RemoteProtocolError) as exc:
                    last = ProviderError(f"{self.provider}: transport_{type(exc).__name__}", retryable=True,
                                         ambiguous=True)
                    if not retry_ambiguous:
                        self.breaker.failure()
                        raise last
                else:
                    latency_ms = (time.perf_counter() - started) * 1000.0
                    code = resp.status_code
                    if 200 <= code < 300:
                        self.breaker.success()
                        return resp, attempt, latency_ms
                    retry_after = parse_retry_after(resp.headers.get("Retry-After"), self.policy.retry_after_cap)
                    if code == 429 or code >= 500:
                        last = ProviderError(f"{self.provider}: http_{code}", status=code, retryable=True,
                                             retry_after=retry_after)
                        if retry_after is not None and retry_after > self.policy.inline_retry_after_cap:
                            # Long back-off: hand the wait to the durable scheduler instead of blocking.
                            self.breaker.failure()
                            raise last
                    elif code in _FATAL and code not in self.decline_statuses:
                        self.breaker.failure(fatal=True)
                        raise ProviderError(f"{self.provider}: http_{code}", status=code)
                    else:
                        # The provider is healthy; this request is not acceptable and never will be.
                        self.breaker.success()
                        raise ProviderError(f"{self.provider}: http_{code}", status=code,
                                            terminal=code in _TERMINAL or 400 <= code < 500)
                if attempt < attempts_allowed:
                    wait = last.retry_after if last.retry_after is not None else backoff_with_jitter(attempt)
                    await self._sleep(wait + random.uniform(0, 0.05))
        self.breaker.failure()
        assert last is not None
        raise last


def safe_reason(exc: BaseException) -> str:
    """Log/DB-safe failure text for any exception raised during dispatch."""
    if isinstance(exc, ProviderError):
        return exc.reason[:300]
    return f"dispatch_{type(exc).__name__}"
