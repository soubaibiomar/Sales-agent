"""Centralized configuration for Selia Academic MLOps."""

from __future__ import annotations

import os
from pathlib import Path

MLOPS_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = MLOPS_ROOT / "data"
RAW_DATA_PATH = DATA_DIR / "raw" / "selia_leads.csv"
PROCESSED_DIR = DATA_DIR / "processed"
FEAST_OFFLINE_PATH = PROCESSED_DIR / "lead_features.parquet"
TRAIN_PATH = PROCESSED_DIR / "train.parquet"
VAL_PATH = PROCESSED_DIR / "val.parquet"
TEST_PATH = PROCESSED_DIR / "test.parquet"
DRIFT_BATCH_PATH = PROCESSED_DIR / "drift_batch.parquet"

STATE_DIR = MLOPS_ROOT / "state"
PREDICTIONS_DB_PATH = Path(
    os.getenv("MLOPS_PREDICTIONS_DB", str(STATE_DIR / "predictions.db"))
)
MLRUNS_DIR = MLOPS_ROOT / "mlruns"
MLFLOW_TRACKING_URI = os.getenv(
    "MLFLOW_TRACKING_URI",
    f"sqlite:///{(MLRUNS_DIR / 'mlflow.db').as_posix()}",
)
MLFLOW_ARTIFACT_ROOT = (MLRUNS_DIR / "artifacts").resolve().as_uri()
MLFLOW_EXPERIMENT_NAME = os.getenv("MLFLOW_EXPERIMENT_NAME", "selia-lead-scoring")
REGISTERED_MODEL_NAME = os.getenv("MLFLOW_REGISTERED_MODEL", "selia-lead-scoring")

REPORTS_DIR = MLOPS_ROOT / "reports"
FEATURE_REPO_DIR = MLOPS_ROOT / "feature_repo"

# Deterministic ML feature contract (aligned with Selia CRM / Sales domain)
NUMERIC_FEATURES = [
    "estimated_amount_mad",
    "discount_pct",
    "interactions_count",
    "response_time_hours",
    "days_in_stage",
    "account_tenure_months",
    "has_voice_contact",
]
CATEGORICAL_FEATURES = [
    "channel",
    "segment",
    "region",
]
ALL_FEATURES = NUMERIC_FEATURES + CATEGORICAL_FEATURES
TARGET_COLUMN = "deal_won"

ALLOWED_CHANNELS = ("whatsapp", "voice", "web", "email")
ALLOWED_SEGMENTS = ("enterprise", "mid_market", "smb")
ALLOWED_REGIONS = ("casablanca", "rabat", "tangier", "marrakech", "agadir")
ALLOWED_TENANTS = ("tenant-atlas", "tenant-acme")

FORECAST_EXPERIMENT_NAME = os.getenv("MLFLOW_FORECAST_EXPERIMENT", "selia-sales-forecasting")
FORECAST_MODEL_NAME = os.getenv("MLFLOW_FORECAST_MODEL", "selia-sales-forecasting")
CHURN_EXPERIMENT_NAME = os.getenv("MLFLOW_CHURN_EXPERIMENT", "selia-customer-churn")
CHURN_MODEL_NAME = os.getenv("MLFLOW_CHURN_MODEL", "selia-customer-churn")

# Statistical drift control thresholds
PSI_WARNING_THRESHOLD = 0.10
PSI_CRITICAL_THRESHOLD = 0.20
KS_PVALUE_THRESHOLD = 0.05
CHI2_PVALUE_THRESHOLD = 0.05

# Model promotion quality gate
MIN_VAL_ROC_AUC = 0.72
MIN_VAL_F1 = 0.65
