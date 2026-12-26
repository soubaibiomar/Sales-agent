"""
FastAPI Application Entry Point.
Configures:
- Strict security headers (HSTS, CSP, X-Frame-Options, X-Content-Type-Options).
- CORS policies with explicit origin allowlists.
- Sanitized exception handling with correlation ID tracing.
- Health and readiness endpoints.
- API v1 routers for Auth, Tenancy, Users, and Audit.
"""
import logging
import uuid
import os
from fastapi import FastAPI, Request, status
import hmac
from fastapi.responses import JSONResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from src.backend.core.config import settings
from contextlib import asynccontextmanager
from src.backend.core.database import init_db, assert_rls_enforced_connection
from src.backend.core.operations import configure_logging, MetricsMiddleware, readiness, render_metrics
from src.backend.core.ops_metrics import refresh_operational_gauges
from src.backend.api.auth import router as auth_router
from src.backend.api.tenants import router as tenants_router
from src.backend.api.users import router as users_router
from src.backend.api.audit import router as audit_router
from src.backend.api.channels import router as channels_router
from src.backend.api.inbox import router as inbox_router
from src.backend.api.crm import router as crm_router
from src.backend.api.catalog import router as catalog_router
from src.backend.api.quotes import router as quotes_router
from src.backend.api.approvals import router as approvals_router
from src.backend.api.inventory import router as inventory_router
from src.backend.api.orders import router as orders_router
from src.backend.api.payments import router as payments_router
from src.backend.api.invoices import router as invoices_router
from src.backend.api.procurement import router as procurement_router
from src.backend.api.logistics import router as logistics_router
from src.backend.api.support import router as support_router
from src.backend.api.scheduling import router as scheduling_router
from src.backend.api.voice import router as voice_router
from src.backend.api.workflows import router as workflows_router
from src.backend.api.notifications import router as notifications_router
from src.backend.api.integrations import router as integrations_router
from src.backend.api.ai_governance import router as ai_governance_router
from src.backend.api.agent_ecosystem import router as agent_ecosystem_router
from src.backend.api.analytics import router as analytics_router
from src.backend.api.observability import router as observability_router
from src.backend.api.saas_admin import router as saas_router
from src.backend.api.mlops_bridge import router as mlops_bridge_router
from src.backend.api.telephony_admin import router as telephony_admin_router
from src.backend.api.sales_playbooks import router as sales_playbooks_router
from src.backend.api.sales_intel import router as sales_intel_router

configure_logging()
logger = logging.getLogger("SalesAI.API")

class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        # Extract or inject correlation ID
        correlation_id = request.headers.get("X-Correlation-ID") or str(uuid.uuid4())
        
        response = await call_next(request)
        
        # Inject standard security headers
        response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains; preload"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        # F-20: strict CSP compatible with the migrated frontend - no inline or eval'd
        # script at all; only static style="" attributes are tolerated (style-src-attr).
        # blob:/data: media is needed to play synthesized voice replies.
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; style-src-attr 'unsafe-inline'; "
            "img-src 'self' data:; media-src 'self' blob: data:; font-src 'self'; connect-src 'self'; "
            "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
        )
        response.headers["Permissions-Policy"] = "microphone=(self), camera=(), geolocation=()"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        # Frontend assets are revalidated on every load (cheap 304 via ETag) so a deploy
        # never leaves users on a stale mix of old scripts and new pages.
        if request.url.path.startswith("/app/") and "Cache-Control" not in response.headers:
            response.headers["Cache-Control"] = "no-cache"
        response.headers["X-Correlation-ID"] = correlation_id
        
        return response

@asynccontextmanager
async def lifespan(_app: FastAPI):
    configure_logging()  # again, after uvicorn installed its own handlers
    # F-09: never serve traffic on a connection that silently bypasses tenant RLS.
    warning = await assert_rls_enforced_connection()
    if warning:
        logger.warning(f"[SECURITY] {warning}")
    if settings.ai_warmup_on_startup:
        import asyncio
        from src.ai.providers.ollama_provider import OllamaProvider
        asyncio.create_task(OllamaProvider().warm_up())
    # RS256 signing keys (ADR-011): loaded from PostgreSQL, refreshed every minute so a
    # rotation or revocation done by any process reaches every worker.
    import asyncio as _asyncio
    from src.backend.core.signing_keys import keyring, refresh_loop
    try:
        await keyring.load()
    except Exception as exc:  # noqa: BLE001
        if not settings.is_development:
            raise RuntimeError(f"cannot load RS256 signing keys: {exc}") from exc
        logger.warning(f"signing keys not loaded from the database ({exc}); development ephemeral key in use")
    # C13: out-of-band caller OTP over the configured SMS provider; without an enabled
    # (non-simulator) SMS provider the fail-closed default stays registered.
    try:
        from src.backend.integrations.providers.registry import register_configured_otp_delivery
        if register_configured_otp_delivery():
            logger.info("caller OTP delivery: SMS provider registered")
    except Exception as exc:  # noqa: BLE001 - a misconfigured provider must not take the API down
        logger.error(f"caller OTP delivery not registered ({type(exc).__name__}); verification stays fail-closed")
    stop = _asyncio.Event()
    refresher = _asyncio.create_task(refresh_loop(stop))
    audiosocket_server = None

    def _language_ivr_kwargs(cfg) -> dict:
        if not cfg.audiosocket_language_ivr:
            return {}
        from src.backend.voice.language_ivr import (IvrPromptCache, load_tenant_ivr_config,
                                                    make_language_selection_hook)
        from src.backend.voice.language_ivr import IvrConfig
        prompts = IvrPromptCache()
        # Cold Piper synthesis of the menu takes seconds per voice (measured 1-10 s per segment): warm the
        # default menu and disclosures in the background so the first caller does not wait for it.
        _asyncio.get_running_loop().run_in_executor(None, prompts.warm, IvrConfig(enabled=True))
        return {"ivr_config_loader": load_tenant_ivr_config, "ivr_prompts": prompts,
                "on_language_selected": make_language_selection_hook()}

    if settings.audiosocket_enabled and settings.audiosocket_default_tenant_id:
        from src.backend.voice.audiosocket_bridge import AudioSocketServer, build_selia_audiosocket_turn_handler
        audiosocket_server = AudioSocketServer(
            host=settings.audiosocket_host,
            port=settings.audiosocket_port,
            default_tenant_id=settings.audiosocket_default_tenant_id,
            turn_handler=build_selia_audiosocket_turn_handler(),
            warm_timeout_prompts=True,  # C14: the per-turn deadline's spoken fallback is ready before calls
            **_language_ivr_kwargs(settings),
            on_call_end=__import__("src.backend.sales_intel.post_call", fromlist=["x"]).make_audiosocket_call_end_hook(),
        )
        await audiosocket_server.start()
    recovery = None
    if settings.post_call_recovery_interval_seconds > 0:
        from src.backend.sales_intel.post_call import recovery_loop
        recovery = _asyncio.create_task(recovery_loop(stop, settings.post_call_recovery_interval_seconds))
    yield
    if recovery is not None:
        recovery.cancel()
        try:
            await recovery
        except (_asyncio.CancelledError, Exception):  # noqa: BLE001 - shutting down
            pass
    if audiosocket_server is not None:
        await audiosocket_server.stop()
    stop.set()
    refresher.cancel()


app = FastAPI(
    title="Sales AI Management Platform API",
    version="1.0.0",
    docs_url="/api/docs" if settings.environment == "development" else None,
    redoc_url=None,
    lifespan=lifespan
)

# Attach Middlewares (the last added is the outermost). The auth brute-force limiter sits
# inside SecurityHeadersMiddleware so its 429 answers carry the same security headers.
from src.backend.core.rate_limit import AuthFailureLimitMiddleware, TenantApiRateLimitMiddleware
app.add_middleware(TenantApiRateLimitMiddleware)
app.add_middleware(AuthFailureLimitMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(MetricsMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"]
)
# Outermost: the web chat widget's two routes have their own per-widget rule, without credentials.
from src.backend.api.webchat_cors import WebChatCorsMiddleware
app.add_middleware(WebChatCorsMiddleware)

# Every 403 is written to the tenant's audit log (control 05).
from src.backend.core.refusal_audit import install_refusal_audit
install_refusal_audit(app)

# Integrity errors are client conflicts, not server faults: a duplicate code/SKU used to
# surface as a 500. Constraint and table names are not echoed.
from sqlalchemy.exc import IntegrityError

@app.exception_handler(IntegrityError)
async def integrity_error_handler(request: Request, exc: IntegrityError):
    pgcode = getattr(getattr(exc, "orig", None), "sqlstate", None) or getattr(getattr(exc, "orig", None), "pgcode", None)
    if pgcode == "23505":
        return JSONResponse(status_code=status.HTTP_409_CONFLICT,
                            content={"detail": "Un élément avec cet identifiant existe déjà."})
    return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        content={"detail": "Données incohérentes : vérifiez les éléments liés et les champs obligatoires."})

# Exception Handler: Mask unhandled exceptions to prevent information disclosure
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    correlation_id = request.headers.get("X-Correlation-ID") or str(uuid.uuid4())
    logger.error(f"Unhandled server error [CID: {correlation_id}]: {str(exc)}", exc_info=True)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "error": "An internal server error occurred.",
            "correlation_id": correlation_id
        },
        # After an unhandled error uvicorn closes the connection. Say so: otherwise the proxy reuses it for the
        # next request, which then fails with 502.
        headers={"Connection": "close"}
    )

# Health & Readiness Probes
@app.get("/health", tags=["Monitoring"])
async def health_check():
    """Liveness: the process is up and serving. Deliberately checks no dependency."""
    return {"status": "ALIVE"}

@app.get("/ready", tags=["Monitoring"])
async def readiness_check():
    """F-26 readiness: real dependency checks; 503 when a required dependency is down."""
    result = await readiness()
    code = status.HTTP_200_OK if result["status"] == "READY" else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(status_code=code, content=result, headers={"Cache-Control": "no-store"})

@app.get("/metrics", tags=["Monitoring"], include_in_schema=False)
async def metrics(request: Request):
    """Prometheus scrape endpoint. Outside development it requires the operator token."""
    expected = settings.metrics_token
    if expected or not settings.is_development:
        supplied = request.headers.get("Authorization", "")
        if not expected or not hmac.compare_digest(supplied.encode(), f"Bearer {expected}".encode()):
            return JSONResponse(status_code=status.HTTP_401_UNAUTHORIZED, content={"error": "unauthorized"})
    await readiness()  # refresh dependency gauges on every scrape
    await refresh_operational_gauges()
    body, content_type = render_metrics()
    return Response(content=body, media_type=content_type)

# Mount Routers
app.include_router(auth_router, prefix="/api/v1")
app.include_router(tenants_router, prefix="/api/v1")
app.include_router(users_router, prefix="/api/v1")
app.include_router(audit_router, prefix="/api/v1")
app.include_router(channels_router, prefix="/api/v1")
app.include_router(inbox_router, prefix="/api/v1")
app.include_router(crm_router, prefix="/api/v1")
app.include_router(catalog_router, prefix="/api/v1")
app.include_router(quotes_router, prefix="/api/v1")
app.include_router(approvals_router, prefix="/api/v1")
app.include_router(inventory_router, prefix="/api/v1")
app.include_router(orders_router, prefix="/api/v1")
app.include_router(payments_router, prefix="/api/v1")
app.include_router(invoices_router, prefix="/api/v1")
app.include_router(procurement_router, prefix="/api/v1")
app.include_router(logistics_router, prefix="/api/v1")
app.include_router(support_router, prefix="/api/v1")
app.include_router(scheduling_router, prefix="/api/v1")
app.include_router(voice_router)
app.include_router(workflows_router)
app.include_router(notifications_router)
app.include_router(integrations_router)
app.include_router(ai_governance_router)
app.include_router(agent_ecosystem_router)
app.include_router(analytics_router, prefix="/api/v1")
app.include_router(observability_router, prefix="/api/v1")
app.include_router(saas_router, prefix="/api/v1")
app.include_router(mlops_bridge_router, prefix="/api/v1")
app.include_router(telephony_admin_router, prefix="/api/v1")
app.include_router(sales_playbooks_router, prefix="/api/v1")
app.include_router(sales_intel_router, prefix="/api/v1")

# Mount Static Frontend
frontend_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "frontend")
if os.path.exists(frontend_dir):
    app.mount("/app", StaticFiles(directory=frontend_dir, html=True), name="frontend")



# --------------------------------------------------------------------------- OIDC discovery
@app.get("/.well-known/jwks.json", include_in_schema=False)
async def jwks_document():
    """Public RS256 keys (active, next, retired-but-verifying). Never private material."""
    from fastapi.responses import JSONResponse
    from src.backend.core.signing_keys import keyring
    await keyring.refresh_if_stale()
    return JSONResponse(keyring.jwks(), headers={"Cache-Control": "public, max-age=300"})


@app.get("/.well-known/openid-configuration", include_in_schema=False)
async def openid_configuration():
    base = settings.jwt_issuer.rstrip("/")
    jwks = f"{base}/.well-known/jwks.json" if base.startswith("https://") else "/.well-known/jwks.json"
    return {"issuer": settings.jwt_issuer, "jwks_uri": jwks,
            "token_endpoint": "/api/v1/auth/login", "id_token_signing_alg_values_supported": ["RS256"],
            "token_endpoint_auth_methods_supported": ["none"], "subject_types_supported": ["public"],
            "response_types_supported": ["token"], "claims_supported": [
                "sub", "tenant_id", "email", "roles", "permissions", "mfa_verified", "jti", "fam", "type"]}
