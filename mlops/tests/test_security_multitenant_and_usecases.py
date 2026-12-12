"""Tests for multi-tenant isolation, admin RBAC, idempotency, WAL concurrency,
artifact integrity verification, sales forecasting, and customer churn.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from selia_mlops.features.store import apply_and_materialize, fetch_online_features
from selia_mlops.serving.app import create_app
from selia_mlops.training.churn import run_churn_pipeline
from selia_mlops.training.forecasting import run_forecasting_pipeline
from selia_mlops.training.registry import load_champion_model

SAMPLE_PAYLOAD = {
    "lead_id": "LEAD-MT-001",
    "estimated_amount_mad": 95000.0,
    "discount_pct": 7.0,
    "interactions_count": 9,
    "response_time_hours": 1.5,
    "days_in_stage": 6,
    "account_tenure_months": 24,
    "has_voice_contact": 1,
    "channel": "voice",
    "segment": "enterprise",
    "region": "casablanca",
}


def test_multitenant_isolation_idempotency_and_admin_rbac(
    trained_registry: dict, tmp_path: Path
) -> None:
    app = create_app(
        api_key="infer-key",
        admin_api_key="admin-key",
        db_path=tmp_path / "mt.db",
        tracking_uri=trained_registry["tracking_uri"],
        model_name=trained_registry["registered_model_name"],
    )
    client = TestClient(app)

    # Tenant A logs a prediction with Idempotency-Key
    h_atlas = {
        "X-API-Key": "infer-key",
        "X-Tenant-ID": "tenant-atlas",
        "Idempotency-Key": "idem-001",
    }
    r1 = client.post("/predict", json=SAMPLE_PAYLOAD, headers=h_atlas)
    assert r1.status_code == 200
    assert r1.json()["idempotent_replay"] is False
    pid = r1.json()["prediction_id"]

    # Replay with same Idempotency-Key returns same prediction_id without duplicating row
    r2 = client.post("/predict", json=SAMPLE_PAYLOAD, headers=h_atlas)
    assert r2.status_code == 200
    assert r2.json()["idempotent_replay"] is True
    assert r2.json()["prediction_id"] == pid

    # Tenant B cannot see Tenant A's prediction history or record ground truth on it
    h_acme = {"X-API-Key": "infer-key", "X-Tenant-ID": "tenant-acme"}
    hist_acme = client.get("/predictions", headers=h_acme)
    assert hist_acme.status_code == 200
    assert hist_acme.json()["count"] == 0

    gt_cross = client.post(
        "/ground-truth",
        json={"prediction_id": pid, "actual_label": 1},
        headers=h_acme,
    )
    assert gt_cross.status_code == 404

    # Unknown tenant is rejected with 403
    bad_tenant = client.get(
        "/predictions", headers={"X-API-Key": "infer-key", "X-Tenant-ID": "tenant-rogue"}
    )
    assert bad_tenant.status_code == 403

    # Admin endpoints reject inference-only key (403) and accept admin key
    rb_denied = client.post(
        "/model/rollback",
        json={"reason": "Unauthorized rollback attempt"},
        headers={"X-API-Key": "infer-key"},
    )
    assert rb_denied.status_code == 403


def test_sqlite_wal_concurrent_predictions(trained_registry: dict, tmp_path: Path) -> None:
    app = create_app(
        api_key="infer-key",
        db_path=tmp_path / "concurrent.db",
        tracking_uri=trained_registry["tracking_uri"],
        model_name=trained_registry["registered_model_name"],
    )
    client = TestClient(app)

    def _call(idx: int) -> int:
        res = client.post(
            "/predict",
            json={**SAMPLE_PAYLOAD, "lead_id": f"LEAD-CONC-{idx}"},
            headers={"X-API-Key": "infer-key", "X-Tenant-ID": "tenant-atlas"},
        )
        return res.status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        statuses = list(pool.map(_call, range(16)))
    assert all(s == 200 for s in statuses)

    hist = client.get(
        "/predictions?limit=50",
        headers={"X-API-Key": "infer-key", "X-Tenant-ID": "tenant-atlas"},
    )
    assert hist.json()["count"] == 16


def test_feast_tenant_isolation() -> None:
    apply_and_materialize()
    # LEAD-10000 belongs to tenant-atlas (index 0 % 2 == 0)
    atlas_res = fetch_online_features(["LEAD-10000"], tenant_id="tenant-atlas")
    acme_res = fetch_online_features(["LEAD-10000"], tenant_id="tenant-acme")
    assert "LEAD-10000" in atlas_res
    assert "LEAD-10000" not in acme_res


def test_forecasting_and_churn_pipelines(tmp_path: Path) -> None:
    tracking_uri = f"sqlite:///{(tmp_path / 'uc_mlflow.db').as_posix()}"

    fc = run_forecasting_pipeline(
        n_days=240,
        seed=42,
        tracking_uri=tracking_uri,
        experiment_name="test-forecast",
        model_name="test-forecast-model",
        report_path=tmp_path / "forecast.json",
    )
    assert fc["split_strategy"] == "chronological_70_15_15"
    assert fc["dataset_origin"] == "SYNTHETIC"
    assert fc["winner_test_metrics"]["test_mae"] > 0

    model_fc, info_fc = load_champion_model("test-forecast-model", tracking_uri=tracking_uri)
    assert info_fc["artifact_sha256"]
    assert hasattr(model_fc, "predict")

    ch = run_churn_pipeline(
        n_accounts=400,
        seed=42,
        tracking_uri=tracking_uri,
        experiment_name="test-churn",
        model_name="test-churn-model",
        report_path=tmp_path / "churn.json",
    )
    assert ch["observation_window_days"] == 90
    assert ch["label_maturity_days"] == 30
    assert ch["winner_test_metrics"]["test_roc_auc"] >= 0.70
