"""Tests for Evidently + custom statistical drift controls and delayed ground-truth evaluation."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from selia_mlops.config import ALL_FEATURES
from selia_mlops.monitoring.delayed_eval import evaluate_delayed_ground_truth
from selia_mlops.monitoring.drift import run_drift_analysis
from selia_mlops.serving.storage import PredictionStore
from selia_mlops.training.registry import load_champion_model


def test_drift_detection_separates_clean_vs_drifted_batches(
    prepared_data: dict[str, Path],
    trained_registry: dict,
    tmp_path: Path,
) -> None:
    ref_df = pd.read_parquet(prepared_data["train"])
    clean_df = pd.read_parquet(prepared_data["val"])
    drift_df = pd.read_parquet(prepared_data["drift_batch"])

    model, _ = load_champion_model(
        model_name=trained_registry["registered_model_name"],
        tracking_uri=trained_registry["tracking_uri"],
    )
    ref_probs = model.predict_proba(ref_df[ALL_FEATURES])[:, 1]
    clean_probs = model.predict_proba(clean_df[ALL_FEATURES])[:, 1]
    drift_probs = model.predict_proba(drift_df[ALL_FEATURES])[:, 1]

    clean_res = run_drift_analysis(
        ref_df,
        clean_df,
        output_dir=tmp_path,
        report_prefix="clean",
        reference_probs=ref_probs,
        current_probs=clean_probs,
    )
    drift_res = run_drift_analysis(
        ref_df,
        drift_df,
        output_dir=tmp_path,
        report_prefix="drifted",
        reference_probs=ref_probs,
        current_probs=drift_probs,
    )

    assert Path(drift_res["html_report"]).exists()
    assert Path(drift_res["json_report"]).exists()
    assert drift_res["overall_drift_alert"] is True
    assert drift_res["custom_controls"]["max_psi"] > 0.20
    assert drift_res["prediction_shift"]["drifted"] is True
    assert clean_res["custom_controls"]["max_psi"] < drift_res["custom_controls"]["max_psi"]


def test_delayed_ground_truth_evaluation_detects_degradation(tmp_path: Path) -> None:
    db_path = tmp_path / "predictions.db"
    store = PredictionStore(db_path=db_path)

    # Log 10 predictions with wrong delayed outcomes (40% accuracy -> triggers alert)
    for i in range(10):
        pid = store.log_prediction(
            lead_id=f"LEAD-GT-{i}",
            model_name="selia-test-model",
            model_version="2",
            algorithm="candidate_gradient_boosting",
            feature_source="payload",
            features={"estimated_amount_mad": 50000.0},
            predicted_label=1,
            probability=0.82,
            latency_ms=4.2,
        )
        actual = 1 if i < 4 else 0
        updated = store.record_ground_truth(prediction_id=pid, actual_label=actual)
        assert updated == 1

    report_path = tmp_path / "delayed_eval.json"
    summary = evaluate_delayed_ground_truth(
        db_path=db_path,
        model_version="2",
        min_accuracy_threshold=0.65,
        report_path=report_path,
    )
    assert summary["labeled_count"] == 10
    assert summary["accuracy"] == 0.4
    assert summary["degradation_alert"] is True
    assert summary["status"] == "DEGRADED"
    assert report_path.exists()
