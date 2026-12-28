"""
Commercial-to-Academic MLOps Integration Bridge (Phase C01).

Integrates the isolated academic MLOps predictive service with Selia's
authenticated RS256 user identity, RBAC permissions, step-up MFA, and
server-side tenant resolution:
- Every route requires a verified RS256 SecurityContext (`get_security_context`).
- Client-supplied `X-Tenant-ID` headers are never trusted or forwarded.
- Tenant-to-MLOps API key bindings are resolved strictly server-side from
  `settings.mlops_tenant_keys`.
- Administrative operations (drift simulation, model promotion, model rollback)
  require `ai:manage`, step-up MFA (`ctx.mfa_verified`), and a configured
  `settings.mlops_admin_api_key` (fail-closed 503 if unset).

C12 (commercial predictive intelligence) adds tenant-governed training, a tenant-scoped registry and explainable
inference on the isolated commercial stack (:8092 only, never :8090), see src/backend/ml/service.py:
- every prediction carries `provenance` (tenant_historical | synthetic_bootstrap | heuristic | deterministic),
  model/version/run/dataset fingerprint, an `explanation` and `is_production_conversion_validated: false`;
- train / promote / rollback / governance changes need `ai:manage` + step-up MFA and are audited;
- legacy synthetic routes keep their response keys and gain the additive provenance fields.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Literal, Optional

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.core.auth_middleware import SecurityContext, get_security_context
from src.backend.core.config import settings
from src.backend.core.database import get_db_session
from src.backend.core.policy_service import PolicyService
from src.backend.ml import client as commercial_client
from src.backend.ml import governance as ml_governance
from src.backend.ml import service as ml_service

logger = logging.getLogger("SalesAI.MLOpsBridge")

router = APIRouter(prefix="/mlops", tags=["MLOps Predictive Intelligence"])


def _parse_tenant_bindings() -> Dict[str, str]:
    bindings: Dict[str, str] = {}
    raw = (settings.mlops_tenant_keys or "").strip()
    if not raw:
        return bindings
    for entry in raw.split(","):
        item = entry.strip()
        if not item or "=" not in item:
            continue
        tenant_id, api_key = item.split("=", 1)
        t = tenant_id.strip()
        k = api_key.strip()
        if t and k:
            bindings[t] = k
    return bindings


def _require_mlops_read_access(ctx: SecurityContext) -> None:
    allowed = (
        PolicyService.check_permission(ctx.roles, "ai:copilot")
        or PolicyService.check_permission(ctx.roles, "ai:agents")
        or PolicyService.check_permission(ctx.roles, "crm:read")
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions to access MLOps predictive intelligence.",
        )


def _require_mlops_admin_access(ctx: SecurityContext) -> str:
    if not PolicyService.check_permission(ctx.roles, "ai:manage"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrative MLOps operations require ai:manage permission.",
        )
    if not ctx.mfa_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrative MLOps operations require step-up MFA verification.",
        )
    admin_key = (settings.mlops_admin_api_key or "").strip()
    if not admin_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MLOps administrative integration is not configured (fail-closed).",
        )
    return admin_key


def _resolve_upstream(ctx: SecurityContext) -> tuple[str, str]:
    base_url = (settings.mlops_service_url or "").strip().rstrip("/")
    if not base_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MLOps predictive service URL is not configured.",
        )
    if (
        not settings.is_development
        and not settings.mlops_allow_academic_demo_port
        and (":8090" in base_url)
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Commercial MLOps bridge cannot target the frozen academic demo port (:8090). Use the isolated commercial stack (:8092).",
        )
    bindings = _parse_tenant_bindings()
    api_key = bindings.get(ctx.tenant_id)
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No MLOps tenant credential binding is configured for the authenticated tenant.",
        )
    return base_url, api_key


async def _send_upstream(
    method: str,
    url: str,
    *,
    payload: Optional[Dict[str, Any]],
    params: Optional[Dict[str, Any]],
    headers: Dict[str, str],
) -> httpx.Response:
    async with httpx.AsyncClient(timeout=settings.mlops_request_timeout_seconds) as client:
        return await client.request(
            method,
            url,
            json=payload,
            params=params,
            headers=headers,
        )


async def _proxy_request(
    method: str,
    path: str,
    ctx: SecurityContext,
    *,
    payload: Optional[Dict[str, Any]] = None,
    params: Optional[Dict[str, Any]] = None,
    idempotency_key: Optional[str] = None,
    admin_key: Optional[str] = None,
) -> Dict[str, Any]:
    base_url, tenant_key = _resolve_upstream(ctx)
    headers: Dict[str, str] = {
        "X-API-Key": tenant_key,
        "Accept": "application/json",
    }
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    if admin_key:
        headers["X-Admin-Key"] = admin_key

    url = f"{base_url}{path}"
    try:
        resp = await _send_upstream(
            method,
            url,
            payload=payload,
            params=params,
            headers=headers,
        )
    except httpx.TimeoutException as exc:
        logger.warning("MLOps upstream timeout on %s %s: %s", method, path, type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="MLOps predictive service timed out.",
        ) from exc
    except httpx.HTTPError as exc:
        logger.warning("MLOps upstream unreachable on %s %s: %s", method, path, type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="MLOps predictive service is unreachable.",
        ) from exc

    if resp.status_code >= 400:
        detail: Any
        try:
            body = resp.json()
            detail = body.get("detail", "Upstream MLOps error")
        except Exception:
            detail = f"Upstream MLOps returned HTTP {resp.status_code}"
        raise HTTPException(status_code=resp.status_code, detail=detail)

    return resp.json()


class LeadPredictionProxyRequest(BaseModel):
    lead_id: Optional[str] = None
    estimated_amount_mad: float = Field(..., ge=0)
    discount_pct: float = Field(..., ge=0, le=100)
    interactions_count: int = Field(..., ge=0)
    response_time_hours: float = Field(..., ge=0)
    days_in_stage: int = Field(..., ge=0)
    account_tenure_months: int = Field(..., ge=0)
    has_voice_contact: int = Field(..., ge=0, le=1)
    channel: str
    segment: str
    region: str = "casablanca"


class LeadByIdProxyRequest(BaseModel):
    lead_id: str = Field(..., min_length=1, max_length=128)


class ForecastProxyRequest(BaseModel):
    month_index: int = Field(..., ge=1)
    month_of_year: int = Field(..., ge=1, le=12)
    active_pipeline_mad: float = Field(..., ge=0)
    qualified_leads: int = Field(..., ge=0)
    avg_discount_pct: float = Field(..., ge=0, le=100)
    prev_month_revenue_mad: float = Field(..., ge=0)
    rolling_3m_revenue_mad: float = Field(..., ge=0)


class ChurnProxyRequest(BaseModel):
    account_id: Optional[str] = None
    tenure_months: int = Field(..., ge=0)
    monthly_spend_mad: float = Field(..., ge=0)
    orders_last_90d: int = Field(..., ge=0)
    days_since_last_order: int = Field(..., ge=0)
    support_tickets_90d: int = Field(..., ge=0)
    late_payments_12m: int = Field(..., ge=0)
    avg_csat_score: float = Field(..., ge=0, le=5)
    contract_type: str


class ModelVersionActionRequest(BaseModel):
    version: int = Field(..., ge=1)
    reason: str = Field(default="Commercial admin action", min_length=3, max_length=256)


@router.get("/overview")
async def mlops_overview(
    ctx: SecurityContext = Depends(get_security_context),
    db: AsyncSession = Depends(get_db_session),
):
    _require_mlops_read_access(ctx)
    if commercial_client.is_configured():
        data = await ml_service.overview(db, ctx.tenant_id)
    else:
        data = await _proxy_request("GET", "/overview", ctx)
        data.setdefault("provenance", "synthetic_bootstrap")
        data.setdefault("is_production_conversion_validated", False)
    data["selia_authenticated_user"] = ctx.user_id
    data["selia_tenant_id"] = ctx.tenant_id
    return data


@router.post("/predict/lead")
async def mlops_predict_lead(
    body: LeadPredictionProxyRequest,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    ctx: SecurityContext = Depends(get_security_context),
):
    _require_mlops_read_access(ctx)
    data = await _proxy_request(
        "POST",
        "/predict",
        ctx,
        payload=body.model_dump(),
        idempotency_key=idempotency_key,
    )
    return await _annotate_bootstrap(ctx, "lead_scoring", body.model_dump(exclude={"lead_id"}), data)


@router.post("/predict/lead/by-id")
async def mlops_predict_lead_by_id(
    body: LeadByIdProxyRequest,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    ctx: SecurityContext = Depends(get_security_context),
    db: AsyncSession = Depends(get_db_session),
):
    _require_mlops_read_access(ctx)
    if commercial_client.is_configured():
        # C12: features are rebuilt from this tenant's CRM records under RLS; tenant champion or labelled heuristic.
        return await ml_service.predict_lead(db, ctx.tenant_id, body.lead_id)
    data = await _proxy_request(
        "POST",
        "/predict/by-lead",
        ctx,
        payload=body.model_dump(),
        idempotency_key=idempotency_key,
    )
    return await _annotate_bootstrap(ctx, "lead_scoring", None, data)


@router.post("/predict/forecast")
async def mlops_predict_forecast(
    body: ForecastProxyRequest,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    ctx: SecurityContext = Depends(get_security_context),
):
    _require_mlops_read_access(ctx)
    data = await _proxy_request(
        "POST",
        "/predict/forecast",
        ctx,
        payload=body.model_dump(),
        idempotency_key=idempotency_key,
    )
    return await _annotate_bootstrap(ctx, "forecast", body.model_dump(), data)


@router.post("/predict/churn")
async def mlops_predict_churn(
    body: ChurnProxyRequest,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    ctx: SecurityContext = Depends(get_security_context),
):
    _require_mlops_read_access(ctx)
    data = await _proxy_request(
        "POST",
        "/predict/churn",
        ctx,
        payload=body.model_dump(),
        idempotency_key=idempotency_key,
    )
    return await _annotate_bootstrap(ctx, "churn", body.model_dump(exclude={"account_id"}), data)


@router.get("/predictions")
async def mlops_predictions_history(
    limit: int = Query(default=20, ge=1, le=200),
    task_type: Optional[str] = Query(default=None),
    ctx: SecurityContext = Depends(get_security_context),
):
    _require_mlops_read_access(ctx)
    params: Dict[str, Any] = {"limit": limit}
    if task_type:
        params["task_type"] = task_type
    return await _proxy_request("GET", "/predictions", ctx, params=params)


@router.post("/monitoring/drift/simulate")
async def mlops_simulate_drift(
    ctx: SecurityContext = Depends(get_security_context),
):
    admin_key = _require_mlops_admin_access(ctx)
    return await _proxy_request("POST", "/monitoring/drift/simulate", ctx, admin_key=admin_key)


@router.post("/model/promote")
async def mlops_promote_model(
    body: ModelVersionActionRequest,
    ctx: SecurityContext = Depends(get_security_context),
):
    admin_key = _require_mlops_admin_access(ctx)
    return await _proxy_request(
        "POST",
        "/model/promote",
        ctx,
        payload={"target_version": str(body.version), "reason": body.reason},
        admin_key=admin_key,
    )


@router.post("/model/rollback")
async def mlops_rollback_model(
    body: ModelVersionActionRequest,
    ctx: SecurityContext = Depends(get_security_context),
):
    admin_key = _require_mlops_admin_access(ctx)
    return await _proxy_request(
        "POST",
        "/model/rollback",
        ctx,
        payload={"target_version": str(body.version), "reason": body.reason},
        admin_key=admin_key,
    )


# =============================================================================================== C12
async def _annotate_bootstrap(ctx: SecurityContext, family: str, features: Optional[Dict[str, Any]],
                              data: Dict[str, Any]) -> Dict[str, Any]:
    """Additive provenance for the legacy synthetic champions (existing response keys are untouched)."""
    data.update({"provenance": "synthetic_bootstrap", "is_production_conversion_validated": False,
                 "dataset_sha256": None, "trained_at": None, "mlflow_run_id": data.get("mlflow_run_id")})
    explanation: Dict[str, Any] = {"method": "unavailable", "drivers": []}
    if features is None:
        explanation["reason"] = "features resolved inside the legacy feature store; not returned for explanation"
    elif not commercial_client.is_configured():
        explanation["reason"] = "commercial explanation service not configured"
    else:
        try:
            exp = await commercial_client.call("POST", f"/commercial/bootstrap/explain/{family}", ctx.tenant_id,
                                               payload={"features": features})
            explanation = {"method": exp.get("method"), "drivers": exp.get("drivers", [])}
            data["mlflow_run_id"] = exp.get("mlflow_run_id")
        except HTTPException as exc:
            explanation["reason"] = f"explanation unavailable (HTTP {exc.status_code})"
    data["explanation"] = explanation
    return data


def _require_ml_admin_identity(ctx: SecurityContext) -> None:
    if not PolicyService.check_permission(ctx.roles, "ai:manage"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Commercial ML administration requires ai:manage permission.")
    if not ctx.mfa_verified:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Commercial ML administration requires step-up MFA verification.")


class MlGovernanceUpdateRequest(BaseModel):
    ml_training_authorized: bool
    consent_version: Optional[str] = Field(default=None, max_length=40)
    thresholds: Dict[str, float] = Field(default_factory=dict)


class CommercialTrainRequest(BaseModel):
    model_family: Literal["lead_scoring", "churn", "forecast_backtest"]
    regularization_c: float = 1.0


class CommercialLifecycleRequest(BaseModel):
    model_family: Literal["lead_scoring", "churn"]
    version: Optional[int] = Field(default=None, ge=1)
    reason: str = Field(default="Commercial admin action", min_length=3, max_length=256)


class ChurnByAccountRequest(BaseModel):
    account_id: str = Field(..., min_length=1, max_length=64)


@router.get("/governance")
async def ml_governance_get(ctx: SecurityContext = Depends(get_security_context),
                            db: AsyncSession = Depends(get_db_session)):
    _require_mlops_read_access(ctx)
    return await ml_governance.get_policy(db, ctx.tenant_id)


@router.put("/governance")
async def ml_governance_put(body: MlGovernanceUpdateRequest, ctx: SecurityContext = Depends(get_security_context),
                            db: AsyncSession = Depends(get_db_session)):
    _require_ml_admin_identity(ctx)
    try:
        return await ml_governance.set_policy(db, ctx.tenant_id, ctx.user_id,
                                              ml_training_authorized=body.ml_training_authorized,
                                              consent_version=body.consent_version, thresholds=body.thresholds)
    except ml_governance.GovernanceValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc


@router.post("/commercial/train")
async def commercial_train(body: CommercialTrainRequest, ctx: SecurityContext = Depends(get_security_context),
                           db: AsyncSession = Depends(get_db_session)):
    _require_ml_admin_identity(ctx)
    return await ml_service.train(db, ctx.tenant_id, ctx.user_id, body.model_family, body.regularization_c)


@router.get("/commercial/runs")
async def commercial_runs(model_family: Optional[str] = Query(default=None), limit: int = Query(default=50, ge=1, le=200),
                          ctx: SecurityContext = Depends(get_security_context), db: AsyncSession = Depends(get_db_session)):
    _require_mlops_read_access(ctx)
    return {"tenant_id": ctx.tenant_id, "items": await ml_service.list_runs(db, ctx.tenant_id, model_family, limit)}


@router.post("/commercial/promote")
async def commercial_promote(body: CommercialLifecycleRequest, ctx: SecurityContext = Depends(get_security_context),
                             db: AsyncSession = Depends(get_db_session)):
    _require_ml_admin_identity(ctx)
    if body.version is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "version is required for promotion")
    return await ml_service.promote(db, ctx.tenant_id, ctx.user_id, body.model_family, str(body.version), body.reason)


@router.post("/commercial/rollback")
async def commercial_rollback(body: CommercialLifecycleRequest, ctx: SecurityContext = Depends(get_security_context),
                              db: AsyncSession = Depends(get_db_session)):
    _require_ml_admin_identity(ctx)
    return await ml_service.rollback(db, ctx.tenant_id, ctx.user_id, body.model_family,
                                     None if body.version is None else str(body.version), body.reason)


@router.get("/commercial/predictions")
async def commercial_predictions(limit: int = Query(default=50, ge=1, le=200),
                                 ctx: SecurityContext = Depends(get_security_context)):
    _require_mlops_read_access(ctx)
    return await commercial_client.call("GET", "/commercial/predictions", ctx.tenant_id, params={"limit": limit})


@router.post("/predict/churn/by-account")
async def mlops_predict_churn_by_account(body: ChurnByAccountRequest, ctx: SecurityContext = Depends(get_security_context),
                                         db: AsyncSession = Depends(get_db_session)):
    _require_mlops_read_access(ctx)
    return await ml_service.predict_churn(db, ctx.tenant_id, body.account_id)
