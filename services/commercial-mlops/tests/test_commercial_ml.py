"""C12 commercial serving package: tenant auth, leak-free training gate, exact explanations, tenant-scoped registry.

Training rows here are a labelled UNIT-TEST FIXTURE generated in code (not customer data, not used as evidence of
real conversion performance)."""
from __future__ import annotations

import math
import random

import pytest
from fastapi.testclient import TestClient

from selia_commercial_ml.auth import derive_tenant_key, verify_tenant
from selia_commercial_ml.trainer import (
    TrainingInputError, canonical_dataset_sha256, explain_linear, train_binary,
)

NAMES = ["activities", "has_email", "hours_to_first_activity"]


def fixture_rows(n=120, signal=True, seed=7):
    rnd = random.Random(seed)
    rows = []
    for i in range(n):
        a, e, h = rnd.randint(0, 8), rnd.randint(0, 1), rnd.uniform(0, 168)
        logit = (0.8 * a + 1.0 * e - 0.02 * h - 1.5) if signal else 0.0
        y = 1 if rnd.random() < 1 / (1 + math.exp(-logit)) else 0
        rows.append({"event_ts": f"2026-{1 + i * 10 // n:02d}-{1 + i % 27:02d}T00:00:{i % 60:02d}+00:00",
                     "split": "train" if i < int(n * 0.7) else "test", "label": y,
                     "features": {"activities": a, "has_email": e, "hours_to_first_activity": round(h, 3)}})
    rows.sort(key=lambda r: r["event_ts"])
    for i, r in enumerate(rows):
        r["split"] = "train" if i < int(n * 0.7) else "test"
    return rows


def test_derived_key_binds_exactly_one_tenant():
    k = derive_tenant_key("s", "tenant-a")
    assert verify_tenant("s", "tenant-a", k) == "tenant-a"
    assert verify_tenant("s", "tenant-b", k) is None            # a key never crosses tenants
    assert verify_tenant("other-secret", "tenant-a", k) is None  # academic/other secrets never verify
    assert verify_tenant("s", "../etc", derive_tenant_key("s", "../etc")) is None


def test_gate_passes_on_signal_and_rejects_noise():
    ok = train_binary("lead_scoring", NAMES, fixture_rows(signal=True))
    assert ok.gate_passed and ok.metrics["test_roc_auc"] >= 0.6
    assert ok.metrics["test_brier"] < ok.baseline_metrics["test_brier"]
    strict = train_binary("lead_scoring", NAMES, fixture_rows(signal=True), min_roc_auc=0.99)
    assert not strict.gate_passed and any("below the tenant gate" in r for r in strict.gate_reasons)


def test_policy_cannot_lower_the_platform_floor():
    r = train_binary("lead_scoring", NAMES, fixture_rows(), min_roc_auc=0.1)
    assert r.metrics["gate_min_roc_auc"] == 0.6


def test_look_ahead_split_is_refused():
    rows = fixture_rows()
    rows[0]["split"], rows[-1]["split"] = "test", "train"     # a future row in train
    with pytest.raises(TrainingInputError, match="look-ahead"):
        train_binary("lead_scoring", NAMES, rows)


def test_single_class_test_partition_fails_gate_without_fabrication():
    rows = fixture_rows()
    for r in rows:
        if r["split"] == "test":
            r["label"] = 0
    res = train_binary("churn", NAMES, rows)
    assert not res.gate_passed and res.pipeline is None and "single class" in res.gate_reasons[0]


def test_explanation_contributions_reconstruct_the_logit():
    res = train_binary("lead_scoring", NAMES, fixture_rows())
    x = {"activities": 6, "has_email": 1, "hours_to_first_activity": 3.0}
    drivers = explain_linear(res.pipeline, NAMES, x, top=len(NAMES))
    logit = sum(d["contribution_logit"] for d in drivers) + float(res.pipeline.named_steps["clf"].intercept_[0])
    p = res.pipeline.predict_proba([[x[n] for n in NAMES]])[0, 1]
    assert abs(1 / (1 + math.exp(-logit)) - p) < 1e-3
    assert {d["direction"] for d in drivers} <= {"positive", "negative", "neutral"}


def test_dataset_hash_is_order_independent():
    rows = fixture_rows()
    assert canonical_dataset_sha256(NAMES, rows) == canonical_dataset_sha256(NAMES, list(reversed(rows)))


@pytest.fixture(scope="module")
def client():
    from selia_commercial_ml.app import app
    return TestClient(app)


def _h(tenant, admin=True):
    h = {"X-Selia-Tenant-ID": tenant, "X-API-Key": derive_tenant_key("unit-test-tenant-secret", tenant)}
    if admin:
        h["X-Admin-Key"] = "unit-test-admin"
    return h


SENT_SHA = canonical_dataset_sha256(NAMES, fixture_rows(seed=7))


def _train(client, tenant, c=1.0, min_roc=0.6, seed=7):
    rows = fixture_rows(seed=seed)
    body = {"model_family": "lead_scoring", "feature_names": NAMES, "rows": rows,
            "dataset_sha256": canonical_dataset_sha256(NAMES, rows), "regularization_c": c, "min_roc_auc": min_roc,
            "selia_run_id": "unit-run-0001"}
    return client.post("/commercial/train", json=body, headers=_h(tenant))


def test_tenant_scoped_lifecycle_and_cross_tenant_denial(client):
    a, b = "tenant-unit-a", "tenant-unit-b"
    assert client.get("/commercial/overview", headers={"X-Selia-Tenant-ID": a, "X-API-Key": "academic-key"}).status_code == 401
    assert client.get("/commercial/overview", headers={**_h(b, False), "X-Selia-Tenant-ID": a}).status_code == 401
    assert client.post("/commercial/predict/lead_scoring", json={"features": {n: 1 for n in NAMES}},
                       headers=_h(a, False)).status_code == 404          # no champion yet: no silent fallback
    v1 = _train(client, a, c=0.1).json()
    v2 = _train(client, a, c=1.0).json()
    rej = _train(client, a, min_roc=0.99).json()
    assert v1["gate_passed"] and v2["gate_passed"] and not rej["gate_passed"]
    assert client.post("/commercial/model/promote", json={"model_family": "lead_scoring", "version": rej["mlflow_model_version"]},
                       headers=_h(a)).status_code == 409                # rejected version can never be champion
    assert client.post("/commercial/model/promote", json={"model_family": "lead_scoring", "version": v2["mlflow_model_version"]},
                       headers=_h(a, admin=False)).status_code == 403
    p = client.post("/commercial/model/promote", json={"model_family": "lead_scoring", "version": v2["mlflow_model_version"]}, headers=_h(a))
    assert p.status_code == 200, p.text
    pred = client.post("/commercial/predict/lead_scoring", json={"subject_id": "L1", "features": {n: 1 for n in NAMES}}, headers=_h(a, False)).json()
    assert pred["provenance"] == "tenant_historical" and pred["model_version"] == v2["mlflow_model_version"]
    assert pred["is_production_conversion_validated"] is False and 3 <= len(pred["explanation"]["drivers"]) <= 5
    assert pred["dataset_sha256"] == SENT_SHA and pred["mlflow_run_id"] == v2["mlflow_run_id"]
    # tenant B: cannot promote / roll back / predict with A's model
    assert client.post("/commercial/model/promote", json={"model_family": "lead_scoring", "version": v2["mlflow_model_version"]}, headers=_h(b)).status_code == 404
    assert client.post("/commercial/model/rollback", json={"model_family": "lead_scoring", "version": v1["mlflow_model_version"]}, headers=_h(b)).status_code == 404
    assert client.post("/commercial/predict/lead_scoring", json={"features": {n: 1 for n in NAMES}}, headers=_h(b, False)).status_code == 404
    assert client.get("/commercial/predictions", headers=_h(b, False)).json()["count"] == 0
    r = client.post("/commercial/model/rollback", json={"model_family": "lead_scoring", "version": v1["mlflow_model_version"]}, headers=_h(a))
    assert r.status_code == 200 and r.json()["active_champion_version"] == v1["mlflow_model_version"]
    pred1 = client.post("/commercial/predict/lead_scoring", json={"features": {n: 1 for n in NAMES}}, headers=_h(a, False)).json()
    assert pred1["model_version"] == v1["mlflow_model_version"]
    ov = client.get("/commercial/overview", headers=_h(a, False)).json()
    assert ov["families"]["lead_scoring"]["champion"]["version"] == v1["mlflow_model_version"] and ov["prediction_count"] == 2


def test_dataset_hash_contract_matches_the_selia_backend():
    """The backend fingerprints the rows it sends; this side recomputes it. Both functions must agree byte-for-byte."""
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[3] / "src" / "backend" / "ml" / "features.py"
    spec = importlib.util.spec_from_file_location("selia_backend_features", path)
    backend = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backend)
    rows = fixture_rows(seed=11)
    assert backend.canonical_dataset_sha256(NAMES, rows) == canonical_dataset_sha256(NAMES, rows)
