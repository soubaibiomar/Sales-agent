"""Tests for Selia dataset generation, Pandera contracts, and train/val/test separation."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pandera.errors
import pytest

from selia_mlops.data.validation import (
    validate_inference_dataframe,
    validate_splits,
    validate_training_dataframe,
)


def test_train_val_test_splits_are_disjoint_and_valid(prepared_data: dict[str, Path]) -> None:
    summary = validate_splits(
        train_path=prepared_data["train"],
        val_path=prepared_data["val"],
        test_path=prepared_data["test"],
    )
    assert summary["status"] == "PASS"
    assert summary["train_rows"] == 360
    assert summary["val_rows"] == 120
    assert summary["test_rows"] == 120
    assert 0.15 < summary["train_positive_rate"] < 0.85


def test_pandera_rejects_out_of_range_and_invalid_category(prepared_data: dict[str, Path]) -> None:
    df = pd.read_parquet(prepared_data["train"]).head(5).copy()
    df.loc[0, "discount_pct"] = 99.0  # > 60.0 ceiling
    df.loc[1, "channel"] = "telegram_invalid"

    with pytest.raises(pandera.errors.SchemaErrors):
        validate_training_dataframe(df)


def test_pandera_inference_schema_accepts_valid_payload() -> None:
    df = pd.DataFrame(
        [
            {
                "estimated_amount_mad": 75000.0,
                "discount_pct": 10.0,
                "interactions_count": 8,
                "response_time_hours": 1.5,
                "days_in_stage": 6,
                "account_tenure_months": 24,
                "has_voice_contact": 1,
                "channel": "voice",
                "segment": "enterprise",
                "region": "casablanca",
            }
        ]
    )
    validated = validate_inference_dataframe(df)
    assert len(validated) == 1
