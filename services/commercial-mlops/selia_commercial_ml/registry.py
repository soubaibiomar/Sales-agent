"""Tenant-scoped MLflow registry operations on the commercial MLflow (:5055).

Model names are derived from the authenticated tenant only (`selia_tenant_<tenant>_<family>`), never taken from the
request, and every version carries a `selia_tenant_id` tag that is re-checked before promotion, rollback and
inference. Promotion refuses versions that did not pass the quality gate. Champion state lives in MLflow aliases,
so it survives an API container restart.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
from datetime import datetime, timezone
from typing import Any

import mlflow
import mlflow.sklearn
from mlflow.exceptions import MlflowException
from mlflow.tracking import MlflowClient

from selia_mlops.training.registry import load_champion_model, stamp_model_artifact_integrity

CHAMPION, PREVIOUS = "champion", "previous-champion"
FAMILIES = ("lead_scoring", "churn", "forecast_backtest")


class RegistryNotFound(LookupError):
    pass


class RegistryRefused(PermissionError):
    pass


def tracking_uri() -> str:
    return os.getenv("MLFLOW_TRACKING_URI", "http://commercial-mlflow:5055")


def client() -> MlflowClient:
    mlflow.set_tracking_uri(tracking_uri())
    return MlflowClient(tracking_uri=tracking_uri())


def model_name(tenant_id: str, family: str) -> str:
    if family not in FAMILIES:
        raise ValueError(f"unknown model family {family!r}")
    return f"selia_tenant_{tenant_id}_{family}"


def _exists(c: MlflowClient, name: str) -> bool:
    try:
        c.get_registered_model(name)
        return True
    except MlflowException:
        return False


def log_training_run(tenant_id: str, family: str, *, params: dict, metrics: dict, tags: dict,
                     pipeline: Any = None, extra_json: dict | None = None) -> dict[str, Any]:
    """Logs one run (always, also for a rejected gate) and registers a model version when a pipeline is given."""
    c = client()
    name = model_name(tenant_id, family)
    mlflow.set_experiment(name)
    numeric = {k: float(v) for k, v in metrics.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    with mlflow.start_run(run_name=f"{family}-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}") as run:
        mlflow.log_params({k: str(v)[:250] for k, v in params.items()})
        mlflow.log_metrics(numeric)
        mlflow.set_tags({**{k: str(v) for k, v in tags.items()}, "selia_tenant_id": tenant_id, "selia_model_family": family})
        if extra_json:
            with tempfile.TemporaryDirectory() as d:
                p = os.path.join(d, "training_report.json")
                with open(p, "w", encoding="utf-8") as fh:
                    json.dump(extra_json, fh, indent=2, default=str)
                mlflow.log_artifact(p)
        version = None
        if pipeline is not None:
            mlflow.sklearn.log_model(pipeline, artifact_path="model", registered_model_name=name)
    if pipeline is not None:
        mv = sorted(c.search_model_versions(f"run_id='{run.info.run_id}'"), key=lambda m: int(m.version))[-1]
        version = str(mv.version)
        for k, v in {**tags, "selia_tenant_id": tenant_id, "selia_model_family": family,
                     "trained_at": datetime.now(timezone.utc).isoformat()}.items():
            c.set_model_version_tag(name, version, k, str(v))
        stamp_model_artifact_integrity(model_name=name, version=version, tracking_uri=tracking_uri())
    return {"mlflow_run_id": run.info.run_id, "mlflow_model_name": name if pipeline is not None else None,
            "mlflow_model_version": version}


def _owned_version(c: MlflowClient, tenant_id: str, family: str, version: str):
    name = model_name(tenant_id, family)
    if not _exists(c, name):
        raise RegistryNotFound(f"no {family} model is registered for this tenant")
    try:
        mv = c.get_model_version(name, str(version))
    except MlflowException as exc:
        raise RegistryNotFound(f"{family} version {version} does not exist for this tenant") from exc
    if mv.tags.get("selia_tenant_id") != tenant_id:
        raise RegistryRefused("model version is not bound to the authenticated tenant")
    return name, mv


def promote(tenant_id: str, family: str, version: str, reason: str) -> dict[str, Any]:
    c = client()
    name, mv = _owned_version(c, tenant_id, family, version)
    if mv.tags.get("gate_passed") != "true":
        raise RegistryRefused(f"version {version} did not pass the quality gate and cannot become champion")
    previous = None
    try:
        cur = c.get_model_version_by_alias(name, CHAMPION)
        if str(cur.version) != str(version):
            previous = str(cur.version)
            c.set_registered_model_alias(name, PREVIOUS, previous)
    except MlflowException:
        previous = None
    c.set_registered_model_alias(name, CHAMPION, str(version))
    c.set_model_version_tag(name, str(version), "promotion_reason", reason)
    _MODEL_CACHE.pop((name, str(version)), None)
    return {"action": "PROMOTE", "model_name": name, "new_champion_version": str(version),
            "previous_champion_version": previous, "mlflow_run_id": mv.run_id}


def rollback(tenant_id: str, family: str, target_version: str | None, reason: str) -> dict[str, Any]:
    c = client()
    name = model_name(tenant_id, family)
    if not _exists(c, name):
        raise RegistryNotFound(f"no {family} model is registered for this tenant")
    try:
        current = str(c.get_model_version_by_alias(name, CHAMPION).version)
    except MlflowException:
        current = None
    if target_version is None:
        try:
            target_version = str(c.get_model_version_by_alias(name, PREVIOUS).version)
        except MlflowException as exc:
            raise RegistryNotFound("no previous champion to roll back to") from exc
    _, mv = _owned_version(c, tenant_id, family, target_version)
    if mv.tags.get("gate_passed") != "true":
        raise RegistryRefused(f"version {target_version} did not pass the quality gate")
    c.set_registered_model_alias(name, CHAMPION, str(target_version))
    if current and current != str(target_version):
        c.set_registered_model_alias(name, PREVIOUS, current)
    c.set_model_version_tag(name, str(target_version), "rollback_reason", reason)
    return {"action": "ROLLBACK", "model_name": name, "rolled_back_from": current,
            "active_champion_version": str(target_version), "mlflow_run_id": mv.run_id}


_MODEL_CACHE: dict[tuple[str, str], tuple[Any, dict[str, Any]]] = {}
_LOCK = threading.Lock()


def champion(tenant_id: str, family: str) -> tuple[Any, dict[str, Any]]:
    """Loads the tenant's champion (SHA-256 verified by the academic helper), cached per version."""
    c = client()
    name = model_name(tenant_id, family)
    if not _exists(c, name):
        raise RegistryNotFound("NO_TENANT_CHAMPION")
    try:
        mv = c.get_model_version_by_alias(name, CHAMPION)
    except MlflowException as exc:
        raise RegistryNotFound("NO_TENANT_CHAMPION") from exc
    if mv.tags.get("selia_tenant_id") != tenant_id:
        raise RegistryRefused("champion is not bound to the authenticated tenant")
    key = (name, str(mv.version))
    with _LOCK:
        if key not in _MODEL_CACHE:
            model, info = load_champion_model(model_name=name, tracking_uri=tracking_uri())
            info.update({k: mv.tags.get(k) for k in ("dataset_sha256", "trained_at", "data_source",
                                                      "feature_schema_sha256")})
            info["feature_names"] = json.loads(mv.tags.get("feature_names", "[]"))
            _MODEL_CACHE[key] = (model, info)
        return _MODEL_CACHE[key]


def describe(tenant_id: str, family: str) -> dict[str, Any]:
    """Champion + versions for one family of the authenticated tenant (no artifact download)."""
    c = client()
    name = model_name(tenant_id, family)
    out: dict[str, Any] = {"model_name": name, "champion": None, "previous_version": None, "versions": []}
    if not _exists(c, name):
        return out
    for mv in sorted(c.search_model_versions(f"name='{name}'"), key=lambda m: int(m.version)):
        if mv.tags.get("selia_tenant_id") != tenant_id:
            continue
        out["versions"].append({"version": str(mv.version), "gate_passed": mv.tags.get("gate_passed") == "true",
                                "dataset_sha256": mv.tags.get("dataset_sha256"), "trained_at": mv.tags.get("trained_at"),
                                "mlflow_run_id": mv.run_id})
    for alias, key in ((CHAMPION, "champion"), (PREVIOUS, "previous_version")):
        try:
            mv = c.get_model_version_by_alias(name, alias)
            if mv.tags.get("selia_tenant_id") != tenant_id:
                continue
            if key == "champion":
                run = c.get_run(mv.run_id)
                out[key] = {"version": str(mv.version), "mlflow_run_id": mv.run_id, "algorithm": "logistic_regression",
                            "test_roc_auc": run.data.metrics.get("test_roc_auc"),
                            "test_pr_auc": run.data.metrics.get("test_pr_auc"),
                            "test_brier": run.data.metrics.get("test_brier"),
                            "dataset_sha256": mv.tags.get("dataset_sha256"), "trained_at": mv.tags.get("trained_at")}
            else:
                out[key] = str(mv.version)
        except MlflowException:
            pass
    return out
