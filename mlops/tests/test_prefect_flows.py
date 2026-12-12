"""Tests for Prefect 3 training and monitoring orchestration flows."""

from __future__ import annotations

from selia_mlops.orchestration.flows import (
    monitoring_and_retraining_flow,
    training_and_promotion_flow,
)


def test_prefect_training_and_monitoring_flows() -> None:
    train_out = training_and_promotion_flow(n_samples=600, seed=42)
    assert train_out["validation"]["status"] == "PASS"
    assert train_out["feast"]["status"] == "MATERIALIZED"
    assert train_out["training"]["gate_passed"] is True

    mon_out = monitoring_and_retraining_flow(retrain_on_drift=False)
    assert mon_out["drift"]["overall_drift_alert"] is True
    assert mon_out["retraining_triggered"] is False
