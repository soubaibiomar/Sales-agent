"""Pandera data quality contracts for Selia MLOps datasets and inference payloads."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
import pandera as pa
from pandera import Check, Column, DataFrameSchema

from selia_mlops.config import (
    ALLOWED_CHANNELS,
    ALLOWED_REGIONS,
    ALLOWED_SEGMENTS,
    TARGET_COLUMN,
    TEST_PATH,
    TRAIN_PATH,
    VAL_PATH,
)

FEATURE_COLUMNS: dict[str, Column] = {
    "estimated_amount_mad": Column(
        float,
        checks=[Check.ge(100.0), Check.le(5_000_000.0)],
        nullable=False,
        coerce=True,
    ),
    "discount_pct": Column(
        float,
        checks=[Check.ge(0.0), Check.le(60.0)],
        nullable=False,
        coerce=True,
    ),
    "interactions_count": Column(
        int,
        checks=[Check.ge(0), Check.le(500)],
        nullable=False,
        coerce=True,
    ),
    "response_time_hours": Column(
        float,
        checks=[Check.ge(0.0), Check.le(240.0)],
        nullable=False,
        coerce=True,
    ),
    "days_in_stage": Column(
        int,
        checks=[Check.ge(0), Check.le(365)],
        nullable=False,
        coerce=True,
    ),
    "account_tenure_months": Column(
        int,
        checks=[Check.ge(0), Check.le(360)],
        nullable=False,
        coerce=True,
    ),
    "has_voice_contact": Column(
        int,
        checks=[Check.isin([0, 1])],
        nullable=False,
        coerce=True,
    ),
    "channel": Column(
        str,
        checks=[Check.isin(list(ALLOWED_CHANNELS))],
        nullable=False,
    ),
    "segment": Column(
        str,
        checks=[Check.isin(list(ALLOWED_SEGMENTS))],
        nullable=False,
    ),
    "region": Column(
        str,
        checks=[Check.isin(list(ALLOWED_REGIONS))],
        nullable=False,
    ),
}

INFERENCE_SCHEMA = DataFrameSchema(
    columns=FEATURE_COLUMNS,
    strict=False,
    name="SeliaInferencePayloadSchema",
)

TRAINING_DATASET_SCHEMA = DataFrameSchema(
    columns={
        "lead_id": Column(str, checks=[Check.str_length(min_value=3)], unique=True, nullable=False),
        **FEATURE_COLUMNS,
        TARGET_COLUMN: Column(int, checks=[Check.isin([0, 1])], nullable=False, coerce=True),
    },
    strict=False,
    name="SeliaTrainingDatasetSchema",
)


def validate_training_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Validate a labeled training/validation/test DataFrame against Pandera contract."""
    return TRAINING_DATASET_SCHEMA.validate(df, lazy=True)


def validate_inference_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Validate an unlabeled inference batch against Pandera contract."""
    return INFERENCE_SCHEMA.validate(df, lazy=True)


def validate_splits(
    train_path: Path = TRAIN_PATH,
    val_path: Path = VAL_PATH,
    test_path: Path = TEST_PATH,
) -> dict[str, Any]:
    """Validate train, val, and test splits and guarantee zero lead_id leakage."""
    train_df = validate_training_dataframe(pd.read_parquet(train_path))
    val_df = validate_training_dataframe(pd.read_parquet(val_path))
    test_df = validate_training_dataframe(pd.read_parquet(test_path))

    train_ids = set(train_df["lead_id"])
    val_ids = set(val_df["lead_id"])
    test_ids = set(test_df["lead_id"])

    if train_ids & val_ids or train_ids & test_ids or val_ids & test_ids:
        raise ValueError("Data leakage detected: overlapping lead_id across train/val/test splits.")

    return {
        "status": "PASS",
        "train_rows": len(train_df),
        "val_rows": len(val_df),
        "test_rows": len(test_df),
        "train_positive_rate": round(float(train_df[TARGET_COLUMN].mean()), 4),
        "val_positive_rate": round(float(val_df[TARGET_COLUMN].mean()), 4),
        "test_positive_rate": round(float(test_df[TARGET_COLUMN].mean()), 4),
    }


if __name__ == "__main__":
    summary = validate_splits()
    print(f"[validate] {summary}")
