"""Tests for Feast feature store apply, materialize, offline & online retrieval."""

from __future__ import annotations

import pandas as pd

from selia_mlops.config import ALL_FEATURES, FEAST_OFFLINE_PATH
from selia_mlops.data.generator import prepare_datasets
from selia_mlops.features.store import (
    apply_and_materialize,
    fetch_historical_features,
    fetch_online_features,
)


def test_feast_apply_materialize_and_online_offline_lookup() -> None:
    if not FEAST_OFFLINE_PATH.exists():
        prepare_datasets(n_samples=300, drift_samples=100, seed=42)

    status = apply_and_materialize()
    assert status["status"] == "MATERIALIZED"
    assert status["feature_count"] == len(ALL_FEATURES)

    online = fetch_online_features(["LEAD-10000", "LEAD-10001"])
    assert "LEAD-10000" in online
    assert "LEAD-10001" in online
    for col in ALL_FEATURES:
        assert col in online["LEAD-10000"]
        assert online["LEAD-10000"][col] is not None

    offline_src = pd.read_parquet(FEAST_OFFLINE_PATH).head(5)[["lead_id", "event_timestamp"]]
    historical_df = fetch_historical_features(offline_src)
    assert len(historical_df) == 5
    for col in ALL_FEATURES:
        assert col in historical_df.columns
