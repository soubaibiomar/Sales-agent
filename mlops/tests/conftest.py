"""Shared pytest fixtures for Selia Academic MLOps test suite."""

from __future__ import annotations

from pathlib import Path

import pytest

from selia_mlops.data.generator import prepare_datasets
from selia_mlops.training.pipeline import run_training_and_selection


@pytest.fixture(scope="session")
def prepared_data(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    base = tmp_path_factory.mktemp("selia_mlops_data")
    return prepare_datasets(
        raw_path=base / "raw" / "selia_leads.csv",
        processed_dir=base / "processed",
        n_samples=600,
        drift_samples=200,
        seed=42,
    )


@pytest.fixture(scope="session")
def trained_registry(
    prepared_data: dict[str, Path],
    tmp_path_factory: pytest.TempPathFactory,
) -> dict:
    mlruns = tmp_path_factory.mktemp("selia_mlruns")
    tracking_uri = f"sqlite:///{(mlruns / 'mlflow.db').as_posix()}"
    report_path = mlruns / "training_summary.json"
    summary = run_training_and_selection(
        train_path=prepared_data["train"],
        val_path=prepared_data["val"],
        test_path=prepared_data["test"],
        tracking_uri=tracking_uri,
        experiment_name="selia-test-experiment",
        model_name="selia-test-model",
        seed=42,
        report_path=report_path,
    )
    summary["tracking_uri"] = tracking_uri
    return summary
