"""Bounded academic Customer Churn Prediction pipeline.

Uses a documented 90-day observation window and a 30-day label-maturity period
on SYNTHETIC B2B account telemetry to avoid target leakage.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import mlflow
import mlflow.sklearn
import numpy as np
import pandas as pd
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from selia_mlops.config import (
    CHURN_EXPERIMENT_NAME,
    CHURN_MODEL_NAME,
    MLFLOW_ARTIFACT_ROOT,
    REPORTS_DIR,
)
from selia_mlops.training.registry import configure_mlflow, promote_model_version

OBSERVATION_WINDOW_DAYS = 90
LABEL_MATURITY_DAYS = 30

CHURN_FEATURES = [
    "orders_last_90d",
    "revenue_last_90d_mad",
    "days_since_last_order",
    "support_tickets_90d",
    "avg_payment_delay_days",
    "account_tenure_months",
]


def generate_synthetic_churn_dataset(n_accounts: int = 1200, seed: int = 42) -> pd.DataFrame:
    """Generate a SYNTHETIC B2B churn dataset with explicit 90d observation + 30d maturity."""
    rng = np.random.default_rng(seed)
    orders_90d = rng.poisson(lam=4.5, size=n_accounts).clip(0, 40)
    revenue_90d = np.round(
        (orders_90d * rng.lognormal(9.1, 0.5, size=n_accounts) + 1_000.0).clip(500.0, 900_000.0), 2
    )
    days_since_last = rng.integers(1, 90, size=n_accounts)
    support_tickets = rng.poisson(lam=1.8, size=n_accounts).clip(0, 20)
    payment_delay = np.round(rng.exponential(scale=8.0, size=n_accounts).clip(0.0, 60.0), 1)
    tenure = rng.integers(1, 72, size=n_accounts)

    logit = (
        -1.9
        - 0.42 * orders_90d
        + 0.045 * days_since_last
        + 0.45 * support_tickets
        + 0.06 * payment_delay
        - 0.025 * tenure
        + rng.normal(0.0, 0.35, size=n_accounts)
    )
    prob = 1.0 / (1.0 + np.exp(-np.clip(logit, -20.0, 20.0)))
    churned = rng.binomial(1, prob, size=n_accounts).astype(int)

    return pd.DataFrame(
        {
            "account_id": [f"ACC-{20000 + i}" for i in range(n_accounts)],
            "orders_last_90d": orders_90d.astype(int),
            "revenue_last_90d_mad": revenue_90d.astype(float),
            "days_since_last_order": days_since_last.astype(int),
            "support_tickets_90d": support_tickets.astype(int),
            "avg_payment_delay_days": payment_delay.astype(float),
            "account_tenure_months": tenure.astype(int),
            "churned_30d": churned,
        }
    )


def run_churn_pipeline(
    n_accounts: int = 1200,
    seed: int = 42,
    tracking_uri: str | None = None,
    experiment_name: str = CHURN_EXPERIMENT_NAME,
    model_name: str = CHURN_MODEL_NAME,
    report_path: Path | None = None,
) -> dict[str, Any]:
    """Train and compare churn classifiers on 60/20/20 stratified split, log to MLflow."""
    df = generate_synthetic_churn_dataset(n_accounts=n_accounts, seed=seed)
    train_df, temp_df = train_test_split(
        df, test_size=0.40, random_state=seed, stratify=df["churned_30d"]
    )
    val_df, test_df = train_test_split(
        temp_df, test_size=0.50, random_state=seed, stratify=temp_df["churned_30d"]
    )

    X_train, y_train = train_df[CHURN_FEATURES], train_df["churned_30d"]
    X_val, y_val = val_df[CHURN_FEATURES], val_df["churned_30d"]
    X_test, y_test = test_df[CHURN_FEATURES], test_df["churned_30d"]

    client = configure_mlflow(tracking_uri)
    if client.get_experiment_by_name(experiment_name) is None:
        uri_str = tracking_uri or ""
        if uri_str.startswith("http://") or uri_str.startswith("https://") or os.getenv("MLFLOW_TRACKING_URI", "").startswith("http"):
            mlflow.create_experiment(experiment_name)
        else:
            mlflow.create_experiment(experiment_name, artifact_location=MLFLOW_ARTIFACT_ROOT)
    mlflow.set_experiment(experiment_name)

    candidates = {
        "baseline_dummy": DummyClassifier(strategy="stratified", random_state=seed),
        "baseline_logreg": Pipeline(
            [("scaler", StandardScaler()), ("clf", LogisticRegression(max_iter=1000, random_state=seed))]
        ),
        "candidate_rf": RandomForestClassifier(
            n_estimators=120, max_depth=7, random_state=seed, n_jobs=-1
        ),
    }

    comparison: list[dict[str, Any]] = []
    fitted: dict[str, Any] = {}
    run_ids: dict[str, str] = {}

    for algo, est in candidates.items():
        with mlflow.start_run(run_name=algo) as run:
            est.fit(X_train, y_train)
            probs = est.predict_proba(X_val)[:, 1]
            preds = (probs >= 0.5).astype(int)
            metrics = {
                "val_roc_auc": round(float(roc_auc_score(y_val, probs)), 4),
                "val_f1": round(float(f1_score(y_val, preds, zero_division=0)), 4),
                "val_accuracy": round(float(accuracy_score(y_val, preds)), 4),
            }
            mlflow.log_params(
                {
                    "algorithm": algo,
                    "dataset_origin": "SYNTHETIC",
                    "observation_window_days": OBSERVATION_WINDOW_DAYS,
                    "label_maturity_days": LABEL_MATURITY_DAYS,
                }
            )
            mlflow.log_metrics(metrics)
            mlflow.sklearn.log_model(sk_model=est, artifact_path="model")
            fitted[algo] = est
            run_ids[algo] = run.info.run_id
            comparison.append({"algorithm": algo, "run_id": run.info.run_id, **metrics})

    comparison.sort(key=lambda r: r["val_roc_auc"], reverse=True)
    winner = comparison[0]
    winner_algo = winner["algorithm"]
    winner_est = fitted[winner_algo]

    test_probs = winner_est.predict_proba(X_test)[:, 1]
    test_preds = (test_probs >= 0.5).astype(int)
    test_metrics = {
        "test_roc_auc": round(float(roc_auc_score(y_test, test_probs)), 4),
        "test_f1": round(float(f1_score(y_test, test_preds, zero_division=0)), 4),
        "test_accuracy": round(float(accuracy_score(y_test, test_preds)), 4),
    }
    with mlflow.start_run(run_id=run_ids[winner_algo]):
        mlflow.log_metrics(test_metrics)

    mv = mlflow.register_model(model_uri=f"runs:/{run_ids[winner_algo]}/model", name=model_name)
    promo = promote_model_version(
        version=mv.version,
        model_name=model_name,
        reason=f"Churn champion ({winner_algo}): val_roc_auc={winner['val_roc_auc']}",
        tracking_uri=tracking_uri,
    )

    summary = {
        "use_case": "customer_churn",
        "dataset_origin": "SYNTHETIC",
        "observation_window_days": OBSERVATION_WINDOW_DAYS,
        "label_maturity_days": LABEL_MATURITY_DAYS,
        "winner_algorithm": winner_algo,
        "winner_version": str(mv.version),
        "promotion": promo,
        "winner_val_metrics": {k: v for k, v in winner.items() if k.startswith("val_")},
        "winner_test_metrics": test_metrics,
        "comparison": comparison,
    }
    out = report_path or (REPORTS_DIR / "churn_summary.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    print(json.dumps(run_churn_pipeline(), indent=2))
