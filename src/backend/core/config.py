"""
Backend System Configuration & Security Environment Settings.
"""
from typing import List
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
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

    # Redis
    redis_url: str = "redis://localhost:6379/0"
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
    webchat_shared_token: str = "dev_webchat_token_change_in_prod"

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
    # measured ~15 s cold start (F-16).
    ai_warmup_on_startup: bool = False

    # F-26: operator token for GET /metrics (Prometheus scrape). Required outside
    # development; in development /metrics is open on the loopback interface.
    metrics_token: str = ""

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

settings = Settings()
