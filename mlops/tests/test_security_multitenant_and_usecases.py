"""Tests for tenant-bound credentials, fail-closed admin RBAC, cached runtimes,
SQLite WAL concurrency, Feast tenant isolation, and unified prediction history
across lead scoring, sales forecasting, and customer churn.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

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


def test_tenant_bound_credentials_block_header_spoofing_and_cross_tenant_access(
    trained_registry: dict, tmp_path: Path
) -> None:
    app = create_app(
        tenant_api_keys={
            "atlas-secret-key": "tenant-atlas",
            "acme-secret-key": "tenant-acme",
        },
        admin_api_key="admin-secret-key",
        db_path=tmp_path / "mt.db",
        tracking_uri=trained_registry["tracking_uri"],
        model_name=trained_registry["registered_model_name"],
    )
    client = TestClient(app)

    # Tenant Atlas logs a prediction with Idempotency-Key (bound automatically to tenant-atlas)
    h_atlas = {"X-API-Key": "atlas-secret-key", "Idempotency-Key": "idem-001"}
    r1 = client.post("/predict", json=SAMPLE_PAYLOAD, headers=h_atlas)
    assert r1.status_code == 200
    assert r1.json()["tenant_id"] == "tenant-atlas"
    assert r1.json()["idempotent_replay"] is False
    pid = r1.json()["prediction_id"]

    # Replay with same Idempotency-Key returns same prediction_id without duplicating row
    r2 = client.post("/predict", json=SAMPLE_PAYLOAD, headers=h_atlas)
    assert r2.status_code == 200
    assert r2.json()["idempotent_replay"] is True
    assert r2.json()["prediction_id"] == pid

    # NEGATIVE TEST: Atlas credential trying to spoof X-Tenant-ID: tenant-acme is BLOCKED (403)
    spoof_hist = client.get(
        "/predictions",
        headers={"X-API-Key": "atlas-secret-key", "X-Tenant-ID": "tenant-acme"},
    )
    assert spoof_hist.status_code == 403

    spoof_feast = client.post(
        "/predict/by-lead",
        json={"lead_id": "LEAD-10001"},
        headers={"X-API-Key": "atlas-secret-key", "X-Tenant-ID": "tenant-acme"},
    )
    assert spoof_feast.status_code == 403

    spoof_gt = client.post(
        "/ground-truth",
        json={"prediction_id": pid, "actual_label": 1},
        headers={"X-API-Key": "acme-secret-key", "X-Tenant-ID": "tenant-atlas"},
    )
    assert spoof_gt.status_code == 403

    # NEGATIVE TEST: Acme credential sees 0 Atlas predictions and cannot label Atlas prediction
    h_acme = {"X-API-Key": "acme-secret-key"}
    hist_acme = client.get("/predictions", headers=h_acme)
    assert hist_acme.status_code == 200
    assert hist_acme.json()["tenant_id"] == "tenant-acme"
    assert hist_acme.json()["count"] == 0

    gt_cross = client.post(
        "/ground-truth",
        json={"prediction_id": pid, "actual_label": 1},
        headers=h_acme,
    )
    assert gt_cross.status_code == 404


def test_admin_endpoints_fail_closed_without_admin_key_and_reject_tenant_keys(
    trained_registry: dict, tmp_path: Path
) -> None:
    # 1. When admin_api_key is unconfigured (""), ALL admin endpoints MUST fail closed (503)
    app_no_admin = create_app(
        tenant_api_keys={"atlas-key": "tenant-atlas"},
        admin_api_key="",
        db_path=tmp_path / "no_admin.db",
        tracking_uri=trained_registry["tracking_uri"],
        model_name=trained_registry["registered_model_name"],
    )
    c_no_admin = TestClient(app_no_admin)
    for path, body in [
        ("/model/promote", {"target_version": "1", "reason": "escalate"}),
        ("/model/rollback", {"reason": "escalate"}),
        ("/monitoring/drift/simulate", None),
    ]:
        res = c_no_admin.post(path, json=body, headers={"X-API-Key": "atlas-key"})
        assert res.status_code == 503, f"{path} should fail closed (503), got {res.status_code}"

    # 2. When admin_api_key IS configured, ordinary tenant key (even in X-Admin-Key) gets 403
    app_admin = create_app(
        tenant_api_keys={"atlas-key": "tenant-atlas"},
        admin_api_key="real-admin-key",
        db_path=tmp_path / "with_admin.db",
        tracking_uri=trained_registry["tracking_uri"],
        model_name=trained_registry["registered_model_name"],
    )
    c_admin = TestClient(app_admin)
    assert (
        c_admin.post(
            "/model/rollback",
            json={"reason": "unauth"},
            headers={"X-API-Key": "atlas-key"},
        ).status_code
        == 403
    )
    assert (
        c_admin.post(
            "/model/promote",
            json={"target_version": "1", "reason": "unauth"},
            headers={"X-Admin-Key": "atlas-key"},
        ).status_code
        == 403
    )
    assert (
        c_admin.post(
            "/monitoring/drift/simulate",
            headers={"X-API-Key": "atlas-key"},
        ).status_code
        == 403
    )


def test_sqlite_wal_concurrent_predictions(trained_registry: dict, tmp_path: Path) -> None:
    app = create_app(
        tenant_api_keys={"atlas-key": "tenant-atlas"},
        admin_api_key="admin-key",
        db_path=tmp_path / "concurrent.db",
        tracking_uri=trained_registry["tracking_uri"],
        model_name=trained_registry["registered_model_name"],
    )
    client = TestClient(app)

    def _call(idx: int) -> int:
        res = client.post(
            "/predict",
            json={**SAMPLE_PAYLOAD, "lead_id": f"LEAD-CONC-{idx}"},
            headers={"X-API-Key": "atlas-key"},
        )
        return res.status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        statuses = list(pool.map(_call, range(16)))
    assert all(s == 200 for s in statuses)

    hist = client.get("/predictions?limit=50", headers={"X-API-Key": "atlas-key"})
    assert hist.json()["count"] == 16


def test_feast_tenant_isolation() -> None:
    apply_and_materialize()
    # LEAD-10000 belongs to tenant-atlas (index 0 % 2 == 0)
    atlas_res = fetch_online_features(["LEAD-10000"], tenant_id="tenant-atlas")
    acme_res = fetch_online_features(["LEAD-10000"], tenant_id="tenant-acme")
    assert "LEAD-10000" in atlas_res
    assert "LEAD-10000" not in acme_res


def test_forecasting_and_churn_cached_serving_sqlite_history_and_delayed_eval(
    trained_registry: dict, tmp_path: Path
) -> None:
    tracking_uri = trained_registry["tracking_uri"]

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

    # Serve both via FastAPI with cached ModelRuntimes, SQLite logging, idempotency & delayed eval
    app = create_app(
        tenant_api_keys={"atlas-key": "tenant-atlas"},
        admin_api_key="admin-key",
        db_path=tmp_path / "all_models.db",
        tracking_uri=tracking_uri,
        model_name=trained_registry["registered_model_name"],
        forecast_model_name="test-forecast-model",
        churn_model_name="test-churn-model",
    )
    client = TestClient(app)

    fc_payload = {
        "day_of_week": 2,
        "day_of_month": 15,
        "month": 11,
        "lag_1": 72000.0,
        "lag_7": 69500.0,
        "rolling_mean_7": 71000.0,
        "active_quotes": 32,
    }
    r_fc1 = client.post(
        "/predict/forecast",
        json=fc_payload,
        headers={"X-API-Key": "atlas-key", "Idempotency-Key": "fc-idem-1"},
    )
    assert r_fc1.status_code == 200
    assert r_fc1.json()["task_type"] == "sales_forecasting"
    fc_pid = r_fc1.json()["prediction_id"]

    r_fc2 = client.post(
        "/predict/forecast",
        json=fc_payload,
        headers={"X-API-Key": "atlas-key", "Idempotency-Key": "fc-idem-1"},
    )
    assert r_fc2.json()["idempotent_replay"] is True
    assert r_fc2.json()["prediction_id"] == fc_pid

    # Record delayed regression ground truth & evaluate MAE/RMSE/MAPE
    gt_fc = client.post(
        "/ground-truth",
        json={"prediction_id": fc_pid, "actual_value": 73500.0},
        headers={"X-API-Key": "atlas-key"},
    )
    assert gt_fc.status_code == 200
    eval_fc = client.get(
        "/evaluation/delayed?task_type=sales_forecasting",
        headers={"X-API-Key": "atlas-key"},
    )
    assert eval_fc.status_code == 200
    assert eval_fc.json()["labeled_count"] == 1
    assert "mae" in eval_fc.json() and "mape" in eval_fc.json()

    # Churn prediction + SQLite history + delayed classification ground truth
    ch_payload = {
        "account_id": "ACC-CHURN-1",
        "orders_last_90d": 1,
        "revenue_last_90d_mad": 8500.0,
        "days_since_last_order": 75,
        "support_tickets_90d": 6,
        "avg_payment_delay_days": 22.0,
        "account_tenure_months": 8,
    }
    r_ch1 = client.post(
        "/predict/churn",
        json=ch_payload,
        headers={"X-API-Key": "atlas-key", "Idempotency-Key": "ch-idem-1"},
    )
    assert r_ch1.status_code == 200
    assert r_ch1.json()["task_type"] == "customer_churn"
    ch_pid = r_ch1.json()["prediction_id"]

    r_ch2 = client.post(
        "/predict/churn",
        json=ch_payload,
        headers={"X-API-Key": "atlas-key", "Idempotency-Key": "ch-idem-1"},
    )
    assert r_ch2.json()["idempotent_replay"] is True
    assert r_ch2.json()["prediction_id"] == ch_pid

    assert (
        client.post(
            "/ground-truth",
            json={"prediction_id": ch_pid, "actual_label": 1},
            headers={"X-API-Key": "atlas-key"},
        ).status_code
        == 200
    )
    eval_ch = client.get(
        "/evaluation/delayed?task_type=customer_churn",
        headers={"X-API-Key": "atlas-key"},
    )
    assert eval_ch.status_code == 200
    assert eval_ch.json()["labeled_count"] == 1
    assert "accuracy" in eval_ch.json()

    # Filtered history by task_type
    hist_fc = client.get("/predictions?task_type=sales_forecasting", headers={"X-API-Key": "atlas-key"}).json()
    hist_ch = client.get("/predictions?task_type=customer_churn", headers={"X-API-Key": "atlas-key"}).json()
    assert hist_fc["count"] == 1
    assert hist_ch["count"] == 1
