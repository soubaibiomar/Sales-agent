"""Feast FeatureView definition for Selia CRM lead commercial features."""

from datetime import timedelta
from pathlib import Path

from feast import Entity, FeatureView, Field, FileSource
from feast.types import Float64, Int64, String

_PARQUET_PATH = str(
    (Path(__file__).resolve().parents[1] / "data" / "processed" / "lead_features.parquet").resolve()
)

lead_entity = Entity(
    name="lead",
    join_keys=["lead_id"],
    description="Selia CRM lead identifier",
)

lead_features_source = FileSource(
    name="selia_lead_features_source",
    path=_PARQUET_PATH,
    timestamp_field="event_timestamp",
    created_timestamp_column="created_timestamp",
)

lead_commercial_features = FeatureView(
    name="lead_commercial_features",
    entities=[lead_entity],
    ttl=timedelta(days=365),
    schema=[
        Field(name="tenant_id", dtype=String),
        Field(name="estimated_amount_mad", dtype=Float64),
        Field(name="discount_pct", dtype=Float64),
        Field(name="interactions_count", dtype=Int64),
        Field(name="response_time_hours", dtype=Float64),
        Field(name="days_in_stage", dtype=Int64),
        Field(name="account_tenure_months", dtype=Int64),
        Field(name="has_voice_contact", dtype=Int64),
        Field(name="channel", dtype=String),
        Field(name="segment", dtype=String),
        Field(name="region", dtype=String),
    ],
    online=True,
    source=lead_features_source,
    tags={"domain": "selia-crm", "tier": "academic-mlops"},
)
