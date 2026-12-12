"""Delayed ground-truth evaluation against SQLite prediction history."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sklearn.metrics import (
    accuracy_score,
    brier_score_loss,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)

from selia_mlops.config import PREDICTIONS_DB_PATH, REPORTS_DIR
from selia_mlops.serving.storage import PredictionStore


def evaluate_delayed_ground_truth(
    db_path: Path = PREDICTIONS_DB_PATH,
    model_version: str | None = None,
    tenant_id: str | None = None,
    min_accuracy_threshold: float = 0.65,
    report_path: Path | None = None,
) -> dict[str, Any]:
    """Compute realized production metrics on predictions that received delayed ground truth."""
    store = PredictionStore(db_path=db_path)
    rows = store.fetch_labeled_predictions(model_version=model_version, tenant_id=tenant_id)

    if not rows:
        return {
            "status": "NO_GROUND_TRUTH",
            "labeled_count": 0,
            "model_version": model_version,
            "degradation_alert": False,
        }

    y_true = [int(r["actual_label"]) for r in rows]
    y_pred = [int(r["predicted_label"]) for r in rows]
    y_prob = [float(r["probability"]) for r in rows]

    acc = round(float(accuracy_score(y_true, y_pred)), 4)
    prec = round(float(precision_score(y_true, y_pred, zero_division=0)), 4)
    rec = round(float(recall_score(y_true, y_pred, zero_division=0)), 4)
    f1 = round(float(f1_score(y_true, y_pred, zero_division=0)), 4)
    brier = round(float(brier_score_loss(y_true, y_prob)), 4)
    roc_auc = (
        round(float(roc_auc_score(y_true, y_prob)), 4) if len(set(y_true)) == 2 else None
    )

    degradation_alert = acc < min_accuracy_threshold
    summary = {
        "status": "DEGRADED" if degradation_alert else "HEALTHY",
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

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    else:
        default_out = REPORTS_DIR / "delayed_evaluation.json"
        default_out.parent.mkdir(parents=True, exist_ok=True)
        default_out.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    return summary
