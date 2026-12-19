"""Commercial MLOps API (served on :8092 by the selia-commercial-mlops stack).

= legacy synthetic-bootstrap endpoints of the academic package (unchanged, static tenant keys)
+ /commercial/* tenant-scoped routes: training on tenant-historical feature rows, tenant-scoped registry
  (promote / rollback), explainable champion inference and per-tenant prediction history.

Every /commercial route authenticates the tenant with a key derived for that tenant (auth.py). Training,
promotion and rollback additionally need the commercial admin key. Predictions are advisory: nothing here
writes to Selia's CRM, pricing, quotes, orders or ledgers.
"""
from __future__ import annotations

import hmac
import json
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field

from selia_mlops.config import PREDICTIONS_DB_PATH
from selia_mlops.serving.app import create_app
from selia_mlops.serving.storage import PredictionStore

from selia_commercial_ml import __version__, bootstrap_explain, registry
from selia_commercial_ml.auth import admin_key, tenant_key_secret, verify_tenant
from selia_commercial_ml.trainer import (
    ALLOWED_C, ROC_AUC_FLOOR, TrainingInputError, canonical_dataset_sha256, explain_linear, feature_schema_sha256,
    train_binary,
)

router = APIRouter(prefix="/commercial", tags=["Commercial tenant ML (C12)"])
_store = PredictionStore(db_path=PREDICTIONS_DB_PATH)


def commercial_tenant(x_selia_tenant_id: str | None = Header(default=None, alias="X-Selia-Tenant-ID"),
                      x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> str:
    secret = tenant_key_secret()
    if not secret:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Commercial tenant key secret is not configured (fail-closed).")
    tenant = verify_tenant(secret, x_selia_tenant_id, x_api_key)
    if tenant is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid commercial tenant credential.")
    return tenant


def commercial_admin(x_admin_key: str | None = Header(default=None, alias="X-Admin-Key")) -> None:
    expected = admin_key()
    if not expected:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Commercial admin key is not configured (fail-closed).")
    if not x_admin_key or not hmac.compare_digest(x_admin_key, expected):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administrative authorization required.")


class TrainRow(BaseModel):
    event_ts: str = Field(..., min_length=10, max_length=40)
    split: Literal["train", "test"]
    label: Literal[0, 1]
    features: dict[str, float]


class BinaryTrainRequest(BaseModel):
    model_family: Literal["lead_scoring", "churn"]
    data_source: Literal["tenant_historical"] = "tenant_historical"
    feature_names: list[str] = Field(..., min_length=1, max_length=64)
    rows: list[TrainRow] = Field(..., min_length=2, max_length=200_000)
    dataset_sha256: str = Field(..., min_length=64, max_length=64)
    regularization_c: float = 1.0
    min_roc_auc: float = Field(default=ROC_AUC_FLOOR, ge=ROC_AUC_FLOOR, le=0.99)
    window_start: str | None = None
    window_end: str | None = None
    selia_run_id: str = Field(..., min_length=8, max_length=36)


class BacktestRecordRequest(BaseModel):
    """Forecast backtests are computed deterministically by the Selia backend (ForecastingEngine walk-forward);
    this records them in the tenant's MLflow experiment next to the trained models."""
    data_source: Literal["tenant_historical"] = "tenant_historical"
    dataset_sha256: str = Field(..., min_length=64, max_length=64)
    row_count: int = Field(..., ge=0)
    metrics: dict[str, Any]
    baseline_metrics: dict[str, Any]
    gate_passed: bool
    gate_reasons: list[str] = []
    params: dict[str, Any] = {}
    selia_run_id: str = Field(..., min_length=8, max_length=36)


class ModelAction(BaseModel):
    model_family: Literal["lead_scoring", "churn"]
    version: str | None = Field(default=None, pattern=r"^[0-9]{1,6}$")
    reason: str = Field(default="Commercial admin action", min_length=3, max_length=256)


class PredictRequest(BaseModel):
    subject_id: str | None = Field(default=None, max_length=64)
    features: dict[str, float]
    observation_complete: bool = True


class BootstrapExplainRequest(BaseModel):
    features: dict[str, Any]


@router.get("/health")
def commercial_health() -> dict[str, Any]:
    return {"status": "HEALTHY", "service": "selia-commercial-ml", "version": __version__,
            "tenant_auth_configured": bool(tenant_key_secret()), "admin_configured": bool(admin_key())}


@router.post("/train", dependencies=[Depends(commercial_admin)])
def train(req: BinaryTrainRequest, tenant: str = Depends(commercial_tenant)) -> dict[str, Any]:
    rows = [r.model_dump() for r in req.rows]
    try:
        actual = canonical_dataset_sha256(req.feature_names, rows)
        if actual != req.dataset_sha256:
            raise TrainingInputError("dataset_sha256 does not match the submitted rows")
        if req.regularization_c not in ALLOWED_C:
            raise TrainingInputError(f"regularization_c must be one of {ALLOWED_C}")
        result = train_binary(req.model_family, req.feature_names, rows, c=req.regularization_c,
                              min_roc_auc=req.min_roc_auc)
    except TrainingInputError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"code": "INVALID_TRAINING_INPUT", "message": str(exc)}) from exc
    tags = {"data_source": req.data_source, "dataset_sha256": req.dataset_sha256,
            "feature_schema_sha256": feature_schema_sha256(req.feature_names),
            "feature_names": json.dumps(req.feature_names), "gate_passed": str(result.gate_passed).lower(),
            "split_strategy": "temporal", "selia_run_id": req.selia_run_id,
            "is_production_conversion_validated": "false"}
    logged = registry.log_training_run(
        tenant, req.model_family,
        params={"algorithm": "logistic_regression", "regularization_c": req.regularization_c,
                "n_features": len(req.feature_names), "row_count": len(rows), "window_start": req.window_start,
                "window_end": req.window_end},
        metrics={**result.metrics, **{f"baseline_{k}": v for k, v in result.baseline_metrics.items()}},
        tags=tags, pipeline=result.pipeline,
        extra_json={"counts": result.counts, "metrics": result.metrics, "baseline": result.baseline_metrics,
                    "gate_reasons": result.gate_reasons})
    return {"tenant_id": tenant, "model_family": req.model_family, "gate_passed": result.gate_passed,
            "gate_reasons": result.gate_reasons, "metrics": result.metrics, "baseline_metrics": result.baseline_metrics,
            "counts": result.counts, "feature_schema_sha256": tags["feature_schema_sha256"], **logged}


@router.post("/backtest/record", dependencies=[Depends(commercial_admin)])
def record_backtest(req: BacktestRecordRequest, tenant: str = Depends(commercial_tenant)) -> dict[str, Any]:
    logged = registry.log_training_run(
        tenant, "forecast_backtest",
        params={"algorithm": "holt_linear_trend_walk_forward", **req.params, "row_count": req.row_count},
        metrics={**req.metrics, **{f"baseline_{k}": v for k, v in req.baseline_metrics.items()
                                   if isinstance(v, (int, float))}},
        tags={"data_source": req.data_source, "dataset_sha256": req.dataset_sha256,
              "gate_passed": str(req.gate_passed).lower(), "selia_run_id": req.selia_run_id,
              "split_strategy": "temporal"},
        extra_json={"metrics": req.metrics, "baseline": req.baseline_metrics, "gate_reasons": req.gate_reasons})
    return {"tenant_id": tenant, "model_family": "forecast_backtest", **logged}


def _registry_call(fn, *args):
    try:
        return fn(*args)
    except registry.RegistryNotFound as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, {"code": "NOT_FOUND_FOR_TENANT", "message": str(exc)}) from exc
    except registry.RegistryRefused as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "REFUSED", "message": str(exc)}) from exc


@router.post("/model/promote", dependencies=[Depends(commercial_admin)])
def promote(req: ModelAction, tenant: str = Depends(commercial_tenant)) -> dict[str, Any]:
    if req.version is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "version is required for promotion")
    return {"tenant_id": tenant, **_registry_call(registry.promote, tenant, req.model_family, req.version, req.reason)}


@router.post("/model/rollback", dependencies=[Depends(commercial_admin)])
def rollback(req: ModelAction, tenant: str = Depends(commercial_tenant)) -> dict[str, Any]:
    return {"tenant_id": tenant, **_registry_call(registry.rollback, tenant, req.model_family, req.version, req.reason)}


@router.post("/predict/{family}")
def predict(family: Literal["lead_scoring", "churn"], req: PredictRequest,
            tenant: str = Depends(commercial_tenant)) -> dict[str, Any]:
    start = time.perf_counter()
    model, info = _registry_call(registry.champion, tenant, family)
    names = info["feature_names"]
    if set(req.features) != set(names):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            {"code": "FEATURE_SCHEMA_MISMATCH", "expected": names, "received": sorted(req.features)})
    x = [[float(req.features[f]) for f in names]]
    prob = float(model.predict_proba(x)[0, 1])
    latency_ms = round((time.perf_counter() - start) * 1000.0, 3)
    pid = _store.log_prediction(lead_id=req.subject_id, model_name=info["model_name"], model_version=str(info["version"]),
                                algorithm="logistic_regression", feature_source="selia_postgres_rls",
                                features=req.features, predicted_label=int(prob >= 0.5), probability=round(prob, 6),
                                latency_ms=latency_ms, task_type=f"commercial_{family}", tenant_id=tenant)
    band = ("HIGH" if prob >= 0.65 else "MEDIUM" if prob >= 0.35 else "LOW") if family == "churn" else \
           ("LOW" if prob >= 0.70 else "MEDIUM" if prob >= 0.40 else "HIGH")
    out = {"prediction_id": pid, "tenant_id": tenant, "task_type": f"commercial_{family}", "subject_id": req.subject_id,
           "probability": round(prob, 4), "risk_band": band, "provenance": "tenant_historical",
           "model_name": info["model_name"], "model_version": str(info["version"]), "mlflow_run_id": info.get("run_id"),
           "trained_at": info.get("trained_at"), "dataset_sha256": info.get("dataset_sha256"),
           "algorithm": "logistic_regression", "artifact_sha256": info.get("artifact_sha256"),
           "explanation": {"method": "logistic-regression coefficient x standardized value (exact logit contribution)",
                           "drivers": explain_linear(model, names, req.features)},
           "observation_complete": req.observation_complete,
           "is_production_conversion_validated": False, "latency_ms": latency_ms}
    out["win_probability" if family == "lead_scoring" else "churn_probability"] = round(prob, 4)
    return out


@router.get("/overview")
def overview(tenant: str = Depends(commercial_tenant)) -> dict[str, Any]:
    families = {f: registry.describe(tenant, f) for f in ("lead_scoring", "churn")}
    recent = [p for p in _store.list_predictions(limit=50, tenant_id=tenant) if str(p.get("task_type", "")).startswith("commercial_")]
    return {"tenant_id": tenant, "families": families, "recent_predictions": recent[:15],
            "prediction_count": len(recent)}


@router.get("/predictions")
def predictions(limit: int = 50, tenant: str = Depends(commercial_tenant)) -> dict[str, Any]:
    rows = [p for p in _store.list_predictions(limit=min(max(limit, 1), 500), tenant_id=tenant)
            if str(p.get("task_type", "")).startswith("commercial_")]
    return {"tenant_id": tenant, "count": len(rows), "items": rows}


@router.post("/bootstrap/explain/{family}")
def bootstrap_explanation(family: Literal["lead_scoring", "churn", "forecast"], req: BootstrapExplainRequest,
                          tenant: str = Depends(commercial_tenant)) -> dict[str, Any]:
    try:
        exp = bootstrap_explain.explain(family, req.features, registry.tracking_uri())
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - champion missing in a fresh registry
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, f"bootstrap model unavailable: {type(exc).__name__}") from exc
    return {"tenant_id": tenant, "provenance": "synthetic_bootstrap", **exp}


app = create_app()
app.title = "Selia Commercial MLOps API"
app.version = __version__
app.include_router(router)
