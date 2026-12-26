"""Leak-free binary training and the quality gate for tenant lead-scoring and churn models.

Inputs are feature rows already extracted by the Selia backend from the tenant's own PostgreSQL history under RLS.
Every row carries `event_ts` and the temporal `split` the backend assigned ("train" = past, "test" = recent); the
split is re-verified here: any training row dated at or after the first test row is a look-ahead and is refused.
Rows are never shuffled, never resampled and never padded with synthetic rows.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

BINARY_FAMILIES = ("lead_scoring", "churn")
ALLOWED_C = (0.01, 0.1, 1.0, 10.0)
ROC_AUC_FLOOR = 0.60          # platform floor; a tenant policy may only raise it
TOP_K_FRACTION = 0.2


class TrainingInputError(ValueError):
    """The submitted dataset violates the contract (hash, schema, temporal split)."""


def canonical_dataset_sha256(feature_names: list[str], rows: list[dict[str, Any]]) -> str:
    """SHA-256 over a canonical JSON form of the dataset: same rows, same hash, on both sides of the wire."""
    canon = [{"event_ts": r["event_ts"], "split": r["split"], "label": int(r["label"]),
              "features": [round(float(r["features"][f]), 6) for f in feature_names]} for r in rows]
    canon.sort(key=lambda r: (r["event_ts"], json.dumps(r["features"]), r["label"]))
    payload = json.dumps({"feature_names": feature_names, "rows": canon}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def feature_schema_sha256(feature_names: list[str]) -> str:
    return hashlib.sha256(json.dumps(feature_names).encode("utf-8")).hexdigest()


@dataclass
class TrainingResult:
    pipeline: Pipeline | None
    metrics: dict[str, Any]
    baseline_metrics: dict[str, Any]
    gate_passed: bool
    gate_reasons: list[str] = field(default_factory=list)
    counts: dict[str, Any] = field(default_factory=dict)


def _matrix(rows: list[dict[str, Any]], names: list[str]) -> tuple[np.ndarray, np.ndarray]:
    X = np.array([[float(r["features"][f]) for f in names] for r in rows], dtype=float)
    y = np.array([int(r["label"]) for r in rows], dtype=int)
    return X, y


def validate_rows(feature_names: list[str], rows: list[dict[str, Any]]) -> tuple[list, list]:
    if not feature_names or len(set(feature_names)) != len(feature_names):
        raise TrainingInputError("feature_names must be a non-empty list of unique names")
    for r in rows:
        if set(r.get("features", {})) != set(feature_names):
            raise TrainingInputError("every row must carry exactly the declared features")
        if r.get("split") not in ("train", "test") or int(r.get("label", -1)) not in (0, 1):
            raise TrainingInputError("split must be train|test and label 0|1")
        for v in r["features"].values():
            if not np.isfinite(float(v)):
                raise TrainingInputError("non-finite feature value")
    train = sorted((r for r in rows if r["split"] == "train"), key=lambda r: r["event_ts"])
    test = sorted((r for r in rows if r["split"] == "test"), key=lambda r: r["event_ts"])
    if not train or not test:
        raise TrainingInputError("temporal split needs both a train (past) and a test (recent) partition")
    if train[-1]["event_ts"] >= test[0]["event_ts"]:
        raise TrainingInputError(
            f"look-ahead in temporal split: last train event {train[-1]['event_ts']} is not before first test event "
            f"{test[0]['event_ts']}")
    return train, test


def recall_at_top_k(y_true: np.ndarray, scores: np.ndarray, fraction: float = TOP_K_FRACTION) -> tuple[float | None, int]:
    k = max(1, int(round(fraction * len(y_true))))
    positives = int(y_true.sum())
    if positives == 0:
        return None, k
    top = np.argsort(-scores, kind="stable")[:k]
    return float(y_true[top].sum() / positives), k


def train_binary(family: str, feature_names: list[str], rows: list[dict[str, Any]], *,
                 c: float = 1.0, min_roc_auc: float = ROC_AUC_FLOOR) -> TrainingResult:
    if family not in BINARY_FAMILIES:
        raise TrainingInputError(f"unsupported binary family {family!r}")
    if c not in ALLOWED_C:
        raise TrainingInputError(f"regularization C must be one of {ALLOWED_C}")
    min_roc_auc = max(float(min_roc_auc), ROC_AUC_FLOOR)
    train, test = validate_rows(feature_names, rows)
    Xtr, ytr = _matrix(train, feature_names)
    Xte, yte = _matrix(test, feature_names)
    counts = {"n_train": len(train), "n_test": len(test), "train_positives": int(ytr.sum()),
              "test_positives": int(yte.sum()), "train_window": [train[0]["event_ts"], train[-1]["event_ts"]],
              "test_window": [test[0]["event_ts"], test[-1]["event_ts"]]}
    reasons: list[str] = []
    if len(set(ytr.tolist())) < 2:
        reasons.append("training partition has a single class")
    if len(set(yte.tolist())) < 2:
        reasons.append("test partition has a single class: ROC-AUC undefined")
    if reasons:
        return TrainingResult(None, {}, {}, False, reasons, counts)

    pipe = Pipeline([("scaler", StandardScaler()), ("clf", LogisticRegression(C=c, max_iter=2000))])
    pipe.fit(Xtr, ytr)
    proba = pipe.predict_proba(Xte)[:, 1]
    prior = float(ytr.mean())
    metrics: dict[str, Any] = {
        "test_roc_auc": round(float(roc_auc_score(yte, proba)), 4),
        "test_pr_auc": round(float(average_precision_score(yte, proba)), 4),
        "test_brier": round(float(brier_score_loss(yte, proba)), 4),
        "test_mean_predicted": round(float(proba.mean()), 4),
        "test_observed_rate": round(float(yte.mean()), 4),
        "calibration_method": "none (logistic-regression probabilities; Brier and mean-predicted vs observed reported)",
    }
    baseline = {
        "method": "constant training prior (majority-rate baseline)",
        "test_roc_auc": 0.5,
        "test_pr_auc": round(float(yte.mean()), 4),
        "test_brier": round(float(brier_score_loss(yte, np.full_like(proba, prior))), 4),
        "train_prior": round(prior, 4),
    }
    if family == "churn":
        r, k = recall_at_top_k(yte, proba)
        metrics["recall_at_top_k"] = None if r is None else round(r, 4)
        metrics["top_k"] = k
        baseline["recall_at_top_k"] = round(k / len(yte), 4)   # expected recall of a random top-k
    if metrics["test_roc_auc"] < min_roc_auc:
        reasons.append(f"test ROC-AUC {metrics['test_roc_auc']} below the tenant gate {min_roc_auc}")
    if metrics["test_brier"] >= baseline["test_brier"]:
        reasons.append(f"Brier {metrics['test_brier']} not better than the prior baseline {baseline['test_brier']}")
    if metrics["test_pr_auc"] <= baseline["test_pr_auc"]:
        reasons.append(f"PR-AUC {metrics['test_pr_auc']} not better than prevalence {baseline['test_pr_auc']}")
    if family == "churn" and metrics.get("recall_at_top_k") is not None and \
            metrics["recall_at_top_k"] <= baseline["recall_at_top_k"]:
        reasons.append("recall@top-k not better than a random ranking")
    metrics["gate_min_roc_auc"] = min_roc_auc
    return TrainingResult(pipe, metrics, baseline, not reasons, reasons, counts)


def explain_linear(pipe: Pipeline, feature_names: list[str], x: dict[str, float], top: int = 5) -> list[dict[str, Any]]:
    """Exact per-feature contributions to the logit of a StandardScaler + LogisticRegression pipeline:
    coef_i * (x_i - mean_i) / scale_i. Positive = pushes the probability up."""
    scaler, clf = pipe.named_steps["scaler"], pipe.named_steps["clf"]
    vec = np.array([float(x[f]) for f in feature_names])
    z = (vec - scaler.mean_) / np.where(scaler.scale_ == 0, 1.0, scaler.scale_)
    contrib = clf.coef_[0] * z
    order = np.argsort(-np.abs(contrib), kind="stable")[:top]
    return [{"feature": feature_names[i], "value": float(vec[i]),
             "direction": "positive" if contrib[i] > 0 else "negative" if contrib[i] < 0 else "neutral",
             "contribution_logit": round(float(contrib[i]), 4), "coefficient": round(float(clf.coef_[0][i]), 4)}
            for i in order]
