"""Tests for FastAPI MLOps serving, API-key protection, SQLite history, and Prometheus metrics."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from selia_mlops.serving.app import create_app

VALID_PAYLOAD = {
    "lead_id": "LEAD-API-001",
    "estimated_amount_mad": 120000.0,
    "discount_pct": 6.5,
    "interactions_count": 10,
    "response_time_hours": 1.2,
    "days_in_stage": 5,
    "account_tenure_months": 30,
    "has_voice_contact": 1,
    "channel": "voice",
    "segment": "enterprise",
    "region": "casablanca",
}


def test_api_key_protection_fail_closed_and_401(
    trained_registry: dict, tmp_path: Path
) -> None:
    app_no_key = create_app(
        api_key="",
        db_path=tmp_path / "no_key.db",
        tracking_uri=trained_registry["tracking_uri"],
        model_name=trained_registry["registered_model_name"],
    )
    client_no_key = TestClient(app_no_key)
    res_503 = client_no_key.post("/predict", json=VALID_PAYLOAD)
    assert res_503.status_code == 503

    app = create_app(
        api_key="test-secret-key",
        db_path=tmp_path / "auth.db",
        tracking_uri=trained_registry["tracking_uri"],
        model_name=trained_registry["registered_model_name"],
    )
    client = TestClient(app)
    assert client.post("/predict", json=VALID_PAYLOAD).status_code == 401
    assert (
        client.post("/predict", json=VALID_PAYLOAD, headers={"X-API-Key": "wrong"}).status_code
        == 401
    )


def test_predict_sqlite_history_ground_truth_and_metrics(
    trained_registry: dict, tmp_path: Path
) -> None:
    api_key = "selia-academic-test-key"
    headers = {"X-API-Key": api_key}
    app = create_app(
        api_key=api_key,
        db_path=tmp_path / "serving.db",
        tracking_uri=trained_registry["tracking_uri"],
        model_name=trained_registry["registered_model_name"],
    )
    client = TestClient(app)

    assert client.get("/health").status_code == 200
    ready = client.get("/ready")
    assert ready.status_code == 200
    assert ready.json()["status"] == "READY"

    pred_res = client.post("/predict", json=VALID_PAYLOAD, headers=headers)
    assert pred_res.status_code == 200
    body = pred_res.json()
    assert body["lead_id"] == "LEAD-API-001"
    assert 0.0 <= body["win_probability"] <= 1.0
    assert body["predicted_label"] in (0, 1)

    history = client.get("/predictions", headers=headers)
    assert history.status_code == 200
    assert history.json()["count"] == 1
    assert history.json()["items"][0]["prediction_id"] == body["prediction_id"]

    gt_res = client.post(
        "/ground-truth",
        json={"prediction_id": body["prediction_id"], "actual_label": 1},
        headers=headers,
    )
    assert gt_res.status_code == 200
    assert gt_res.json()["updated_rows"] == 1

    eval_res = client.get("/evaluation/delayed", headers=headers)
    assert eval_res.status_code == 200
    assert eval_res.json()["labeled_count"] == 1

    metrics_res = client.get("/metrics")
    assert metrics_res.status_code == 200
    assert "selia_mlops_predictions_total" in metrics_res.text
    assert "selia_mlops_prediction_latency_seconds" in metrics_res.text
