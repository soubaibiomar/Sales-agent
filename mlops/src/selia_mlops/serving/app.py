"""FastAPI MLOps Inference Service with tenant-bound credentials, fail-closed admin RBAC,
cached ModelRuntimes (lead/forecast/churn), Feast lookup, SQLite WAL history, and Prometheus.
"""

from __future__ import annotations

import hmac
import json
import os
import time
from pathlib import Path
from typing import Any, Literal

import pandas as pd
from fastapi import Depends, FastAPI, Header, HTTPException, Response, status
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from selia_mlops.config import (
    ALL_FEATURES,
    ALLOWED_TENANTS,
    CHURN_MODEL_NAME,
    DRIFT_BATCH_PATH,
    FORECAST_MODEL_NAME,
    PREDICTIONS_DB_PATH,
    REGISTERED_MODEL_NAME,
    REPORTS_DIR,
    TRAIN_PATH,
)
from selia_mlops.data.validation import validate_inference_dataframe
from selia_mlops.features.store import fetch_online_features
from selia_mlops.monitoring.delayed_eval import evaluate_delayed_ground_truth
from selia_mlops.monitoring.drift import run_drift_analysis
from selia_mlops.serving.metrics import (
    ACTIVE_MODEL_VERSION,
    DELAYED_GROUND_TRUTH_ACCURACY,
    DRIFT_ALERT_ACTIVE,
    DRIFT_MAX_PSI,
    MLOPS_REGISTRY,
    PREDICTION_ERRORS_TOTAL,
    PREDICTION_LATENCY_SECONDS,
    PREDICTION_PROBABILITY,
    PREDICTIONS_TOTAL,
)
from selia_mlops.serving.storage import PredictionStore
from selia_mlops.training.churn import CHURN_FEATURES
from selia_mlops.training.forecasting import FORECAST_FEATURES
from selia_mlops.training.registry import (
    get_champion_info,
    load_champion_model,
    promote_model_version,
    rollback_to_previous_champion,
)


class LeadFeaturesPayload(BaseModel):
    lead_id: str | None = Field(default=None, description="Optional Selia CRM lead ID")
    estimated_amount_mad: float = Field(..., ge=100.0, le=5_000_000.0)
    discount_pct: float = Field(..., ge=0.0, le=60.0)
    interactions_count: int = Field(..., ge=0, le=500)
    response_time_hours: float = Field(..., ge=0.0, le=240.0)
    days_in_stage: int = Field(..., ge=0, le=365)
    account_tenure_months: int = Field(..., ge=0, le=360)
    has_voice_contact: Literal[0, 1] = Field(...)
    channel: Literal["whatsapp", "voice", "web", "email"]
    segment: Literal["enterprise", "mid_market", "smb"]
    region: Literal["casablanca", "rabat", "tangier", "marrakech", "agadir"]


class FeastLeadPredictRequest(BaseModel):
    lead_id: str = Field(..., min_length=3)


class ForecastPayload(BaseModel):
    day_of_week: int = Field(..., ge=0, le=6)
    day_of_month: int = Field(..., ge=1, le=31)
    month: int = Field(..., ge=1, le=12)
    lag_1: float = Field(..., ge=0.0, le=1_000_000.0)
    lag_7: float = Field(..., ge=0.0, le=1_000_000.0)
    rolling_mean_7: float = Field(..., ge=0.0, le=1_000_000.0)
    active_quotes: int = Field(..., ge=0, le=500)


class ChurnPayload(BaseModel):
    account_id: str | None = None
    orders_last_90d: int = Field(..., ge=0, le=200)
    revenue_last_90d_mad: float = Field(..., ge=0.0, le=5_000_000.0)
    days_since_last_order: int = Field(..., ge=0, le=365)
    support_tickets_90d: int = Field(..., ge=0, le=200)
    avg_payment_delay_days: float = Field(..., ge=0.0, le=180.0)
    account_tenure_months: int = Field(..., ge=0, le=360)


class GroundTruthPayload(BaseModel):
    prediction_id: str | None = None
    lead_id: str | None = None
    actual_label: Literal[0, 1] | None = None
    actual_value: float | None = Field(default=None, ge=0.0, le=5_000_000.0)


class ModelActionPayload(BaseModel):
    model_name: str | None = None
    target_version: int | str | None = None
    reason: str = Field(default="Operator lifecycle action", min_length=3)


class ModelRuntime:
    """Caches an MLflow champion model with SHA-256 verification and reloads on promote/rollback."""

    def __init__(
        self,
        model_name: str = REGISTERED_MODEL_NAME,
        tracking_uri: str | None = None,
        update_gauge: bool = False,
    ) -> None:
        self.model_name = model_name
        self.tracking_uri = tracking_uri
        self.update_gauge = update_gauge
        self.model: Any = None
        self.info: dict[str, Any] = {}

    def reload(self) -> dict[str, Any]:
        self.model, self.info = load_champion_model(
            model_name=self.model_name,
            tracking_uri=self.tracking_uri,
        )
        if self.update_gauge:
            try:
                ACTIVE_MODEL_VERSION.set(float(self.info["version"]))
            except (ValueError, KeyError):
                pass
        return self.info

    def ensure_loaded(self) -> tuple[Any, dict[str, Any]]:
        if self.model is None:
            self.reload()
        return self.model, self.info


def _read_json_if_exists(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _build_tenant_key_map(
    *,
    api_key: str | None,
    tenant_api_keys: dict[str, str] | None,
) -> dict[str, str]:
    """Build a mapping of ``{api_key: bound_tenant_id}``.

    Each credential is strictly bound to one authoritative tenant identity.
    """
    mapping: dict[str, str] = {}
    if tenant_api_keys:
        for k, tid in tenant_api_keys.items():
            if k and tid in ALLOWED_TENANTS:
                mapping[k] = tid

    env_json = os.getenv("MLOPS_TENANT_API_KEYS", "").strip()
    if env_json and not tenant_api_keys:
        try:
            parsed = json.loads(env_json)
            if isinstance(parsed, dict):
                for k, tid in parsed.items():
                    if isinstance(k, str) and k and tid in ALLOWED_TENANTS:
                        mapping[k] = tid
        except json.JSONDecodeError:
            pass

    single_key = api_key if api_key is not None else os.getenv("MLOPS_API_KEY", "")
    single_tenant = os.getenv("MLOPS_API_KEY_TENANT", ALLOWED_TENANTS[0]).strip()
    if single_key and single_tenant in ALLOWED_TENANTS and single_key not in mapping:
        mapping[single_key] = single_tenant
    return mapping


def create_app(
    *,
    api_key: str | None = None,
    tenant_api_keys: dict[str, str] | None = None,
    admin_api_key: str | None = None,
    db_path: Path | None = None,
    tracking_uri: str | None = None,
    model_name: str = REGISTERED_MODEL_NAME,
    forecast_model_name: str = FORECAST_MODEL_NAME,
    churn_model_name: str = CHURN_MODEL_NAME,
) -> FastAPI:
    """Application factory enabling clean test isolation and production execution."""
    configured_admin_key = (
        admin_api_key if admin_api_key is not None else os.getenv("MLOPS_ADMIN_API_KEY", "")
    )
    store = PredictionStore(db_path=db_path or PREDICTIONS_DB_PATH)

    runtimes: dict[str, ModelRuntime] = {
        model_name: ModelRuntime(model_name=model_name, tracking_uri=tracking_uri, update_gauge=True),
        forecast_model_name: ModelRuntime(model_name=forecast_model_name, tracking_uri=tracking_uri),
        churn_model_name: ModelRuntime(model_name=churn_model_name, tracking_uri=tracking_uri),
    }

    app = FastAPI(
        title="Selia Academic MLOps Inference API",
        version="1.2.0",
        description=(
            "Tenant-bound multi-tenant Lead Scoring, Sales Forecasting, and Customer Churn API "
            "backed by MLflow Model Registry (SHA-256 verified), cached ModelRuntimes, Feast "
            "online store, Pandera contracts, SQLite WAL history, Evidently drift, and Prometheus."
        ),
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$|^null$",
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-API-Key", "X-Admin-Key", "X-Tenant-ID", "Idempotency-Key"],
    )

    def authenticate_tenant(
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
        x_tenant_id: str | None = Header(default=None, alias="X-Tenant-ID"),
    ) -> str:
        """Resolve authoritative tenant strictly from the authenticated API key.

        Never trusts an arbitrary caller-supplied X-Tenant-ID. If X-Tenant-ID is
        also provided and does not match the key's bound tenant, fails closed (403).
        """
        key_map = _build_tenant_key_map(api_key=api_key, tenant_api_keys=tenant_api_keys)
        if not key_map:
            PREDICTION_ERRORS_TOTAL.labels(error_type="auth_misconfigured").inc()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="No tenant API keys configured; failing closed.",
            )
        if not x_api_key:
            PREDICTION_ERRORS_TOTAL.labels(error_type="unauthorized").inc()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing X-API-Key header.",
            )

        bound_tenant: str | None = None
        for expected_key, tid in key_map.items():
            if hmac.compare_digest(x_api_key, expected_key):
                bound_tenant = tid
                break

        if bound_tenant is None:
            PREDICTION_ERRORS_TOTAL.labels(error_type="unauthorized").inc()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid X-API-Key credential.",
            )

        if x_tenant_id is not None and x_tenant_id.strip() != bound_tenant:
            PREDICTION_ERRORS_TOTAL.labels(error_type="tenant_spoofing_blocked").inc()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="X-Tenant-ID does not match the authenticated credential's bound tenant.",
            )
        return bound_tenant

    def require_admin_key(
        x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
    ) -> str:
        """Fail-closed administrative authorization. Never falls back to ordinary tenant keys."""
        admin_expected = configured_admin_key if admin_api_key is not None else os.getenv("MLOPS_ADMIN_API_KEY", "")
        if not admin_expected:
            PREDICTION_ERRORS_TOTAL.labels(error_type="admin_auth_misconfigured").inc()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="MLOPS_ADMIN_API_KEY is not configured; administrative operations fail closed.",
            )
        if not x_admin_key or not hmac.compare_digest(x_admin_key, admin_expected):
            PREDICTION_ERRORS_TOTAL.labels(error_type="admin_forbidden").inc()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Administrative authorization required (valid X-Admin-Key).",
            )
        return x_admin_key

    def _score_lead_features(
        features: dict[str, Any],
        lead_id: str | None,
        feature_source: str,
        tenant_id: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        if idempotency_key:
            existing = store.get_by_idempotency_key(tenant_id, idempotency_key)
            if existing is not None:
                prob = float(existing["probability"])
                return {
                    "prediction_id": existing["prediction_id"],
                    "tenant_id": existing["tenant_id"],
                    "task_type": existing["task_type"],
                    "lead_id": existing["lead_id"],
                    "predicted_label": int(existing["predicted_label"]),
                    "win_probability": round(prob, 4),
                    "risk_band": "LOW" if prob >= 0.70 else "MEDIUM" if prob >= 0.40 else "HIGH",
                    "model_name": existing["model_name"],
                    "model_version": str(existing["model_version"]),
                    "algorithm": existing["algorithm"],
                    "feature_source": existing["feature_source"],
                    "latency_ms": float(existing["latency_ms"]),
                    "idempotent_replay": True,
                }

        start = time.perf_counter()
        try:
            model, info = runtimes[model_name].ensure_loaded()
        except Exception as exc:
            PREDICTION_ERRORS_TOTAL.labels(error_type="model_unavailable").inc()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Champion model unavailable: {exc}",
            ) from exc

        df = pd.DataFrame([{k: features[k] for k in ALL_FEATURES}])
        try:
            df = validate_inference_dataframe(df)
        except Exception as exc:
            PREDICTION_ERRORS_TOTAL.labels(error_type="pandera_validation").inc()
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Pandera schema validation failed: {exc}",
            ) from exc

        prob = float(model.predict_proba(df[ALL_FEATURES])[0, 1])
        pred = int(prob >= 0.5)
        elapsed_s = time.perf_counter() - start
        latency_ms = round(elapsed_s * 1000.0, 3)

        pid = store.log_prediction(
            lead_id=lead_id,
            model_name=info["model_name"],
            model_version=str(info["version"]),
            algorithm=str(info.get("algorithm", "unknown")),
            feature_source=feature_source,
            features={k: features[k] for k in ALL_FEATURES},
            predicted_label=pred,
            probability=round(prob, 6),
            latency_ms=latency_ms,
            task_type="lead_scoring",
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
        )

        PREDICTIONS_TOTAL.labels(
            model_version=str(info["version"]),
            predicted_label=str(pred),
            feature_source=feature_source,
        ).inc()
        PREDICTION_LATENCY_SECONDS.observe(elapsed_s)
        PREDICTION_PROBABILITY.observe(prob)

        return {
            "prediction_id": pid,
            "tenant_id": tenant_id,
            "task_type": "lead_scoring",
            "lead_id": lead_id,
            "predicted_label": pred,
            "win_probability": round(prob, 4),
            "risk_band": "LOW" if prob >= 0.70 else "MEDIUM" if prob >= 0.40 else "HIGH",
            "model_name": info["model_name"],
            "model_version": str(info["version"]),
            "algorithm": info.get("algorithm", "unknown"),
            "feature_source": feature_source,
            "latency_ms": latency_ms,
            "idempotent_replay": False,
        }

    @app.get("/health", tags=["Health"])
    def health() -> dict[str, Any]:
        return {"status": "HEALTHY", "service": "selia-mlops-api"}

    @app.get("/ready", tags=["Health"])
    def ready() -> dict[str, Any]:
        try:
            _, info = runtimes[model_name].ensure_loaded()
            return {"status": "READY", "champion": info}
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Model not ready: {exc}",
            ) from exc

    @app.get("/metrics", tags=["Observability"])
    def metrics() -> Response:
        return Response(
            content=generate_latest(MLOPS_REGISTRY),
            media_type=CONTENT_TYPE_LATEST,
        )

    @app.get("/overview", tags=["Observability"])
    def overview(tenant_id: str = Depends(authenticate_tenant)) -> dict[str, Any]:
        champion: dict[str, Any] | None = None
        try:
            champion = get_champion_info(model_name=model_name, tracking_uri=tracking_uri)
        except Exception:
            champion = None
        recent = store.list_predictions(limit=15, tenant_id=tenant_id)
        delayed = evaluate_delayed_ground_truth(
            db_path=store.db_path, tenant_id=tenant_id, task_type="lead_scoring"
        )
        return {
            "tenant_id": tenant_id,
            "champion": champion,
            "training_summary": _read_json_if_exists(REPORTS_DIR / "training_summary.json"),
            "forecasting_summary": _read_json_if_exists(REPORTS_DIR / "forecasting_summary.json"),
            "churn_summary": _read_json_if_exists(REPORTS_DIR / "churn_summary.json"),
            "drift_summary": _read_json_if_exists(REPORTS_DIR / "drift_summary.json"),
            "delayed_evaluation": delayed,
            "recent_predictions": recent,
        }

    @app.post("/predict", tags=["Inference"])
    def predict(
        payload: LeadFeaturesPayload,
        tenant_id: str = Depends(authenticate_tenant),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> dict[str, Any]:
        features = payload.model_dump(exclude={"lead_id"})
        return _score_lead_features(
            features=features,
            lead_id=payload.lead_id,
            feature_source="payload",
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
        )

    @app.post("/predict/by-lead", tags=["Inference"])
    def predict_by_lead(
        req: FeastLeadPredictRequest,
        tenant_id: str = Depends(authenticate_tenant),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> dict[str, Any]:
        online = fetch_online_features([req.lead_id], tenant_id=tenant_id)
        if req.lead_id not in online:
            PREDICTION_ERRORS_TOTAL.labels(error_type="feast_not_found").inc()
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Lead {req.lead_id} not found for tenant '{tenant_id}' in Feast online store.",
            )
        return _score_lead_features(
            features=online[req.lead_id],
            lead_id=req.lead_id,
            feature_source="feast_online",
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
        )

    @app.post("/predict/forecast", tags=["Inference"])
    def predict_forecast(
        payload: ForecastPayload,
        tenant_id: str = Depends(authenticate_tenant),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> dict[str, Any]:
        if idempotency_key:
            existing = store.get_by_idempotency_key(tenant_id, idempotency_key)
            if existing is not None:
                return {
                    "prediction_id": existing["prediction_id"],
                    "tenant_id": existing["tenant_id"],
                    "task_type": existing["task_type"],
                    "predicted_daily_revenue_mad": float(existing["predicted_value"]),
                    "model_name": existing["model_name"],
                    "model_version": str(existing["model_version"]),
                    "algorithm": existing["algorithm"],
                    "latency_ms": float(existing["latency_ms"]),
                    "dataset_origin": "SYNTHETIC",
                    "idempotent_replay": True,
                }

        start = time.perf_counter()
        try:
            model, info = runtimes[forecast_model_name].ensure_loaded()
        except Exception as exc:
            PREDICTION_ERRORS_TOTAL.labels(error_type="forecast_model_unavailable").inc()
            raise HTTPException(status_code=503, detail=f"Forecast model unavailable: {exc}") from exc

        df = pd.DataFrame(
            [[getattr(payload, col) for col in FORECAST_FEATURES]],
            columns=FORECAST_FEATURES,
        )
        pred_mad = round(float(model.predict(df)[0]), 2)
        elapsed_s = time.perf_counter() - start
        latency_ms = round(elapsed_s * 1000.0, 3)

        pid = store.log_prediction(
            lead_id=None,
            model_name=info["model_name"],
            model_version=str(info["version"]),
            algorithm=str(info.get("algorithm", "unknown")),
            feature_source="forecast_payload",
            features=payload.model_dump(),
            predicted_value=pred_mad,
            latency_ms=latency_ms,
            task_type="sales_forecasting",
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
        )
        PREDICTIONS_TOTAL.labels(
            model_version=str(info["version"]),
            predicted_label="regression",
            feature_source="forecast_payload",
        ).inc()
        PREDICTION_LATENCY_SECONDS.observe(elapsed_s)

        return {
            "prediction_id": pid,
            "tenant_id": tenant_id,
            "task_type": "sales_forecasting",
            "predicted_daily_revenue_mad": pred_mad,
            "model_name": info["model_name"],
            "model_version": str(info["version"]),
            "algorithm": info.get("algorithm", "unknown"),
            "latency_ms": latency_ms,
            "dataset_origin": "SYNTHETIC",
            "idempotent_replay": False,
        }

    @app.post("/predict/churn", tags=["Inference"])
    def predict_churn(
        payload: ChurnPayload,
        tenant_id: str = Depends(authenticate_tenant),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> dict[str, Any]:
        if idempotency_key:
            existing = store.get_by_idempotency_key(tenant_id, idempotency_key)
            if existing is not None:
                prob = float(existing["probability"])
                return {
                    "prediction_id": existing["prediction_id"],
                    "tenant_id": existing["tenant_id"],
                    "task_type": existing["task_type"],
                    "account_id": existing["lead_id"],
                    "churn_probability_30d": round(prob, 4),
                    "predicted_churn": int(existing["predicted_label"]),
                    "risk_band": "HIGH" if prob >= 0.65 else "MEDIUM" if prob >= 0.35 else "LOW",
                    "model_name": existing["model_name"],
                    "model_version": str(existing["model_version"]),
                    "algorithm": existing["algorithm"],
                    "latency_ms": float(existing["latency_ms"]),
                    "dataset_origin": "SYNTHETIC",
                    "idempotent_replay": True,
                }

        start = time.perf_counter()
        try:
            model, info = runtimes[churn_model_name].ensure_loaded()
        except Exception as exc:
            PREDICTION_ERRORS_TOTAL.labels(error_type="churn_model_unavailable").inc()
            raise HTTPException(status_code=503, detail=f"Churn model unavailable: {exc}") from exc

        df = pd.DataFrame(
            [[getattr(payload, col) for col in CHURN_FEATURES]],
            columns=CHURN_FEATURES,
        )
        prob = round(float(model.predict_proba(df)[0, 1]), 4)
        pred = int(prob >= 0.5)
        elapsed_s = time.perf_counter() - start
        latency_ms = round(elapsed_s * 1000.0, 3)

        pid = store.log_prediction(
            lead_id=payload.account_id,
            model_name=info["model_name"],
            model_version=str(info["version"]),
            algorithm=str(info.get("algorithm", "unknown")),
            feature_source="churn_payload",
            features=payload.model_dump(exclude={"account_id"}),
            predicted_label=pred,
            probability=prob,
            latency_ms=latency_ms,
            task_type="customer_churn",
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
        )
        PREDICTIONS_TOTAL.labels(
            model_version=str(info["version"]),
            predicted_label=str(pred),
            feature_source="churn_payload",
        ).inc()
        PREDICTION_LATENCY_SECONDS.observe(elapsed_s)
        PREDICTION_PROBABILITY.observe(prob)

        return {
            "prediction_id": pid,
            "tenant_id": tenant_id,
            "task_type": "customer_churn",
            "account_id": payload.account_id,
            "churn_probability_30d": prob,
            "predicted_churn": pred,
            "risk_band": "HIGH" if prob >= 0.65 else "MEDIUM" if prob >= 0.35 else "LOW",
            "model_name": info["model_name"],
            "model_version": str(info["version"]),
            "algorithm": info.get("algorithm", "unknown"),
            "latency_ms": latency_ms,
            "dataset_origin": "SYNTHETIC",
            "idempotent_replay": False,
        }

    @app.get("/predictions", tags=["History"])
    def list_predictions(
        limit: int = 50,
        task_type: str | None = None,
        tenant_id: str = Depends(authenticate_tenant),
    ) -> dict[str, Any]:
        rows = store.list_predictions(
            limit=min(max(limit, 1), 500),
            tenant_id=tenant_id,
            task_type=task_type,
        )
        return {"tenant_id": tenant_id, "task_type": task_type or "all", "count": len(rows), "items": rows}

    @app.post("/ground-truth", tags=["Monitoring"])
    def record_ground_truth(
        payload: GroundTruthPayload,
        tenant_id: str = Depends(authenticate_tenant),
    ) -> dict[str, Any]:
        try:
            updated = store.record_ground_truth(
                actual_label=payload.actual_label,
                actual_value=payload.actual_value,
                prediction_id=payload.prediction_id,
                lead_id=payload.lead_id,
                tenant_id=tenant_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated == 0:
            raise HTTPException(
                status_code=404,
                detail=f"No matching prediction record found for tenant '{tenant_id}'.",
            )
        return {"status": "RECORDED", "tenant_id": tenant_id, "updated_rows": updated}

    @app.get("/evaluation/delayed", tags=["Monitoring"])
    def delayed_evaluation(
        model_version: str | None = None,
        task_type: str = "lead_scoring",
        tenant_id: str = Depends(authenticate_tenant),
    ) -> dict[str, Any]:
        summary = evaluate_delayed_ground_truth(
            db_path=store.db_path,
            model_version=model_version,
            tenant_id=tenant_id,
            task_type=task_type,
        )
        if summary.get("accuracy") is not None:
            DELAYED_GROUND_TRUTH_ACCURACY.set(float(summary["accuracy"]))
        return summary

    @app.post("/monitoring/drift/simulate", tags=["Monitoring"], dependencies=[Depends(require_admin_key)])
    def simulate_drift() -> dict[str, Any]:
        if not TRAIN_PATH.exists() or not DRIFT_BATCH_PATH.exists():
            raise HTTPException(status_code=404, detail="Reference or drift dataset not prepared.")
        ref_df = pd.read_parquet(TRAIN_PATH)
        cur_df = pd.read_parquet(DRIFT_BATCH_PATH)
        model, _ = runtimes[model_name].ensure_loaded()
        ref_probs = model.predict_proba(ref_df[ALL_FEATURES])[:, 1]
        cur_probs = model.predict_proba(cur_df[ALL_FEATURES])[:, 1]
        summary = run_drift_analysis(
            ref_df,
            cur_df,
            reference_probs=ref_probs,
            current_probs=cur_probs,
        )
        DRIFT_MAX_PSI.set(float(summary["custom_controls"]["max_psi"]))
        DRIFT_ALERT_ACTIVE.set(1.0 if summary["overall_drift_alert"] else 0.0)
        return summary

    @app.get("/model/champion", tags=["Registry"])
    def champion_info(
        target_model: str | None = None,
        _tenant_id: str = Depends(authenticate_tenant),
    ) -> dict[str, Any]:
        resolved_name = target_model or model_name
        return get_champion_info(model_name=resolved_name, tracking_uri=tracking_uri)

    @app.post("/model/promote", tags=["Registry"], dependencies=[Depends(require_admin_key)])
    def promote_model(payload: ModelActionPayload) -> dict[str, Any]:
        if payload.target_version is None:
            raise HTTPException(status_code=400, detail="target_version is required for promotion.")
        target_model = payload.model_name or model_name
        res = promote_model_version(
            version=payload.target_version,
            model_name=target_model,
            reason=payload.reason,
            tracking_uri=tracking_uri,
        )
        if target_model in runtimes:
            runtimes[target_model].reload()
        return res

    @app.post("/model/rollback", tags=["Registry"], dependencies=[Depends(require_admin_key)])
    def rollback_model(payload: ModelActionPayload) -> dict[str, Any]:
        target_model = payload.model_name or model_name
        res = rollback_to_previous_champion(
            model_name=target_model,
            target_version=payload.target_version,
            reason=payload.reason,
            tracking_uri=tracking_uri,
        )
        if target_model in runtimes:
            runtimes[target_model].reload()
        return res

    return app


app = create_app()
