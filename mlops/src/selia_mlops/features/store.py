"""Feast feature store helpers: apply, materialize, offline retrieval, and online lookup."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
from feast import FeatureStore

from selia_mlops.config import ALL_FEATURES, FEATURE_REPO_DIR

FEAST_FEATURE_REFS = ["lead_commercial_features:tenant_id"] + [
    f"lead_commercial_features:{col}" for col in ALL_FEATURES
]


def get_feature_store(repo_path: Path = FEATURE_REPO_DIR) -> FeatureStore:
    """Return a Feast FeatureStore rooted at ``repo_path``."""
    (repo_path / "data").mkdir(parents=True, exist_ok=True)
    return FeatureStore(repo_path=str(repo_path))


def apply_and_materialize(
    repo_path: Path = FEATURE_REPO_DIR,
    end_date: datetime | None = None,
) -> dict[str, Any]:
    """Register Feast entities/views and materialize features into the SQLite online store."""
    import sys

    repo_str = str(repo_path.resolve())
    if repo_str not in sys.path:
        sys.path.insert(0, repo_str)
    import features as feast_defs  # type: ignore

    store = get_feature_store(repo_path)
    store.apply([feast_defs.lead_entity, feast_defs.lead_commercial_features])

    ts = end_date or datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc)
    store.materialize(
        start_date=datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc),
        end_date=ts,
    )
    return {
        "status": "MATERIALIZED",
        "repo_path": repo_str,
        "feature_view": "lead_commercial_features",
        "feature_count": len(ALL_FEATURES),
        "materialized_until": ts.isoformat(),
    }


def fetch_online_features(
    lead_ids: list[str],
    repo_path: Path = FEATURE_REPO_DIR,
    tenant_id: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Retrieve online features from Feast SQLite store keyed by ``lead_id``.

    When ``tenant_id`` is provided, rows belonging to another tenant are excluded
    to enforce strict multi-tenant feature isolation.
    """
    store = get_feature_store(repo_path)
    entity_rows = [{"lead_id": lid} for lid in lead_ids]
    response = store.get_online_features(
        features=FEAST_FEATURE_REFS,
        entity_rows=entity_rows,
    ).to_dict()

    results: dict[str, dict[str, Any]] = {}
    returned_ids = response.get("lead_id", [])
    returned_tenants = response.get("tenant_id", [None] * len(returned_ids))
    for idx, lid in enumerate(returned_ids):
        row_tenant = returned_tenants[idx] if idx < len(returned_tenants) else None
        if tenant_id is not None and row_tenant != tenant_id:
            continue
        row = {col: response[col][idx] for col in ALL_FEATURES if col in response}
        if any(v is not None for v in row.values()):
            row["tenant_id"] = row_tenant
            results[str(lid)] = row
    return results


def fetch_historical_features(
    entity_df: pd.DataFrame,
    repo_path: Path = FEATURE_REPO_DIR,
) -> pd.DataFrame:
    """Point-in-time join historical features from Feast offline store."""
    store = get_feature_store(repo_path)
    job = store.get_historical_features(
        entity_df=entity_df[["lead_id", "event_timestamp"]],
        features=FEAST_FEATURE_REFS,
    )
    return job.to_df()


if __name__ == "__main__":
    print("[feast]", apply_and_materialize())
