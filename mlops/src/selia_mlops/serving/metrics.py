"""Prometheus metrics for the Selia MLOps inference & monitoring service."""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

MLOPS_REGISTRY = CollectorRegistry(auto_describe=True)

PREDICTIONS_TOTAL = Counter(
    "selia_mlops_predictions_total",
    "Total number of lead-scoring predictions served",
    ["model_version", "predicted_label", "feature_source"],
    registry=MLOPS_REGISTRY,
)

PREDICTION_ERRORS_TOTAL = Counter(
    "selia_mlops_prediction_errors_total",
    "Total number of failed prediction requests",
    ["error_type"],
    registry=MLOPS_REGISTRY,
)

PREDICTION_LATENCY_SECONDS = Histogram(
    "selia_mlops_prediction_latency_seconds",
    "End-to-end prediction latency in seconds",
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
    registry=MLOPS_REGISTRY,
)

PREDICTION_PROBABILITY = Histogram(
    "selia_mlops_prediction_probability",
    "Distribution of predicted deal-win probabilities",
    buckets=(0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0),
    registry=MLOPS_REGISTRY,
)

ACTIVE_MODEL_VERSION = Gauge(
    "selia_mlops_active_model_version",
    "Numeric version of the active MLflow champion model",
    registry=MLOPS_REGISTRY,
)

DRIFT_MAX_PSI = Gauge(
    "selia_mlops_drift_max_psi",
    "Latest maximum Population Stability Index across monitored features",
    registry=MLOPS_REGISTRY,
)

DRIFT_ALERT_ACTIVE = Gauge(
    "selia_mlops_drift_alert_active",
    "1 if dataset drift alert is active, else 0",
    registry=MLOPS_REGISTRY,
)

DELAYED_GROUND_TRUTH_ACCURACY = Gauge(
    "selia_mlops_delayed_ground_truth_accuracy",
    "Realized accuracy computed from delayed ground-truth outcomes",
    registry=MLOPS_REGISTRY,
)
