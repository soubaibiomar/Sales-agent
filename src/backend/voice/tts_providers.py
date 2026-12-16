"""
Commercial speech-synthesis provider layer (Priority A: ElevenLabs, roadmap C03/C04).

ElevenLabs is an *external speech provider* inside Selia's existing architecture: agents,
claim verification and telephony stay Selia's. This module only turns already-verified text
into PCM audio, preferring ElevenLabs and falling back to the local Piper engine.

Guarantees
  * Server-side credential only (Settings.elevenlabs_api_key is a SecretStr, never logged,
    never serialised, never placed in exceptions or evidence).
  * Fail-closed data-processing gate: real customer text is sent to the provider only when
    ELEVENLABS_CUSTOMER_DATA_APPROVED=true (the owner has verified the provider's DPA,
    retention and licensing). Otherwise the call is served by Piper and the reason is metered.
  * Authorised fallback: any provider refusal (gate, quota, breaker, concurrency, error)
    degrades to Piper; it never silently drops the turn.
  * Circuit breaker, bounded retries with jitter, per-request deadline, bounded concurrency
    (non-blocking admission - never queue latency behind the provider), in-flight duplicate
    coalescing, per-tenant and global character quotas.
  * Cooperative cancellation: the async path closes the HTTP stream on barge-in so no stale
    audio is produced after the caller interrupts.
  * Metering distinguishes ESTIMATED credits (characters x published model multiplier) from
    ACTUAL provider charges, which this layer cannot observe (the API key has no user_read).

Not covered here (PLANNED): sub-sentence frame emission to the consumer, WebSocket
multi-context streaming, persistence of usage events in PostgreSQL.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

import httpx

logger = logging.getLogger("SalesAI.TTSProviders")

PROVIDER_ELEVENLABS = "elevenlabs"
PROVIDER_PIPER = "piper"

# ElevenLabs language_code per Selia language. Darija has no provider language code: Arabic
# script is sent as "ar" and Arabizi (Latin script) as "fr"; both are flagged approximate and
# require native-speaker review before being described as Moroccan Darija.
APP_LANG_TO_EL = {"fr-FR": "fr", "en-US": "en", "ar-MA": "ar", "ary-Arab": "ar", "ary-Latn": "fr"}
APPROXIMATE_LANGS = frozenset({"ary-Arab", "ary-Latn"})

# character_cost_multiplier published by GET /v1/models for this account (2026-12-16).
# Used for ESTIMATED credits only.
MODEL_CREDIT_MULTIPLIER = {
    "eleven_v4_turbo": 0.5, "eleven_flash_v2_5": 0.5, "eleven_turbo_v2_5": 0.5,
    "eleven_v4": 1.0, "eleven_v3": 1.0, "eleven_multilingual_v2": 1.0,
}

MAX_CHARS_PER_REQUEST = 1500  # sentence-level pipeline; far below the model limit on purpose
_RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
_FATAL_STATUS = frozenset({401, 402, 403})  # credentials / billing: open the breaker for long


# --------------------------------------------------------------------------- voice profiles
@dataclass(frozen=True)
class VoiceProfile:
    """Delivery profile. Only settings the selected model accepts are exposed:
    eleven_v4_turbo reports can_use_style=False / can_use_speaker_boost=False, so neither is sent.
    Values are initial heuristics pending a native-speaker listening review (NOT TESTED)."""
    name: str
    description: str
    stability: float
    similarity_boost: float
    speed: float

    def voice_settings(self) -> Dict[str, float]:
        return {"stability": self.stability, "similarity_boost": self.similarity_boost, "speed": self.speed}


VOICE_PROFILES: Dict[str, VoiceProfile] = {p.name: p for p in (
    VoiceProfile("customer_sales_agent", "Warm, confident, clear default sales voice", 0.50, 0.75, 1.00),
    VoiceProfile("b2c_retail", "Brisk, friendly, concise retail delivery", 0.45, 0.75, 1.05),
    VoiceProfile("b2c_consultative", "Calm, attentive, unhurried advice", 0.55, 0.75, 0.96),
    VoiceProfile("b2b_sales", "Measured, professional, credible", 0.60, 0.75, 0.98),
    VoiceProfile("negotiation", "Steady and composed, neutral pacing", 0.65, 0.75, 0.96),
    VoiceProfile("customer_support", "Reassuring, patient, very clear", 0.60, 0.75, 0.95),
    VoiceProfile("manager_copilot", "Crisp, efficient briefing voice", 0.60, 0.75, 1.05),
    VoiceProfile("customer_retention", "Empathetic, warm, slightly slower", 0.50, 0.80, 0.94),
)}
DEFAULT_PROFILE = "customer_sales_agent"


# --------------------------------------------------------------------------- result / meter
@dataclass
class SynthesisResult:
    pcm: bytes
    sample_rate: int
    voice_name: str
    provider: str
    model: Optional[str] = None
    chars: int = 0
    ttfb_ms: Optional[float] = None
    total_ms: float = 0.0
    fallback_reason: Optional[str] = None  # why the preferred provider was not used
    pronunciation_approximate: bool = False

    def as_tuple(self) -> Tuple[bytes, int, str]:
        return self.pcm, self.sample_rate, self.voice_name


class TTSUsageMeter:
    """Per-tenant usage + quotas. Process-local and daily (UTC); the PostgreSQL ledger with RLS is
    PLANNED - PostgreSQL stays the commercial source of truth, this is operational protection."""

    def __init__(self, tenant_char_quota: int, global_char_quota: int) -> None:
        self._tenant_quota = max(0, tenant_char_quota)
        self._global_quota = max(0, global_char_quota)
        self._lock = threading.Lock()
        self._day = self._today()
        self._tenants: Dict[str, Dict[str, float]] = {}
        self._fallbacks: Dict[str, int] = {}

    @staticmethod
    def _today() -> str:
        return time.strftime("%Y-%m-%d", time.gmtime())

    def _roll(self) -> None:
        if self._today() != self._day:
            self._day, self._tenants, self._fallbacks = self._today(), {}, {}

    def _row(self, tenant: str) -> Dict[str, float]:
        return self._tenants.setdefault(tenant, {
            "requests": 0, "chars": 0, "audio_ms": 0.0, "estimated_credits": 0.0, "errors": 0,
            "reserved_chars": 0})

    def reserve(self, tenant: str, chars: int) -> Optional[str]:
        """Atomically reserve quota; returns a refusal reason or None."""
        return self._local_reserve(tenant, chars, check=True)

    def _local_reserve(self, tenant: str, chars: int, *, check: bool) -> Optional[str]:
        with self._lock:
            self._roll()
            row = self._row(tenant)
            used_tenant = row["chars"] + row["reserved_chars"]
            used_global = sum(r["chars"] + r["reserved_chars"] for r in self._tenants.values())
            if check and self._tenant_quota and used_tenant + chars > self._tenant_quota:
                return "tenant_quota_exceeded"
            if check and self._global_quota and used_global + chars > self._global_quota:
                return "global_quota_exceeded"
            row["reserved_chars"] += chars
            return None

    def commit(self, tenant: str, chars: int, audio_ms: float, model: str) -> None:
        with self._lock:
            row = self._row(tenant)
            row["reserved_chars"] = max(0, row["reserved_chars"] - chars)
            row["requests"] += 1
            row["chars"] += chars
            row["audio_ms"] += audio_ms
            row["estimated_credits"] += chars * MODEL_CREDIT_MULTIPLIER.get(model, 1.0)

    def release(self, tenant: str, chars: int, *, error: bool) -> None:
        with self._lock:
            row = self._row(tenant)
            row["reserved_chars"] = max(0, row["reserved_chars"] - chars)
            if error:
                row["errors"] += 1

    def note_fallback(self, reason: str) -> None:
        with self._lock:
            self._fallbacks[reason] = self._fallbacks.get(reason, 0) + 1

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            self._roll()
            return {"day_utc": self._day,
                    "tenants": {t: dict(r) for t, r in self._tenants.items()},
                    "fallbacks": dict(self._fallbacks),
                    "cost_basis": "ESTIMATED credits = chars x published model multiplier; "
                                  "actual provider charges are not observable with this key"}


_RESERVE_LUA = """
local t = redis.call('INCRBY', KEYS[1], ARGV[1])
local g = redis.call('INCRBY', KEYS[2], ARGV[1])
redis.call('EXPIRE', KEYS[1], 172800)
redis.call('EXPIRE', KEYS[2], 172800)
local tq = tonumber(ARGV[2])
local gq = tonumber(ARGV[3])
if tq > 0 and t > tq then
  redis.call('DECRBY', KEYS[1], ARGV[1]); redis.call('DECRBY', KEYS[2], ARGV[1]); return 1
end
if gq > 0 and g > gq then
  redis.call('DECRBY', KEYS[1], ARGV[1]); redis.call('DECRBY', KEYS[2], ARGV[1]); return 2
end
return 0
"""


class SharedQuotaTTSUsageMeter(TTSUsageMeter):
    """Quota enforced in Redis so it holds across API workers, processes and app restarts (atomic Lua
    reserve; tenant-namespaced daily keys, 48 h TTL). Redis unavailable -> fail closed to Piper
    ("quota_backend_unavailable"): an outage can never turn into unmetered provider spend.
    Limits: a Redis flush/restart resets the day's counters; the PostgreSQL usage ledger is PLANNED."""

    def __init__(self, tenant_char_quota: int, global_char_quota: int, client: Any, namespace: str = "selia:tts:quota") -> None:
        super().__init__(tenant_char_quota, global_char_quota)
        self._client, self._ns = client, namespace
        self._script = client.register_script(_RESERVE_LUA)

    def _keys(self, tenant: str) -> Tuple[str, str]:
        day = self._today()
        return f"{self._ns}:{day}:t:{tenant}", f"{self._ns}:{day}:global"

    def reserve(self, tenant: str, chars: int) -> Optional[str]:
        try:
            code = int(self._script(keys=list(self._keys(tenant)), args=[chars, self._tenant_quota, self._global_quota]))
        except Exception as exc:  # noqa: BLE001
            logger.error("TTS quota backend unavailable (%s): provider disabled until it recovers", type(exc).__name__)
            return "quota_backend_unavailable"
        if code == 1:
            return "tenant_quota_exceeded"
        if code == 2:
            return "global_quota_exceeded"
        self._local_reserve(tenant, chars, check=False)
        return None

    def release(self, tenant: str, chars: int, *, error: bool) -> None:
        try:
            tk, gk = self._keys(tenant)
            pipe = self._client.pipeline()
            pipe.decrby(tk, chars)
            pipe.decrby(gk, chars)
            pipe.execute()
        except Exception as exc:  # noqa: BLE001 - over-counting is the safe direction
            logger.warning("TTS quota release not applied (%s)", type(exc).__name__)
        super().release(tenant, chars, error=error)

    def shared_usage(self, tenant: str) -> Dict[str, int]:
        tk, gk = self._keys(tenant)
        vals = self._client.mget([tk, gk])
        return {"tenant_chars": int(vals[0] or 0), "global_chars": int(vals[1] or 0)}


# --------------------------------------------------------------------------- circuit breaker
class CircuitBreaker:
    CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"

    def __init__(self, threshold: int, cooldown_s: float, clock=time.monotonic) -> None:
        self.threshold, self.cooldown_s, self._clock = max(1, threshold), cooldown_s, clock
        self._lock = threading.Lock()
        self._failures = 0
        self._opened_at: Optional[float] = None
        self._cooldown = cooldown_s
        self._probe_inflight = False

    @property
    def state(self) -> str:
        with self._lock:
            return self._state_locked()

    def _state_locked(self) -> str:
        if self._opened_at is None:
            return self.CLOSED
        if self._clock() - self._opened_at >= self._cooldown:
            return self.HALF_OPEN
        return self.OPEN

    def allow(self) -> bool:
        with self._lock:
            st = self._state_locked()
            if st == self.CLOSED:
                return True
            if st == self.HALF_OPEN and not self._probe_inflight:
                self._probe_inflight = True  # exactly one probe request
                return True
            return False

    def success(self) -> None:
        with self._lock:
            self._failures, self._opened_at, self._probe_inflight = 0, None, False
            self._cooldown = self.cooldown_s

    def failure(self, *, fatal: bool = False) -> None:
        with self._lock:
            self._failures += 1
            self._probe_inflight = False
            if fatal or self._failures >= self.threshold or self._opened_at is not None:
                self._opened_at = self._clock()
                self._cooldown = self.cooldown_s * (10 if fatal else 1)

    def release_probe(self) -> None:
        with self._lock:
            self._probe_inflight = False


# --------------------------------------------------------------------------- ElevenLabs
class ProviderError(RuntimeError):
    def __init__(self, reason: str, *, status: Optional[int] = None, retryable: bool = False, fatal: bool = False):
        super().__init__(reason)
        self.reason, self.status, self.retryable, self.fatal = reason, status, retryable, fatal


def _sanitize(status: Optional[int], exc: Optional[BaseException] = None) -> str:
    """Error text safe to log: status/exception class only - never headers, URLs with keys or bodies."""
    return f"http_{status}" if status else f"transport_{type(exc).__name__ if exc else 'error'}"


class SpeechSynthesisService:
    """Routes synthesis between ElevenLabs (preferred) and Piper (local fallback)."""

    def __init__(self, cfg: Any = None, *, local_synth=None, meter: Optional[TTSUsageMeter] = None,
                 transport: Optional[httpx.BaseTransport] = None,
                 async_transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
        if cfg is None:
            from src.backend.core.config import settings as cfg  # noqa: PLW0127
        self.cfg = cfg
        self._local_synth = local_synth  # (text, language) -> (pcm, rate, voice); defaults to Piper
        self.meter = meter or self._build_meter(cfg)
        self.breaker = CircuitBreaker(getattr(cfg, "elevenlabs_breaker_threshold", 3),
                                      getattr(cfg, "elevenlabs_breaker_cooldown_seconds", 30.0))
        self._slots = threading.BoundedSemaphore(max(1, getattr(cfg, "elevenlabs_max_concurrency", 2)))
        self._transport, self._async_transport = transport, async_transport
        self._client: Optional[httpx.Client] = None
        self._client_lock = threading.Lock()
        self._inflight: Dict[str, Future] = {}
        self._inflight_lock = threading.Lock()
        self._voice_map = self._parse_voice_map(getattr(cfg, "elevenlabs_voice_map_json", ""))

    @staticmethod
    def _build_meter(cfg: Any) -> TTSUsageMeter:
        tq = getattr(cfg, "elevenlabs_tenant_char_quota", 20000)
        gq = getattr(cfg, "elevenlabs_global_char_quota", 100000)
        if getattr(cfg, "elevenlabs_quota_backend", "redis") == "memory":
            return TTSUsageMeter(tq, gq)  # single-process only (tests / explicit opt-in)
        import redis as _redis
        client = _redis.Redis.from_url(getattr(cfg, "redis_url", "redis://localhost:6379/0"),
                                       password=getattr(cfg, "redis_password", "") or None,
                                       socket_timeout=0.5, socket_connect_timeout=0.5)
        return SharedQuotaTTSUsageMeter(tq, gq, client)

    # ---- configuration helpers
    @staticmethod
    def _parse_voice_map(raw: str) -> Dict[str, str]:
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except (ValueError, TypeError):
            logger.error("ELEVENLABS_VOICE_MAP_JSON is not valid JSON; ignoring it")
            return {}

    def _api_key(self) -> str:
        key = getattr(self.cfg, "elevenlabs_api_key", "")
        return key.get_secret_value() if hasattr(key, "get_secret_value") else (key or "")

    def voice_id_for(self, profile: str) -> str:
        return self._voice_map.get(profile) or getattr(self.cfg, "elevenlabs_voice_id", "") or ""

    @property
    def model_id(self) -> str:
        return getattr(self.cfg, "elevenlabs_model_id", "eleven_v4_turbo")

    def status(self) -> Dict[str, Any]:
        """Credential-free readiness summary (safe for health/diagnostics)."""
        return {
            "selected_provider": getattr(self.cfg, "tts_provider", PROVIDER_PIPER),
            "api_key_configured": bool(self._api_key()),
            "default_voice_configured": bool(getattr(self.cfg, "elevenlabs_voice_id", "")),
            "customer_data_approved": bool(getattr(self.cfg, "elevenlabs_customer_data_approved", False)),
            "model_id": self.model_id,
            "breaker": self.breaker.state,
        }

    # ---- gate
    def _gate(self, text: str, tenant: str, profile: str, synthetic: bool) -> Optional[str]:
        if getattr(self.cfg, "tts_provider", PROVIDER_PIPER) != PROVIDER_ELEVENLABS:
            return "provider_not_selected"
        if not self._api_key():
            return "not_configured"
        if not synthetic and not getattr(self.cfg, "elevenlabs_customer_data_approved", False):
            return "data_processing_not_approved"
        if not self.voice_id_for(profile):
            return "voice_not_configured"
        if len(text) > MAX_CHARS_PER_REQUEST:
            return "text_too_long"
        if not self.breaker.allow():
            return "circuit_open"
        return None

    def _local(self, text: str, language: str, reason: Optional[str], t0: float) -> SynthesisResult:
        if reason and reason != "provider_not_selected":
            self.meter.note_fallback(reason)
            logger.info("TTS served by Piper (reason=%s)", reason)
        if self._local_synth is not None:
            pcm, rate, voice = self._local_synth(text, language)
        else:
            from src.backend.voice.speech_engines import TextToSpeechEngine
            pcm, rate, voice = TextToSpeechEngine.synthesize(text, language)
        return SynthesisResult(pcm, rate, voice, PROVIDER_PIPER, None, len(text), None,
                               round((time.perf_counter() - t0) * 1000.0, 1), reason,
                               language in APPROXIMATE_LANGS)

    # ---- request building
    def _request(self, text: str, language: str, profile: str) -> Tuple[str, Dict[str, str], Dict[str, str], Dict[str, Any]]:
        prof = VOICE_PROFILES.get(profile, VOICE_PROFILES[DEFAULT_PROFILE])
        fmt = getattr(self.cfg, "elevenlabs_output_format", "pcm_16000")
        path = f"/v1/text-to-speech/{self.voice_id_for(profile)}/stream"
        headers = {"xi-api-key": self._api_key(), "Content-Type": "application/json"}
        body: Dict[str, Any] = {"text": text, "model_id": self.model_id,
                                "voice_settings": prof.voice_settings()}
        code = APP_LANG_TO_EL.get(language)
        if code:
            body["language_code"] = code
        return path, headers, {"output_format": fmt}, body

    @staticmethod
    def _rate_of(fmt: str) -> int:
        try:
            return int(fmt.split("_")[1])
        except (IndexError, ValueError):
            return 16000

    def _check_status(self, status: int) -> None:
        if status != 200:
            raise ProviderError(_sanitize(status), status=status,
                                retryable=status in _RETRYABLE_STATUS, fatal=status in _FATAL_STATUS)

    def _backoff(self, attempt: int) -> float:
        return min(1.0, 0.2 * (2 ** attempt)) * (0.5 + random.random() / 2)

    def _http(self) -> httpx.Client:
        with self._client_lock:
            if self._client is None:
                self._client = httpx.Client(
                    base_url=getattr(self.cfg, "elevenlabs_base_url", "https://api.elevenlabs.io"),
                    timeout=httpx.Timeout(getattr(self.cfg, "elevenlabs_timeout_seconds", 8.0), connect=3.0),
                    limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
                    transport=self._transport)
            return self._client

    # ---- finishing
    def _finish(self, tenant: str, chars: int, pcm: bytes, rate: int) -> None:
        self.meter.commit(tenant, chars, len(pcm) / 2 / rate * 1000.0, self.model_id)
        self.breaker.success()

    def _fail(self, tenant: str, chars: int, err: ProviderError) -> None:
        self.meter.release(tenant, chars, error=True)
        # 4xx other than credential/billing are request problems, not provider health problems.
        if err.retryable or err.fatal or err.status is None:
            self.breaker.failure(fatal=err.fatal)
        else:
            self.breaker.release_probe()

    # ---- sync path (threads: audio bridge, REST voice turns)
    def synthesize(self, text: str, language: str = "fr-FR", *, tenant_id: str = "-",
                   profile: str = DEFAULT_PROFILE, synthetic: bool = False) -> SynthesisResult:
        t0 = time.perf_counter()
        reason = self._gate(text, tenant_id, profile, synthetic)
        if reason:
            return self._local(text, language, reason, t0)
        key = hashlib.sha256(f"{tenant_id}|{profile}|{language}|{text}".encode()).hexdigest()
        with self._inflight_lock:
            existing = self._inflight.get(key)
            if existing is None:
                mine: Optional[Future] = Future()
                self._inflight[key] = mine
            else:
                mine = None
        if existing is not None:  # identical request already running: share its audio
            self.breaker.release_probe()
            try:
                return existing.result(timeout=getattr(self.cfg, "elevenlabs_timeout_seconds", 8.0) * 2)
            except Exception:  # noqa: BLE001
                return self._local(text, language, "coalesced_request_failed", t0)
        try:
            result = self._synthesize_remote(text, language, tenant_id, profile, t0)
            mine.set_result(result)
            return result
        except BaseException as exc:  # noqa: BLE001
            mine.set_exception(exc)
            raise
        finally:
            with self._inflight_lock:
                self._inflight.pop(key, None)

    def _synthesize_remote(self, text: str, language: str, tenant: str, profile: str, t0: float) -> SynthesisResult:
        refused = self.meter.reserve(tenant, len(text))
        if refused:
            self.breaker.release_probe()
            return self._local(text, language, refused, t0)
        if not self._slots.acquire(blocking=False):
            self.meter.release(tenant, len(text), error=False)
            self.breaker.release_probe()
            return self._local(text, language, "provider_busy", t0)
        try:
            path, headers, params, body = self._request(text, language, profile)
            rate = self._rate_of(params["output_format"])
            last: Optional[ProviderError] = None
            for attempt in range(1 + max(0, getattr(self.cfg, "elevenlabs_max_retries", 1))):
                chunks, ttfb, started = [], None, time.perf_counter()
                try:
                    with self._http().stream("POST", path, params=params, headers=headers, json=body) as resp:
                        self._check_status(resp.status_code)
                        for part in resp.iter_bytes():
                            if ttfb is None:
                                ttfb = (time.perf_counter() - started) * 1000.0
                            chunks.append(part)
                    pcm = b"".join(chunks)
                    if not pcm:
                        raise ProviderError("empty_audio", retryable=True)
                    self._finish(tenant, len(text), pcm, rate)
                    return SynthesisResult(pcm, rate, f"elevenlabs:{self.model_id}", PROVIDER_ELEVENLABS,
                                           self.model_id, len(text), round(ttfb or 0.0, 1),
                                           round((time.perf_counter() - t0) * 1000.0, 1), None,
                                           language in APPROXIMATE_LANGS)
                except ProviderError as err:
                    last = err
                except httpx.HTTPError as exc:
                    last = ProviderError(_sanitize(None, exc), retryable=True)
                if not last.retryable:
                    break
                if attempt < getattr(self.cfg, "elevenlabs_max_retries", 1):
                    time.sleep(self._backoff(attempt))
            assert last is not None
            self._fail(tenant, len(text), last)
            logger.warning("ElevenLabs synthesis failed (%s); falling back to Piper", last.reason)
            return self._local(text, language, f"provider_error:{last.reason}", t0)
        finally:
            self._slots.release()

    # ---- async path (event loop: StreamingTTSSynthesizer) with true mid-stream cancellation
    async def synthesize_async(self, text: str, language: str = "fr-FR", *, tenant_id: str = "-",
                               profile: str = DEFAULT_PROFILE, synthetic: bool = False,
                               cancel_event: Optional[asyncio.Event] = None) -> Optional[SynthesisResult]:
        """Returns None if cancelled (barge-in/disconnect): no audio from a cancelled turn escapes."""
        t0 = time.perf_counter()
        cancel = cancel_event or asyncio.Event()
        reason = self._gate(text, tenant_id, profile, synthetic)
        if reason:
            return await self._local_async(text, language, reason, t0, cancel)
        refused = self.meter.reserve(tenant_id, len(text))
        if refused:
            self.breaker.release_probe()
            return await self._local_async(text, language, refused, t0, cancel)
        if not self._slots.acquire(blocking=False):
            self.meter.release(tenant_id, len(text), error=False)
            self.breaker.release_probe()
            return await self._local_async(text, language, "provider_busy", t0, cancel)
        try:
            path, headers, params, body = self._request(text, language, profile)
            rate = self._rate_of(params["output_format"])
            last: Optional[ProviderError] = None
            retries = max(0, getattr(self.cfg, "elevenlabs_max_retries", 1))
            async with httpx.AsyncClient(
                    base_url=getattr(self.cfg, "elevenlabs_base_url", "https://api.elevenlabs.io"),
                    timeout=httpx.Timeout(getattr(self.cfg, "elevenlabs_timeout_seconds", 8.0), connect=3.0),
                    transport=self._async_transport) as client:
                for attempt in range(1 + retries):
                    chunks, ttfb, started = [], None, time.perf_counter()
                    try:
                        async with client.stream("POST", path, params=params, headers=headers, json=body) as resp:
                            self._check_status(resp.status_code)
                            async for part in resp.aiter_bytes():
                                if cancel.is_set():  # barge-in: leaving the context closes the stream
                                    self.meter.release(tenant_id, len(text), error=False)
                                    self.breaker.release_probe()
                                    return None
                                if ttfb is None:
                                    ttfb = (time.perf_counter() - started) * 1000.0
                                chunks.append(part)
                        pcm = b"".join(chunks)
                        if not pcm:
                            raise ProviderError("empty_audio", retryable=True)
                        if cancel.is_set():
                            self.meter.release(tenant_id, len(text), error=False)
                            self.breaker.release_probe()
                            return None
                        self._finish(tenant_id, len(text), pcm, rate)
                        return SynthesisResult(pcm, rate, f"elevenlabs:{self.model_id}", PROVIDER_ELEVENLABS,
                                               self.model_id, len(text), round(ttfb or 0.0, 1),
                                               round((time.perf_counter() - t0) * 1000.0, 1), None,
                                               language in APPROXIMATE_LANGS)
                    except ProviderError as err:
                        last = err
                    except httpx.HTTPError as exc:
                        last = ProviderError(_sanitize(None, exc), retryable=True)
                    except asyncio.CancelledError:
                        self.meter.release(tenant_id, len(text), error=False)
                        self.breaker.release_probe()
                        raise
                    if not last.retryable:
                        break
                    if attempt < retries:
                        await asyncio.sleep(self._backoff(attempt))
            assert last is not None
            self._fail(tenant_id, len(text), last)
            logger.warning("ElevenLabs synthesis failed (%s); falling back to Piper", last.reason)
            return await self._local_async(text, language, f"provider_error:{last.reason}", t0, cancel)
        finally:
            self._slots.release()

    async def _local_async(self, text: str, language: str, reason: Optional[str], t0: float,
                           cancel: asyncio.Event) -> Optional[SynthesisResult]:
        if cancel.is_set():
            return None
        res = await asyncio.to_thread(self._local, text, language, reason, t0)
        return None if cancel.is_set() else res


_service: Optional[SpeechSynthesisService] = None
_service_lock = threading.Lock()


def get_speech_service() -> SpeechSynthesisService:
    """Process-wide service (one breaker / meter / concurrency pool per process)."""
    global _service
    with _service_lock:
        if _service is None:
            _service = SpeechSynthesisService()
        return _service


def reset_speech_service() -> None:
    """Test hook: drop the cached service so new settings take effect."""
    global _service
    with _service_lock:
        _service = None
