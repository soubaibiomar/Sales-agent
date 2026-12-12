"""FastAPI MLOps Inference Service with API-key protection, Feast lookup, SQLite history, and Prometheus."""

from __future__ import annotations

import hmac
import os
import time
from pathlib import Path
from typing import Any, Literal

import pandas as pd
from fastapi import Depends, FastAPI, Header, HTTPException, Response, status
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from selia_mlops.config import (
    ALL_FEATURES,
    ALLOWED_CHANNELS,
    ALLOWED_REGIONS,
    ALLOWED_SEGMENTS,
    DRIFT_BATCH_PATH,
    PREDICTIONS_DB_PATH,
    REGISTERED_MODEL_NAME,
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


class GroundTruthPayload(BaseModel):
    prediction_id: str | None = None
    lead_id: str | None = None
    actual_label: Literal[0, 1]


class ModelActionPayload(BaseModel):
    target_version: int | str | None = None
    reason: str = Field(default="Operator lifecycle action", min_length=3)


class ModelRuntime:
    """Holds the loaded MLflow champion model and reloads on promotion/rollback."""

    def __init__(
        self,
        model_name: str = REGISTERED_MODEL_NAME,
        tracking_uri: str | None = None,
    ) -> None:
        self.model_name = model_name
        self.tracking_uri = tracking_uri
        self.model: Any = None
        self.info: dict[str, Any] = {}

    def reload(self) -> dict[str, Any]:
        self.model, self.info = load_champion_model(
            model_name=self.model_name,
            tracking_uri=self.tracking_uri,
        )
        try:
            ACTIVE_MODEL_VERSION.set(float(self.info["version"]))
        except (ValueError, KeyError):
            pass
        return self.info

    def ensure_loaded(self) -> tuple[Any, dict[str, Any]]:
        if self.model is None:
            self.reload()
        return self.model, self.info


def create_app(
    *,
    api_key: str | None = None,
    db_path: Path | None = None,
    tracking_uri: str | None = None,
    model_name: str = REGISTERED_MODEL_NAME,
) -> FastAPI:
    """Application factory enabling clean test isolation and production execution."""
    configured_key = api_key if api_key is not None else os.getenv("MLOPS_API_KEY", "")
    store = PredictionStore(db_path=db_path or PREDICTIONS_DB_PATH)
    runtime = ModelRuntime(model_name=model_name, tracking_uri=tracking_uri)

    app = FastAPI(
        title="Selia Academic MLOps Inference API",
        version="1.0.0",
        description=(
            "Lead-to-Deal conversion scoring API backed by MLflow Model Registry, "
            "Feast online feature store, Pandera validation, SQLite prediction ledger, "
            "Evidently + statistical drift monitoring, and Prometheus metrics."
        ),
    )

    def require_api_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> str:
        expected = configured_key or os.getenv("MLOPS_API_KEY", "")
        if not expected:
            PREDICTION_ERRORS_TOTAL.labels(error_type="auth_misconfigured").inc()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="MLOPS_API_KEY is not configured; failing closed.",
            )
        if not x_api_key or not hmac.compare_digest(x_api_key, expected):
            PREDICTION_ERRORS_TOTAL.labels(error_type="unauthorized").inc()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing X-API-Key header.",
            )
        return x_api_key

    def _score_features(
        features: dict[str, Any],
        lead_id: str | None,
        feature_source: str,
    ) -> dict[str, Any]:
        start = time.perf_counter()
        try:
            model, info = runtime.ensure_loaded()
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
            "lead_id": lead_id,
            "predicted_label": pred,
            "win_probability": round(prob, 4),
            "risk_band": "LOW" if prob >= 0.70 else "MEDIUM" if prob >= 0.40 else "HIGH",
            "model_name": info["model_name"],
            "model_version": str(info["version"]),
            "algorithm": info.get("algorithm", "unknown"),
            "feature_source": feature_source,
            "latency_ms": latency_ms,
        }

    @app.get("/health", tags=["Health"])
    def health() -> dict[str, Any]:
        return {"status": "HEALTHY", "service": "selia-mlops-api"}

    @app.get("/ready", tags=["Health"])
    def ready() -> dict[str, Any]:
        try:
            _, info = runtime.ensure_loaded()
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

    @app.post("/predict", tags=["Inference"], dependencies=[Depends(require_api_key)])
    def predict(payload: LeadFeaturesPayload) -> dict[str, Any]:
        features = payload.model_dump(exclude={"lead_id"})
        return _score_features(features=features, lead_id=payload.lead_id, feature_source="payload")

    @app.post("/predict/by-lead", tags=["Inference"], dependencies=[Depends(require_api_key)])
    def predict_by_lead(req: FeastLeadPredictRequest) -> dict[str, Any]:
        online = fetch_online_features([req.lead_id])
        if req.lead_id not in online:
            PREDICTION_ERRORS_TOTAL.labels(error_type="feast_not_found").inc()
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Lead {req.lead_id} not found in Feast online store.",
            )
        return _score_features(
            features=online[req.lead_id],
            lead_id=req.lead_id,
            feature_source="feast_online",
        )

    @app.get("/predictions", tags=["History"], dependencies=[Depends(require_api_key)])
    def list_predictions(limit: int = 50) -> dict[str, Any]:
        rows = store.list_predictions(limit=min(max(limit, 1), 500))
        return {"count": len(rows), "items": rows}

    @app.post("/ground-truth", tags=["Monitoring"], dependencies=[Depends(require_api_key)])
    def record_ground_truth(payload: GroundTruthPayload) -> dict[str, Any]:
        try:
            updated = store.record_ground_truth(
                actual_label=payload.actual_label,
                prediction_id=payload.prediction_id,
                lead_id=payload.lead_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated == 0:
            raise HTTPException(status_code=404, detail="No matching prediction record found.")
        return {"status": "RECORDED", "updated_rows": updated}

    @app.get("/evaluation/delayed", tags=["Monitoring"], dependencies=[Depends(require_api_key)])
    def delayed_evaluation(model_version: str | None = None) -> dict[str, Any]:
        summary = evaluate_delayed_ground_truth(
            db_path=store.db_path,
            model_version=model_version,
        )
        if summary.get("accuracy") is not None:
            DELAYED_GROUND_TRUTH_ACCURACY.set(float(summary["accuracy"]))
        return summary

    @app.post("/monitoring/drift/simulate", tags=["Monitoring"], dependencies=[Depends(require_api_key)])
    def simulate_drift() -> dict[str, Any]:
        if not TRAIN_PATH.exists() or not DRIFT_BATCH_PATH.exists():
            raise HTTPException(status_code=404, detail="Reference or drift dataset not prepared.")
        ref_df = pd.read_parquet(TRAIN_PATH)
        cur_df = pd.read_parquet(DRIFT_BATCH_PATH)
        model, _ = runtime.ensure_loaded()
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

    @app.get("/model/champion", tags=["Registry"], dependencies=[Depends(require_api_key)])
    def champion_info() -> dict[str, Any]:
        return get_champion_info(model_name=model_name, tracking_uri=tracking_uri)

    @app.post("/model/promote", tags=["Registry"], dependencies=[Depends(require_api_key)])
    def promote_model(payload: ModelActionPayload) -> dict[str, Any]:
        if payload.target_version is None:
            raise HTTPException(status_code=400, detail="target_version is required for promotion.")
        res = promote_model_version(
            version=payload.target_version,
            model_name=model_name,
            reason=payload.reason,
            tracking_uri=tracking_uri,
        )
        runtime.reload()
        return res

    @app.post("/model/rollback", tags=["Registry"], dependencies=[Depends(require_api_key)])
    def rollback_model(payload: ModelActionPayload) -> dict[str, Any]:
        res = rollback_to_previous_champion(
            model_name=model_name,
            target_version=payload.target_version,
            reason=payload.reason,
            tracking_uri=tracking_uri,
        )
        runtime.reload()
        return res

    return app


app = create_app()
