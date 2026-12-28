"""Tests for baseline comparison, MLflow tracking, model promotion, and audited rollback."""

from __future__ import annotations

from pathlib import Path

from selia_mlops.training.registry import (
    get_champion_info,
    load_champion_model,
    promote_model_version,
    rollback_to_previous_champion,
)


def test_baseline_comparison_and_champion_promotion(trained_registry: dict) -> None:
    algos = {row["algorithm"] for row in trained_registry["comparison"]}
    assert {
        "baseline_dummy_stratified",
        "baseline_logistic_regression",
        "candidate_random_forest",
        "candidate_gradient_boosting",
    }.issubset(algos)

    assert trained_registry["gate_passed"] is True
    assert trained_registry["winner_algorithm"] != "baseline_dummy_stratified"
    assert trained_registry["winner_test_metrics"]["test_roc_auc"] >= 0.70

    info = get_champion_info(
        model_name=trained_registry["registered_model_name"],
        tracking_uri=trained_registry["tracking_uri"],
    )
    assert info["version"] == str(trained_registry["winner_version"])
    assert info["previous_version"] == str(trained_registry["baseline_version"])


def test_model_rollback_and_repromotion(trained_registry: dict, tmp_path: Path) -> None:
    model_name = trained_registry["registered_model_name"]
    tracking_uri = trained_registry["tracking_uri"]
    audit_path = tmp_path / "audit.jsonl"

    winner_ver = str(trained_registry["winner_version"])
    baseline_ver = str(trained_registry["baseline_version"])

    rollback = rollback_to_previous_champion(
        model_name=model_name,
        reason="Simulated degradation rollback",
        tracking_uri=tracking_uri,
        audit_path=audit_path,
    )
    assert rollback["action"] == "ROLLBACK"
    assert rollback["active_champion_version"] == baseline_ver

    model, info = load_champion_model(model_name=model_name, tracking_uri=tracking_uri)
    assert info["version"] == baseline_ver
    assert hasattr(model, "predict_proba")

    # Restore winner so downstream tests see the best model as champion
    repromoted = promote_model_version(
        version=winner_ver,
        model_name=model_name,
        reason="Restore verified champion after rollback test",
        tracking_uri=tracking_uri,
        audit_path=audit_path,
    )
    assert repromoted["new_champion_version"] == winner_ver
    assert audit_path.exists()
    assert len(audit_path.read_text(encoding="utf-8").splitlines()) == 2
