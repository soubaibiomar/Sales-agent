"""Delayed ground-truth evaluation against SQLite prediction history for all 3 model types."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sklearn.metrics import (
    accuracy_score,
    brier_score_loss,
    f1_score,
    mean_absolute_error,
    mean_absolute_percentage_error,
    precision_score,
    recall_score,
    roc_auc_score,
    root_mean_squared_error,
)

from selia_mlops.config import PREDICTIONS_DB_PATH, REPORTS_DIR
from selia_mlops.serving.storage import PredictionStore


def evaluate_delayed_ground_truth(
    db_path: Path = PREDICTIONS_DB_PATH,
    model_version: str | None = None,
    tenant_id: str | None = None,
    task_type: str = "lead_scoring",
    min_accuracy_threshold: float = 0.65,
    max_mape_threshold: float = 0.20,
    report_path: Path | None = None,
) -> dict[str, Any]:
    """Compute realized production metrics on predictions that received delayed ground truth."""
    store = PredictionStore(db_path=db_path)
    rows = store.fetch_labeled_predictions(
        model_version=model_version,
        tenant_id=tenant_id,
        task_type=task_type,
    )

    if not rows:
        return {
            "status": "NO_GROUND_TRUTH",
            "task_type": task_type,
            "labeled_count": 0,
            "model_version": model_version,
            "degradation_alert": False,
        }

    if task_type == "sales_forecasting":
        y_true = [float(r["actual_value"]) for r in rows]
        y_pred = [float(r["predicted_value"]) for r in rows]
        mae = round(float(mean_absolute_error(y_true, y_pred)), 2)
        rmse = round(float(root_mean_squared_error(y_true, y_pred)), 2)
        mape = round(float(mean_absolute_percentage_error(y_true, y_pred)), 4)
        degradation_alert = mape > max_mape_threshold
        summary: dict[str, Any] = {
            "status": "DEGRADED" if degradation_alert else "HEALTHY",
            "task_type": task_type,
            "labeled_count": len(rows),
            "model_version": model_version or "all",
            "mae": mae,
            "rmse": rmse,
            "mape": mape,
            "max_mape_threshold": max_mape_threshold,
            "degradation_alert": degradation_alert,
        }
    else:
        y_true_cls = [int(r["actual_label"]) for r in rows]
        y_pred_cls = [int(r["predicted_label"]) for r in rows]
        y_prob_cls = [float(r["probability"]) for r in rows]

        acc = round(float(accuracy_score(y_true_cls, y_pred_cls)), 4)
        prec = round(float(precision_score(y_true_cls, y_pred_cls, zero_division=0)), 4)
        rec = round(float(recall_score(y_true_cls, y_pred_cls, zero_division=0)), 4)
        f1 = round(float(f1_score(y_true_cls, y_pred_cls, zero_division=0)), 4)
        brier = round(float(brier_score_loss(y_true_cls, y_prob_cls)), 4)
        roc_auc = (
            round(float(roc_auc_score(y_true_cls, y_prob_cls)), 4)
            if len(set(y_true_cls)) == 2
            else None
        )
        degradation_alert = acc < min_accuracy_threshold
        summary = {
            "status": "DEGRADED" if degradation_alert else "HEALTHY",
            "task_type": task_type,
            "labeled_count": len(rows),
            "model_version": model_version or "all",
            "accuracy": acc,
            "precision": prec,
            "recall": rec,
            "f1": f1,
            "roc_auc": roc_auc,
            "brier_score": brier,
            "min_accuracy_threshold": min_accuracy_threshold,
            "degradation_alert": degradation_alert,
        }

    out_path = report_path or (REPORTS_DIR / "delayed_evaluation.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
