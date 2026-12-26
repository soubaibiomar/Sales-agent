"""Training pipeline with baseline comparison, strict train/val/test separation, and MLflow registry."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import mlflow
import mlflow.sklearn
import numpy as np
import pandas as pd
from mlflow.models import infer_signature
from sklearn.compose import ColumnTransformer
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    brier_score_loss,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from selia_mlops.config import (
    ALL_FEATURES,
    CATEGORICAL_FEATURES,
    MIN_VAL_F1,
    MIN_VAL_ROC_AUC,
    MLFLOW_ARTIFACT_ROOT,
    MLFLOW_EXPERIMENT_NAME,
    MLFLOW_TRACKING_URI,
    NUMERIC_FEATURES,
    REGISTERED_MODEL_NAME,
    REPORTS_DIR,
    TARGET_COLUMN,
    TEST_PATH,
    TRAIN_PATH,
    VAL_PATH,
)
from selia_mlops.data.validation import validate_training_dataframe
from selia_mlops.training.registry import configure_mlflow, promote_model_version


def build_preprocessor() -> ColumnTransformer:
    """Build a leakage-free scikit-learn ColumnTransformer (fit strictly on train split)."""
    numeric_pipe = Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
        ]
    )
    categorical_pipe = Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="most_frequent")),
            ("onehot", OneHotEncoder(handle_unknown="ignore", sparse_output=False)),
        ]
    )
    return ColumnTransformer(
        transformers=[
            ("num", numeric_pipe, NUMERIC_FEATURES),
            ("cat", categorical_pipe, CATEGORICAL_FEATURES),
        ]
    )


def build_candidate_models(seed: int = 42) -> dict[str, Any]:
    """Return baseline + candidate classifiers for structured comparison."""
    return {
        "baseline_dummy_stratified": DummyClassifier(strategy="stratified", random_state=seed),
        "baseline_logistic_regression": LogisticRegression(
            max_iter=1000, random_state=seed
        ),
        "candidate_random_forest": RandomForestClassifier(
            n_estimators=160,
            max_depth=8,
            min_samples_leaf=4,
            random_state=seed,
            n_jobs=-1,
        ),
        "candidate_gradient_boosting": GradientBoostingClassifier(
            n_estimators=140,
            learning_rate=0.06,
            max_depth=3,
            random_state=seed,
        ),
    }


def evaluate_classifier(
    pipeline: Pipeline,
    X: pd.DataFrame,
    y: pd.Series,
    prefix: str,
) -> dict[str, float]:
    """Compute classification metrics on a split without mutating the model."""
    probs = pipeline.predict_proba(X)[:, 1]
    preds = (probs >= 0.5).astype(int)
    return {
        f"{prefix}_accuracy": round(float(accuracy_score(y, preds)), 4),
        f"{prefix}_precision": round(float(precision_score(y, preds, zero_division=0)), 4),
        f"{prefix}_recall": round(float(recall_score(y, preds, zero_division=0)), 4),
        f"{prefix}_f1": round(float(f1_score(y, preds, zero_division=0)), 4),
        f"{prefix}_roc_auc": round(float(roc_auc_score(y, probs)), 4),
        f"{prefix}_brier": round(float(brier_score_loss(y, probs)), 4),
    }


def run_training_and_selection(
    train_path: Path = TRAIN_PATH,
    val_path: Path = VAL_PATH,
    test_path: Path = TEST_PATH,
    tracking_uri: str | None = None,
    experiment_name: str = MLFLOW_EXPERIMENT_NAME,
    model_name: str = REGISTERED_MODEL_NAME,
    seed: int = 42,
    report_path: Path | None = None,
) -> dict[str, Any]:
    """Train baseline + candidate models, compare on validation, evaluate winner on held-out test,
    register in MLflow Model Registry, and promote if quality gates pass.
    """
    train_df = validate_training_dataframe(pd.read_parquet(train_path))
    val_df = validate_training_dataframe(pd.read_parquet(val_path))
    test_df = validate_training_dataframe(pd.read_parquet(test_path))

    X_train, y_train = train_df[ALL_FEATURES], train_df[TARGET_COLUMN]
    X_val, y_val = val_df[ALL_FEATURES], val_df[TARGET_COLUMN]
    X_test, y_test = test_df[ALL_FEATURES], test_df[TARGET_COLUMN]

    client = configure_mlflow(tracking_uri)
    existing_exp = client.get_experiment_by_name(experiment_name)
    if existing_exp is None:
        uri_str = tracking_uri or MLFLOW_TRACKING_URI
        if uri_str.startswith("http://") or uri_str.startswith("https://"):
            mlflow.create_experiment(experiment_name)
        else:
            mlflow.create_experiment(experiment_name, artifact_location=MLFLOW_ARTIFACT_ROOT)
    mlflow.set_experiment(experiment_name)

    candidates = build_candidate_models(seed=seed)
    comparison: list[dict[str, Any]] = []
    fitted_pipelines: dict[str, Pipeline] = {}
    run_ids: dict[str, str] = {}

    for algo_name, estimator in candidates.items():
        pipe = Pipeline(
            steps=[
                ("preprocessor", build_preprocessor()),
                ("classifier", estimator),
            ]
        )
        with mlflow.start_run(run_name=algo_name) as run:
            pipe.fit(X_train, y_train)
            train_metrics = evaluate_classifier(pipe, X_train, y_train, prefix="train")
            val_metrics = evaluate_classifier(pipe, X_val, y_val, prefix="val")

            mlflow.log_params(
                {
                    "algorithm": algo_name,
                    "seed": seed,
                    "train_rows": len(X_train),
                    "val_rows": len(X_val),
                    "test_rows": len(X_test),
                    "feature_count": len(ALL_FEATURES),
                }
            )
            mlflow.log_metrics({**train_metrics, **val_metrics})

            signature = infer_signature(X_train.head(5), pipe.predict_proba(X_train.head(5)))
            mlflow.sklearn.log_model(
                sk_model=pipe,
                artifact_path="model",
                signature=signature,
                input_example=X_train.head(3),
            )

            fitted_pipelines[algo_name] = pipe
            run_ids[algo_name] = run.info.run_id
            comparison.append(
                {
                    "algorithm": algo_name,
                    "run_id": run.info.run_id,
                    **train_metrics,
                    **val_metrics,
                }
            )

    # Select winner strictly on validation ROC-AUC (never peek at test during model selection)
    comparison.sort(key=lambda r: (r["val_roc_auc"], r["val_f1"]), reverse=True)
    winner = comparison[0]
    winner_name = winner["algorithm"]
    winner_pipe = fitted_pipelines[winner_name]
    winner_run_id = run_ids[winner_name]

    # Held-out test evaluation ONLY for the selected winner + baseline reference
    test_metrics = evaluate_classifier(winner_pipe, X_test, y_test, prefix="test")
    dummy_row = next(r for r in comparison if r["algorithm"] == "baseline_dummy_stratified")
    logreg_row = next(r for r in comparison if r["algorithm"] == "baseline_logistic_regression")

    with mlflow.start_run(run_id=winner_run_id):
        mlflow.log_metrics(test_metrics)
        mlflow.log_metric(
            "val_roc_auc_lift_vs_dummy",
            round(winner["val_roc_auc"] - dummy_row["val_roc_auc"], 4),
        )
        mlflow.log_metric(
            "val_roc_auc_lift_vs_logreg",
            round(winner["val_roc_auc"] - logreg_row["val_roc_auc"], 4),
        )

    # Register logistic regression baseline first (so registry has a valid rollback target),
    # then register winner and promote if quality gates pass.
    baseline_mv = mlflow.register_model(
        model_uri=f"runs:/{run_ids['baseline_logistic_regression']}/model",
        name=model_name,
    )
    winner_mv = mlflow.register_model(
        model_uri=f"runs:/{winner_run_id}/model",
        name=model_name,
    )

    gate_passed = (
        winner["val_roc_auc"] >= MIN_VAL_ROC_AUC
        and winner["val_f1"] >= MIN_VAL_F1
        and winner["val_roc_auc"] > dummy_row["val_roc_auc"]
    )

    promotion_result: dict[str, Any]
    if gate_passed:
        # First promote baseline briefly so previous-champion alias is always populated for rollback
        promote_model_version(
            version=baseline_mv.version,
            model_name=model_name,
            reason="Initial baseline registration prior to champion promotion",
            tracking_uri=tracking_uri,
        )
        promotion_result = promote_model_version(
            version=winner_mv.version,
            model_name=model_name,
            reason=(
                f"Selected {winner_name}: val_roc_auc={winner['val_roc_auc']} "
                f"(>= {MIN_VAL_ROC_AUC}), test_roc_auc={test_metrics['test_roc_auc']}"
            ),
            tracking_uri=tracking_uri,
        )
    else:
        promotion_result = {
            "action": "GATE_REJECTED",
            "model_name": model_name,
            "candidate_version": winner_mv.version,
            "val_roc_auc": winner["val_roc_auc"],
            "val_f1": winner["val_f1"],
        }

    summary = {
        "winner_algorithm": winner_name,
        "winner_run_id": winner_run_id,
        "registered_model_name": model_name,
        "baseline_version": baseline_mv.version,
        "winner_version": winner_mv.version,
        "gate_passed": gate_passed,
        "promotion": promotion_result,
        "winner_val_metrics": {k: v for k, v in winner.items() if k.startswith("val_")},
        "winner_test_metrics": test_metrics,
        "comparison": comparison,
    }

    out_path = report_path or (REPORTS_DIR / "training_summary.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    result = run_training_and_selection()
    print(json.dumps(result, indent=2))
