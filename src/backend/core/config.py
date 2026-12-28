"""
Backend System Configuration & Security Environment Settings.
"""
from typing import List, Literal
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # C13: a refused configuration must never echo raw values (credentials) into startup logs.
        hide_input_in_errors=True,
    )

    # Server & Environment
    environment: str = Field(default="development")
    log_level: str = Field(default="INFO")
    app_port: int = Field(default=8000)
    app_host: str = Field(default="127.0.0.1")  # containers bind explicitly (uvicorn --host)
    cors_allowed_origins: str = Field(default="http://localhost:3000,http://127.0.0.1:3000")

    # Database
    database_url: str = Field(
        default="sqlite+aiosqlite:///./sales_ai_dev.db",
        description="Async database connection string"
    )
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "sales_ai_db"
    postgres_user: str = "postgres"
    postgres_password: str = "postgres_dev_password_change_in_prod"
    # Connections one process may open (kept open + extra under load). API 20 and worker 5 stay within the 25 that
    # the DatabaseConnectionsHigh alert allows; docker-compose.stack.yml gives the worker its smaller share.
    database_pool_size: int = Field(default=10, ge=1)
    database_max_overflow: int = Field(default=10, ge=0)

    # Redis
    # C14: 127.0.0.1, not "localhost": on Windows "localhost" tries ::1 first and Docker publishes Redis on IPv4 only,
    # so each connect stalled ~2 s and the rate limiter's 0.5 s connect timeout never succeeded (fail_closed => 503).
    redis_url: str = "redis://127.0.0.1:6379/0"
    redis_password: str = "redis_dev_password"

    # Security & Tokens
    jwt_secret_key: str = Field(
        default="dev_jwt_secret_key_minimum_32_characters_random_change_in_prod",
        min_length=32
    )
    # Tokens are RS256 with rotating keys (core/signing_keys.py, ADR-011). jwt_secret_key now
    # only derives the key that encrypts private signing keys at rest.
    jwt_algorithm: str = "RS256"
    jwt_issuer: str = "sales-ai-platform"
    jwt_audience: str = "sales-ai-api"
    jwt_key_rotation_days: int = Field(default=30, ge=1, le=365)
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    enforce_mfa_for_managers: bool = True
    mfa_encryption_key: str = Field(
        default="sales_ai_mfa_dev_master_key_32_bytes_min_length_secret!",
        min_length=32,
        description="Master key used to encrypt TOTP MFA seeds at rest"
    )

    # S3 Object Storage
    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key: str = "minio_dev_access_key"
    s3_secret_key: str = "minio_dev_secret_key"
    s3_bucket_documents: str = "sales-ai-documents"
    s3_bucket_recordings: str = "sales-ai-recordings"

    # Data Retention
    data_retention_days_audio: int = 90
    data_retention_days_transcripts: int = 365
    pii_redaction_enabled: bool = True

    # Omnichannel Webhooks & Integrations
    whatsapp_webhook_secret: str = "dev_whatsapp_webhook_secret_change_in_prod"
    whatsapp_verify_token: str = "dev_whatsapp_verify_token_12345"
    email_webhook_secret: str = "dev_email_webhook_secret_change_in_prod"
    voice_telephony_secret: str = "dev_telephony_secret_change_in_prod"
    # Signs web chat session tokens (core/webchat_tokens.py). Server-only despite its name: it must never
    # appear in a page, a widget or a response.
    webchat_shared_token: str = Field(default="dev_webchat_token_change_in_prod", min_length=32)
    webchat_session_ttl_seconds: int = Field(default=3600, ge=60, le=86400)

    # Attachment scanning (control 21, core/attachment_scanner.py). disabled: every file stays quarantined.
    # clamd has no authentication or encryption: keep it on a private network or a unix socket.
    attachment_scanner_mode: Literal["disabled", "clamd"] = "disabled"
    clamd_host: str = "127.0.0.1"
    clamd_port: int = Field(default=3310, ge=1, le=65535)
    clamd_socket_path: str = ""  # set = unix socket instead of TCP
    clamd_timeout_seconds: float = Field(default=10.0, gt=0, le=60)

    # Payments: development-only fallback. Production secrets are stored per tenant in
    # tenant_channel_integrations (channel_type 'PAYMENT_<PROVIDER>').
    payment_webhook_secret: str = "dev_payment_webhook_secret_change_in_prod"
    payment_webhook_tolerance_seconds: int = 300

    # Signs short-lived customer voice session tokens (tenant + session binding).
    voice_session_secret: str = Field(
        default="dev_voice_session_signing_secret_change_in_prod_32b",
        min_length=32
    )
    voice_session_token_ttl_seconds: int = 3600
    # Live voice streams: closed after this long without a message from the client (never during a turn), and
    # limited per user and per tenant.
    voice_ws_idle_timeout_seconds: float = Field(default=180.0, gt=0)
    voice_ws_max_per_user: int = Field(default=5, ge=1)
    voice_ws_max_per_tenant: int = Field(default=50, ge=1)

    # Encrypts integration credentials (channel/payment/carrier webhook secrets) at rest (F-30).
    integration_secret_key: str = Field(default="dev_integration_secret_encryption_key_change_in_prod", min_length=32)
    # Development-only fallback for carrier webhooks; tenants register their own secret (CARRIER_<CODE>).
    carrier_webhook_secret: str = "dev_carrier_webhook_secret_change_in_prod"

    # Local speech engines (F-15): faster-whisper on CPU and Piper voices stored outside the repo.
    stt_model_size: str = "small"
    stt_compute_type: str = "int8"
    # CTranslate2 intra-op threads for CPU ASR; 0 = library default (4). 8 measured ~4 % faster on the i7-13620H
    # (ssi_asr_config_benchmark.json) but competes with the LLM host process, so it stays opt-in.
    stt_cpu_threads: int = Field(default=0, ge=0, le=32)
    # Whisper without segment times: about 2 % faster, but it changed 5 of 25 transcripts (mean WER 0.292 -> 0.300,
    # evidence/commercial/c16_ops_latency_qa/c04_asr.json), so it stays off.
    stt_without_timestamps: bool = False
    # C16: Piper speaks the first clause of a long first sentence while the rest is synthesized. The whole sentence
    # is verified first; only already-verified text is split.
    tts_first_clause_split: bool = True
    piper_voices_dir: str = Field(default_factory=lambda: __import__("os").path.join(
        __import__("os").environ.get("LOCALAPPDATA", __import__("os").path.expanduser("~/.local/share")), "sales-ai", "piper-voices"))

    # Commercial speech synthesis (Priority A). ElevenLabs is an external provider: the key is
    # server-side only (SecretStr, never logged). Piper stays the local fallback.
    tts_provider: str = "piper"  # piper | elevenlabs
    elevenlabs_api_key: SecretStr = SecretStr("")
    elevenlabs_model_id: str = "eleven_v4_turbo"
    elevenlabs_voice_id: str = ""
    elevenlabs_voice_map_json: str = ""  # optional {"b2b_sales": "<voice id>", ...}
    elevenlabs_base_url: str = "https://api.elevenlabs.io"
    elevenlabs_output_format: str = "pcm_16000"
    elevenlabs_timeout_seconds: float = Field(default=8.0, gt=0)
    elevenlabs_max_retries: int = Field(default=1, ge=0, le=3)
    elevenlabs_max_concurrency: int = Field(default=2, ge=1)
    elevenlabs_breaker_threshold: int = Field(default=3, ge=1)
    elevenlabs_breaker_cooldown_seconds: float = Field(default=30.0, gt=0)
    # Daily (UTC) character quotas; 0 disables the check. Estimated, not provider billing.
    elevenlabs_tenant_char_quota: int = Field(default=20000, ge=0)
    elevenlabs_global_char_quota: int = Field(default=100000, ge=0)
    # redis = shared across workers/restarts, fail-closed if Redis is down (default); memory = single process only.
    elevenlabs_quota_backend: str = "redis"
    # Fail-closed: real customer text is only sent to ElevenLabs after the owner has verified the
    # provider's data-processing, retention and commercial-licence terms and sets this to true.
    elevenlabs_customer_data_approved: bool = False

    # Signs public quote acceptance/rejection links (F-14).
    quote_link_secret: str = Field(default="dev_quote_link_signing_secret_change_in_prod_32b", min_length=32)
    quote_link_ttl_days: int = 45

    # Load the primary LLM at startup so the first customer turn does not pay the
    # measured ~15-40 s cold start (F-16).
    ai_warmup_on_startup: bool = False
    # Non-blocking LLM warm-up when a live voice session starts (fail-open if Ollama is offline; skipped in pytest).
    voice_warmup_llm_on_session_start: bool = True
    # Delay before emitting a WebSocket TURN_THINKING cue during a slow LLM turn (fast turns emit 0 extra frames).
    voice_thinking_cue_delay_ms: int = Field(default=1100, ge=200, le=10000)

    # F-26: operator token for GET /metrics (Prometheus scrape). Required outside
    # development; in development /metrics is open on the loopback interface.
    metrics_token: str = ""
    # Written by scripts/ops/scheduled_backup.py, read by /metrics (backup age). Missing file = "never backed up".
    backup_status_file: str = "backups/ops/status/status.json"

    # F-29: what the shared rate limiter does when Redis is unreachable (see
    # core/rate_limit.py and docs/security/RATE_LIMIT_POLICY.md).
    #   fail_closed  - sensitive operations (authentication, call admission) are refused
    #                  with 503 / busy until Redis is back. Default outside development.
    #   local_strict - per-process counters, each process enforcing limit / processes, so
    #                  the total across all processes never exceeds the configured limit.
    # Empty = derived from the environment (development/test: local_strict).
    rate_limit_redis_failure_policy: str = ""
    # Number of API processes sharing the limits (all replicas x workers); used by local_strict.
    rate_limit_local_processes: int = Field(default=1, ge=1)
    # General per-tenant API rate limit (F-29 completion, Phase C02).
    api_rate_limit_per_tenant_per_minute: int = Field(default=600, ge=1)
    api_rate_limit_window_seconds: int = Field(default=60, ge=1)

    @property
    def effective_rate_limit_policy(self) -> str:
        policy = (self.rate_limit_redis_failure_policy or "").strip().lower()
        if policy in ("fail_closed", "local_strict"):
            return policy
        return "local_strict" if self.is_development else "fail_closed"

    # Peripheral n8n outbound signing secret.
    n8n_webhook_secret: str = "dev_n8n_webhook_secret_change_in_prod"

    # ------------------------------------------------------------------ C13 external providers
    # One mode per channel (see src/backend/integrations/providers/base.py, ProviderMode):
    #   disabled  - nothing is sent; outbox events fail closed and dead-letter
    #   simulator - in-process fake, development only; recorded as SIMULATED, never SENT
    #   adapter   - the real HTTP/SMTP client against a configured endpoint (local wire lab), development only
    #   sandbox   - the provider's own test environment: owner credentials + <channel>_owner_activated
    #   live      - the production provider: owner credentials + <channel>_owner_activated
    # Outside development only sandbox/live (or disabled) are accepted. Credentials are SecretStr:
    # never logged, never serialized.
    payment_provider_mode: str = "simulator"  # the historical behaviour: simulated sandbox intents
    payment_api_base_url: str = "https://api.stripe.com"
    payment_api_key: SecretStr = SecretStr("")
    payment_owner_activated: bool = False
    whatsapp_provider_mode: str = "disabled"
    whatsapp_api_base_url: str = "https://graph.facebook.com"
    whatsapp_api_version: str = "v21.0"
    whatsapp_api_token: SecretStr = SecretStr("")
    whatsapp_phone_number_id: str = ""
    whatsapp_owner_activated: bool = False
    sms_provider_mode: str = "disabled"
    sms_api_base_url: str = "https://api.twilio.com"
    twilio_account_sid: str = ""
    twilio_auth_token: SecretStr = SecretStr("")
    sms_from_number: str = ""
    sms_owner_activated: bool = False
    email_provider_mode: str = "disabled"
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_security: str = "starttls"  # starttls | ssl | none (none: local wire lab only)
    smtp_from_address: str = ""
    email_owner_activated: bool = False
    n8n_provider_mode: str = "disabled"
    n8n_webhook_url: str = ""
    n8n_api_key: SecretStr = SecretStr("")
    n8n_owner_activated: bool = False
    # Shared outbound resilience policy (per provider client).
    provider_connect_timeout_seconds: float = Field(default=3.0, gt=0, le=30)
    provider_read_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    provider_max_retries: int = Field(default=2, ge=0, le=5)
    provider_retry_after_cap_seconds: float = Field(default=60.0, gt=0, le=3600)
    provider_breaker_threshold: int = Field(default=3, ge=1)
    provider_breaker_cooldown_seconds: float = Field(default=30.0, gt=0)
    # Signed relay webhooks (email inbound / email delivery events): timestamp tolerance.
    webhook_relay_tolerance_seconds: int = Field(default=300, ge=30, le=900)
    # Public base URL the providers call back on (signature URLs behind a proxy, Twilio StatusCallback).
    public_webhook_base_url: str = ""

    # Commercial-to-Academic MLOps integration bridge (Phase C01).
    # Empty by default -> fail closed (503) until explicitly configured.
    # mlops_tenant_keys format: "selia_tenant_id=academic_api_key,other_tenant=other_key"
    mlops_service_url: str = ""
    mlops_tenant_keys: str = ""
    mlops_admin_api_key: str = ""
    mlops_request_timeout_seconds: float = Field(default=15.0, ge=1.0, le=60.0)
    # C12: per-tenant keys for the commercial /commercial/* routes are HMAC-derived from this secret
    # (shared only with the isolated commercial stack). Empty -> tenant-scoped ML fails closed (503).
    commercial_ml_tenant_key_secret: str = ""
    commercial_ml_train_timeout_seconds: float = Field(default=180.0, ge=10.0, le=900.0)
    # SSI-06: periodic post-call recovery for calls whose end event never arrived (0 disables)
    post_call_recovery_interval_seconds: float = Field(default=120.0, ge=0.0, le=3600.0)
    # Task 02: prevent commercial deployments from accidentally mutating the frozen
    # academic demonstration service on port 8090 unless explicitly permitted in dev.
    mlops_allow_academic_demo_port: bool = False

    # Phase C05: Local Asterisk AudioSocket TCP media bridge (disabled by default in tests).
    audiosocket_enabled: bool = False
    audiosocket_host: str = "127.0.0.1"
    audiosocket_port: int = 9092
    audiosocket_default_tenant_id: str = ""
    # DTMF language IVR (C05 extension): off unless enabled here AND on the tenant's telephony row (migration 026).
    audiosocket_language_ivr: bool = False
    # C14: bound on one caller turn (handler call, and each streamed reply chunk). On expiry the turn is
    # cancelled, the call stays up and the caller hears a short localized "please repeat / press 0" prompt.
    audiosocket_turn_timeout_seconds: float = Field(default=18.0, gt=0, le=120)

    @property
    def cors_origins_list(self) -> List[str]:
        return [o.strip() for o in self.cors_allowed_origins.split(",") if o.strip()]

    @property
    def is_development(self) -> bool:
        return self.environment.lower() in DEVELOPMENT_ENVIRONMENTS

    @model_validator(mode="after")
    def _reject_insecure_defaults_outside_development(self) -> "Settings":
        """
        F-10: Committed development defaults must never reach a non-development deployment.
        Fails startup when any secret still equals its committed default, or when the
        database is SQLite (no Row-Level Security).
        """
        invalid_modes = [
            f"{ch}_provider_mode={getattr(self, f'{ch}_provider_mode')!r}"
            for ch in PROVIDER_CHANNELS
            if getattr(self, f"{ch}_provider_mode") not in PROVIDER_MODES
        ]
        if invalid_modes:
            raise ValueError(f"Unknown provider mode: {', '.join(invalid_modes)} (expected one of {PROVIDER_MODES})")
        if self.is_development:
            return self
        problems = [
            name for name in SECRET_FIELDS
            if getattr(self, name) == type(self).model_fields[name].default
        ]
        if len(self.metrics_token) < 24:
            problems.append("metrics_token (set a random token of at least 24 characters)")
        if self.database_url.startswith("sqlite"):
            problems.append("database_url (SQLite has no Row-Level Security)")
        problems.extend(provider_configuration_problems(self))
        if problems:
            raise ValueError(
                f"Refusing to start in environment '{self.environment}': insecure default "
                f"configuration for {', '.join(problems)}. Provide real values via environment/secret store."
            )
        return self


DEVELOPMENT_ENVIRONMENTS = {"development", "dev", "test", "testing", "local"}

SECRET_FIELDS = (
    "postgres_password", "redis_password", "jwt_secret_key", "mfa_encryption_key",
    "s3_access_key", "s3_secret_key", "whatsapp_webhook_secret", "whatsapp_verify_token",
    "email_webhook_secret", "voice_telephony_secret", "webchat_shared_token",
    "payment_webhook_secret", "voice_session_secret", "n8n_webhook_secret", "quote_link_secret",
    "integration_secret_key", "carrier_webhook_secret",
)

# C13: provider channels and their modes (see Settings, "C13 external providers").
PROVIDER_CHANNELS = ("payment", "whatsapp", "sms", "email", "n8n")
PROVIDER_MODES = ("disabled", "simulator", "adapter", "sandbox", "live")
# Credentials a channel needs in sandbox/live mode. Unlike SECRET_FIELDS these are checked only
# when the channel is enabled, so a deployment without (say) SMS does not need Twilio secrets.
PROVIDER_REQUIRED_FIELDS = {
    "payment": ("payment_api_key", "payment_api_base_url"),
    "whatsapp": ("whatsapp_api_token", "whatsapp_phone_number_id", "whatsapp_api_base_url"),
    "sms": ("twilio_account_sid", "twilio_auth_token", "sms_from_number", "sms_api_base_url"),
    "email": ("smtp_host", "smtp_username", "smtp_password", "smtp_from_address"),
    "n8n": ("n8n_webhook_url", "n8n_api_key"),
}
_PLACEHOLDER_MARKERS = ("dev_placeholder", "change_in_prod", "<", "example.invalid")


def _plain(value) -> str:
    return value.get_secret_value() if isinstance(value, SecretStr) else str(value or "")


def provider_configuration_problems(cfg: "Settings") -> List[str]:
    """
    C13 production guard. Outside development a channel must be disabled, or in sandbox/live
    mode with owner activation, non-placeholder credentials and https endpoints. The simulator
    and the local adapter wire lab are development-only. Messages name fields, never values.
    """
    problems: List[str] = []
    for ch in PROVIDER_CHANNELS:
        mode = getattr(cfg, f"{ch}_provider_mode")
        if mode == "disabled":
            continue
        if mode in ("simulator", "adapter"):
            problems.append(f"{ch}_provider_mode ({mode} is development-only; use sandbox, live or disabled)")
            continue
        if not getattr(cfg, f"{ch}_owner_activated"):
            problems.append(f"{ch}_owner_activated (owner activation required for {mode} mode)")
        for field in PROVIDER_REQUIRED_FIELDS[ch]:
            value = _plain(getattr(cfg, field)).strip()
            if not value or any(m in value for m in _PLACEHOLDER_MARKERS):
                problems.append(f"{field} (missing or placeholder for {ch} {mode} mode)")
            elif field.endswith(("_base_url", "_webhook_url")) and not value.startswith("https://"):
                problems.append(f"{field} (https required for {ch} {mode} mode)")
        if ch == "email" and cfg.smtp_security not in ("starttls", "ssl"):
            problems.append("smtp_security (starttls or ssl required outside development)")
    return problems

settings = Settings()
