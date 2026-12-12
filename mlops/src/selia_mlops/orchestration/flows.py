"""Prefect 3 workflows orchestrating training, promotion, drift monitoring, and delayed evaluation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
from prefect import flow, get_run_logger, task

from selia_mlops.config import (
    ALL_FEATURES,
    DRIFT_BATCH_PATH,
    PREDICTIONS_DB_PATH,
    TRAIN_PATH,
)
from selia_mlops.data.generator import prepare_datasets
from selia_mlops.data.validation import validate_splits
from selia_mlops.features.store import apply_and_materialize
from selia_mlops.monitoring.delayed_eval import evaluate_delayed_ground_truth
from selia_mlops.monitoring.drift import run_drift_analysis
from selia_mlops.training.pipeline import run_training_and_selection
from selia_mlops.training.registry import load_champion_model


@task(name="prepare-selia-datasets", retries=1, retry_delay_seconds=2)
def task_prepare_datasets(n_samples: int = 1800, seed: int = 42) -> dict[str, str]:
    outputs = prepare_datasets(n_samples=n_samples, seed=seed)
    return {k: str(v) for k, v in outputs.items()}


@task(name="validate-pandera-contracts")
def task_validate_splits() -> dict[str, Any]:
    return validate_splits()


@task(name="materialize-feast-online-store")
def task_materialize_feast() -> dict[str, Any]:
    return apply_and_materialize()


@task(name="train-compare-and-promote-mlflow")
def task_train_and_promote(seed: int = 42) -> dict[str, Any]:
    return run_training_and_selection(seed=seed)


@task(name="run-evidently-and-statistical-drift")
def task_detect_drift(
    reference_path: Path = TRAIN_PATH,
    current_path: Path = DRIFT_BATCH_PATH,
) -> dict[str, Any]:
    ref_df = pd.read_parquet(reference_path)
    cur_df = pd.read_parquet(current_path)
    model, _ = load_champion_model()
    ref_probs = model.predict_proba(ref_df[ALL_FEATURES])[:, 1]
    cur_probs = model.predict_proba(cur_df[ALL_FEATURES])[:, 1]
    return run_drift_analysis(
        ref_df,
        cur_df,
        reference_probs=ref_probs,
        current_probs=cur_probs,
    )


@task(name="evaluate-delayed-ground-truth")
def task_delayed_ground_truth(db_path: Path = PREDICTIONS_DB_PATH) -> dict[str, Any]:
    return evaluate_delayed_ground_truth(db_path=db_path)


@flow(name="selia-training-and-promotion-flow")
def training_and_promotion_flow(n_samples: int = 1800, seed: int = 42) -> dict[str, Any]:
    """End-to-end Prefect training flow: data prep -> Pandera -> Feast -> MLflow -> promotion."""
    logger = get_run_logger()
    datasets = task_prepare_datasets(n_samples=n_samples, seed=seed)
    validation = task_validate_splits()
    feast_status = task_materialize_feast()
    training = task_train_and_promote(seed=seed)
    logger.info(
        "Training flow finished: winner=%s version=%s gate_passed=%s",
        training["winner_algorithm"],
        training["winner_version"],
        training["gate_passed"],
    )
    return {
        "datasets": datasets,
        "validation": validation,
        "feast": feast_status,
        "training": training,
    }


@flow(name="selia-monitoring-and-retraining-flow")
def monitoring_and_retraining_flow(
    retrain_on_drift: bool = False,
    db_path: Path = PREDICTIONS_DB_PATH,
) -> dict[str, Any]:
    """Prefect monitoring flow: drift detection + delayed ground-truth eval + optional retrain."""
    logger = get_run_logger()
    drift = task_detect_drift()
    delayed = task_delayed_ground_truth(db_path=db_path)

    retraining: dict[str, Any] | None = None
    should_retrain = bool(drift["overall_drift_alert"] or delayed.get("degradation_alert"))
    if should_retrain and retrain_on_drift:
        logger.warning("Drift/degradation detected; triggering automated retraining.")
        retraining = task_train_and_promote(seed=108)

    return {
        "drift": drift,
        "delayed_evaluation": delayed,
        "retraining_triggered": bool(retraining is not None),
        "retraining": retraining,
    }


if __name__ == "__main__":
    summary = training_and_promotion_flow()
    print("[prefect] winner:", summary["training"]["winner_algorithm"])
