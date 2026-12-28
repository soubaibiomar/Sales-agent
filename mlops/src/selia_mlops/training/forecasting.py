"""Bounded academic Sales Forecasting pipeline (chronological split, MLflow tracked).

Dataset is clearly labeled SYNTHETIC: daily Moroccan commercial revenue series (MAD)
with trend, weekly seasonality, and month-end commercial push.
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
from sklearn.base import BaseEstimator, RegressorMixin
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_absolute_percentage_error, root_mean_squared_error

from selia_mlops.config import (
    FORECAST_EXPERIMENT_NAME,
    FORECAST_MODEL_NAME,
    MLFLOW_ARTIFACT_ROOT,
    REPORTS_DIR,
)
from selia_mlops.training.registry import configure_mlflow, promote_model_version

FORECAST_FEATURES = [
    "day_of_week",
    "day_of_month",
    "month",
    "lag_1",
    "lag_7",
    "rolling_mean_7",
    "active_quotes",
]


class NaiveLag7Baseline(BaseEstimator, RegressorMixin):
    """Simple seasonal-naive baseline predicting revenue = lag_7."""

    def fit(self, X: pd.DataFrame, y: pd.Series) -> "NaiveLag7Baseline":
        return self

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        return np.asarray(X["lag_7"], dtype=float)


def generate_synthetic_sales_series(n_days: int = 540, seed: int = 42) -> pd.DataFrame:
    """Generate a deterministic SYNTHETIC daily revenue series (MAD)."""
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2025-05-01", periods=n_days, freq="D", tz="UTC")
    t = np.arange(n_days, dtype=float)

    dow = dates.dayofweek.to_numpy()
    dom = dates.day.to_numpy()
    month = dates.month.to_numpy()

    trend = 45_000.0 + 48.0 * t
    weekly = np.where(dow >= 5, -14_000.0, 5_500.0)
    month_end = np.where(dom >= 25, 11_000.0, 0.0)
    active_quotes = np.clip(rng.poisson(lam=28, size=n_days) + (dom >= 25) * 6, 5, 90)
    revenue_mad = np.round(
        np.clip(
            trend + weekly + month_end + 420.0 * active_quotes + rng.normal(0.0, 4_200.0, size=n_days),
            5_000.0,
            250_000.0,
        ),
        2,
    )

    df = pd.DataFrame(
        {
            "date": dates,
            "day_of_week": dow.astype(int),
            "day_of_month": dom.astype(int),
            "month": month.astype(int),
            "active_quotes": active_quotes.astype(int),
            "revenue_mad": revenue_mad.astype(float),
        }
    )
    df["lag_1"] = df["revenue_mad"].shift(1)
    df["lag_7"] = df["revenue_mad"].shift(7)
    df["rolling_mean_7"] = df["revenue_mad"].shift(1).rolling(7).mean()
    return df.dropna().reset_index(drop=True)


def run_forecasting_pipeline(
    n_days: int = 540,
    seed: int = 42,
    tracking_uri: str | None = None,
    experiment_name: str = FORECAST_EXPERIMENT_NAME,
    model_name: str = FORECAST_MODEL_NAME,
    report_path: Path | None = None,
) -> dict[str, Any]:
    """Train and compare forecasting models using strict chronological 70/15/15 split."""
    df = generate_synthetic_sales_series(n_days=n_days, seed=seed)
    n = len(df)
    train_end = int(n * 0.70)
    val_end = int(n * 0.85)

    train_df = df.iloc[:train_end]
    val_df = df.iloc[train_end:val_end]
    test_df = df.iloc[val_end:]

    assert train_df["date"].max() < val_df["date"].min() < test_df["date"].min()

    X_train, y_train = train_df[FORECAST_FEATURES], train_df["revenue_mad"]
    X_val, y_val = val_df[FORECAST_FEATURES], val_df["revenue_mad"]
    X_test, y_test = test_df[FORECAST_FEATURES], test_df["revenue_mad"]

    client = configure_mlflow(tracking_uri)
    if client.get_experiment_by_name(experiment_name) is None:
        uri_str = tracking_uri or ""
        if uri_str.startswith("http://") or uri_str.startswith("https://") or os.getenv("MLFLOW_TRACKING_URI", "").startswith("http"):
            mlflow.create_experiment(experiment_name)
        else:
            mlflow.create_experiment(experiment_name, artifact_location=MLFLOW_ARTIFACT_ROOT)
    mlflow.set_experiment(experiment_name)

    candidates: dict[str, Any] = {
        "baseline_naive_lag7": NaiveLag7Baseline(),
        "candidate_ridge": Ridge(alpha=10.0),
        "candidate_gbr": GradientBoostingRegressor(
            n_estimators=120, max_depth=3, learning_rate=0.06, random_state=seed
        ),
    }

    comparison: list[dict[str, Any]] = []
    fitted: dict[str, Any] = {}
    run_ids: dict[str, str] = {}

    for algo, est in candidates.items():
        with mlflow.start_run(run_name=algo) as run:
            est.fit(X_train, y_train)
            val_pred = est.predict(X_val)
            metrics = {
                "val_mae": round(float(mean_absolute_error(y_val, val_pred)), 2),
                "val_rmse": round(float(root_mean_squared_error(y_val, val_pred)), 2),
                "val_mape": round(float(mean_absolute_percentage_error(y_val, val_pred)), 4),
            }
            mlflow.log_params(
                {
                    "algorithm": algo,
                    "split_strategy": "chronological_70_15_15",
                    "dataset_origin": "SYNTHETIC",
                    "train_rows": len(train_df),
                    "val_rows": len(val_df),
                    "test_rows": len(test_df),
                }
            )
            mlflow.log_metrics(metrics)
            mlflow.sklearn.log_model(sk_model=est, artifact_path="model")
            fitted[algo] = est
            run_ids[algo] = run.info.run_id
            comparison.append({"algorithm": algo, "run_id": run.info.run_id, **metrics})

    comparison.sort(key=lambda r: r["val_mae"])
    winner = comparison[0]
    winner_algo = winner["algorithm"]
    winner_est = fitted[winner_algo]

    test_pred = winner_est.predict(X_test)
    test_metrics = {
        "test_mae": round(float(mean_absolute_error(y_test, test_pred)), 2),
        "test_rmse": round(float(root_mean_squared_error(y_test, test_pred)), 2),
        "test_mape": round(float(mean_absolute_percentage_error(y_test, test_pred)), 4),
    }
    with mlflow.start_run(run_id=run_ids[winner_algo]):
        mlflow.log_metrics(test_metrics)

    mv = mlflow.register_model(model_uri=f"runs:/{run_ids[winner_algo]}/model", name=model_name)
    promo = promote_model_version(
        version=mv.version,
        model_name=model_name,
        reason=f"Chronological forecast champion ({winner_algo}): val_mae={winner['val_mae']} MAD",
        tracking_uri=tracking_uri,
    )

    summary = {
        "use_case": "sales_forecasting",
        "dataset_origin": "SYNTHETIC",
        "split_strategy": "chronological_70_15_15",
        "winner_algorithm": winner_algo,
        "winner_version": str(mv.version),
        "promotion": promo,
        "winner_val_metrics": {k: v for k, v in winner.items() if k.startswith("val_")},
        "winner_test_metrics": test_metrics,
        "comparison": comparison,
    }
    out = report_path or (REPORTS_DIR / "forecasting_summary.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    print(json.dumps(run_forecasting_pipeline(), indent=2))
