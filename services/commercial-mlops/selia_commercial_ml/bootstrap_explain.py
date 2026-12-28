"""Explanations for the legacy synthetic-bootstrap champions (selia-lead-scoring / -customer-churn / -sales-forecasting).

Linear final estimators get exact local contributions (coefficient x transformed value). Tree ensembles only expose
global feature importances, so their drivers are reported as such with direction "unspecified" - never invented.
"""
from __future__ import annotations

import threading
from typing import Any

import numpy as np
import pandas as pd

from selia_mlops.config import ALL_FEATURES, CHURN_MODEL_NAME, FORECAST_MODEL_NAME, REGISTERED_MODEL_NAME
from selia_mlops.training.churn import CHURN_FEATURES
from selia_mlops.training.forecasting import FORECAST_FEATURES
from selia_mlops.training.registry import get_champion_info, load_champion_model

BOOTSTRAP = {
    "lead_scoring": (REGISTERED_MODEL_NAME, ALL_FEATURES),
    "churn": (CHURN_MODEL_NAME, CHURN_FEATURES),
    "forecast": (FORECAST_MODEL_NAME, FORECAST_FEATURES),
}
_CACHE: dict[tuple[str, str], Any] = {}
_LOCK = threading.Lock()


def _model(name: str, uri: str):
    info = get_champion_info(model_name=name, tracking_uri=uri)
    key = (name, str(info["version"]))
    with _LOCK:
        if key not in _CACHE:
            _CACHE[key] = load_champion_model(model_name=name, tracking_uri=uri)
        return _CACHE[key]


def explain(family: str, features: dict[str, Any], uri: str, top: int = 5) -> dict[str, Any]:
    name, cols = BOOTSTRAP[family]
    missing = [c for c in cols if c not in features]
    if missing:
        raise ValueError(f"missing features: {missing}")
    model, info = _model(name, uri)
    df = pd.DataFrame([{c: features[c] for c in cols}])
    pre, est = (model[:-1], model[-1]) if hasattr(model, "steps") else (None, model)
    if pre is not None:
        xt = pre.transform(df)
        try:
            names = [str(n) for n in pre.get_feature_names_out()]
        except Exception:  # noqa: BLE001 - older transformers without names
            names = [f"x{i}" for i in range(np.asarray(xt).shape[1])]
    else:
        xt, names = df.to_numpy(dtype=float), list(cols)
    xt = np.asarray(xt, dtype=float)[0]
    base = {"model_name": name, "model_version": str(info["version"]), "mlflow_run_id": info.get("run_id")}
    if hasattr(est, "coef_"):
        coef = np.ravel(est.coef_) if np.ndim(est.coef_) == 1 else np.asarray(est.coef_)[0]
        contrib = coef * xt
        order = np.argsort(-np.abs(contrib), kind="stable")[:top]
        drivers = [{"feature": names[i], "direction": "positive" if contrib[i] > 0 else "negative" if contrib[i] < 0 else "neutral",
                    "contribution": round(float(contrib[i]), 4)} for i in order]
        return {**base, "method": "linear coefficient x transformed value (local)", "drivers": drivers}
    if hasattr(est, "feature_importances_"):
        imp = np.asarray(est.feature_importances_)
        order = np.argsort(-imp, kind="stable")[:top]
        drivers = [{"feature": names[i], "direction": "unspecified", "importance": round(float(imp[i]), 4)} for i in order]
        return {**base, "method": "global feature importance of a tree ensemble (not instance-specific)", "drivers": drivers}
    return {**base, "method": "unavailable for this estimator", "drivers": []}
