"""MLflow Model Registry lifecycle: promotion, champion resolution, and audited rollback."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import mlflow
from mlflow.artifacts import download_artifacts
from mlflow.tracking import MlflowClient

from selia_mlops.config import (
    MLFLOW_TRACKING_URI,
    MLRUNS_DIR,
    REGISTERED_MODEL_NAME,
    STATE_DIR,
)

CHAMPION_ALIAS = "champion"
PREVIOUS_ALIAS = "previous-champion"
AUDIT_LOG_PATH = STATE_DIR / "registry_audit.jsonl"


def configure_mlflow(tracking_uri: str | None = None) -> MlflowClient:
    """Configure MLflow tracking URI and return an MlflowClient."""
    MLRUNS_DIR.mkdir(parents=True, exist_ok=True)
    uri = tracking_uri or MLFLOW_TRACKING_URI
    mlflow.set_tracking_uri(uri)
    return MlflowClient(tracking_uri=uri)


def _append_audit(event: dict[str, Any], audit_path: Path = AUDIT_LOG_PATH) -> None:
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"timestamp": datetime.now(timezone.utc).isoformat(), **event}
    with audit_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def promote_model_version(
    version: int | str,
    model_name: str = REGISTERED_MODEL_NAME,
    reason: str = "Passed validation quality gate",
    tracking_uri: str | None = None,
    audit_path: Path = AUDIT_LOG_PATH,
) -> dict[str, Any]:
    """Promote a registered model version to ``@champion`` and preserve previous champion."""
    client = configure_mlflow(tracking_uri)
    target_version = str(version)

    previous_version: str | None = None
    try:
        current = client.get_model_version_by_alias(model_name, CHAMPION_ALIAS)
        if str(current.version) != target_version:
            previous_version = str(current.version)
            client.set_registered_model_alias(model_name, PREVIOUS_ALIAS, previous_version)
    except Exception:
        previous_version = None

    client.set_registered_model_alias(model_name, CHAMPION_ALIAS, target_version)
    client.set_model_version_tag(model_name, target_version, "promotion_reason", reason)
    artifact_sha256 = stamp_model_artifact_integrity(
        model_name=model_name,
        version=target_version,
        tracking_uri=tracking_uri,
    )

    result = {
        "action": "PROMOTE",
        "model_name": model_name,
        "new_champion_version": target_version,
        "previous_champion_version": previous_version,
        "artifact_sha256": artifact_sha256,
        "reason": reason,
    }
    _append_audit(result, audit_path=audit_path)
    return result


def rollback_to_previous_champion(
    model_name: str = REGISTERED_MODEL_NAME,
    target_version: int | str | None = None,
    reason: str = "Operator rollback after drift/degradation",
    tracking_uri: str | None = None,
    audit_path: Path = AUDIT_LOG_PATH,
) -> dict[str, Any]:
    """Roll back ``@champion`` to ``@previous-champion`` or an explicit ``target_version``."""
    client = configure_mlflow(tracking_uri)

    current_version: str | None = None
    try:
        current_version = str(client.get_model_version_by_alias(model_name, CHAMPION_ALIAS).version)
    except Exception:
        current_version = None

    if target_version is None:
        prev = client.get_model_version_by_alias(model_name, PREVIOUS_ALIAS)
        rollback_ver = str(prev.version)
    else:
        rollback_ver = str(target_version)

    client.set_registered_model_alias(model_name, CHAMPION_ALIAS, rollback_ver)
    if current_version and current_version != rollback_ver:
        client.set_registered_model_alias(model_name, PREVIOUS_ALIAS, current_version)
    client.set_model_version_tag(model_name, rollback_ver, "rollback_reason", reason)

    result = {
        "action": "ROLLBACK",
        "model_name": model_name,
        "rolled_back_from": current_version,
        "active_champion_version": rollback_ver,
        "reason": reason,
    }
    _append_audit(result, audit_path=audit_path)
    return result


def get_champion_info(
    model_name: str = REGISTERED_MODEL_NAME,
    tracking_uri: str | None = None,
) -> dict[str, Any]:
    """Return metadata for the currently active ``@champion`` model version."""
    client = configure_mlflow(tracking_uri)
    mv = client.get_model_version_by_alias(model_name, CHAMPION_ALIAS)
    prev_ver: str | None = None
    try:
        prev_ver = str(client.get_model_version_by_alias(model_name, PREVIOUS_ALIAS).version)
    except Exception:
        prev_ver = None

    run = client.get_run(mv.run_id)
    return {
        "model_name": model_name,
        "version": str(mv.version),
        "previous_version": prev_ver,
        "run_id": mv.run_id,
        "algorithm": run.data.params.get("algorithm", "unknown"),
        "val_roc_auc": run.data.metrics.get("val_roc_auc"),
        "test_roc_auc": run.data.metrics.get("test_roc_auc"),
    }


def _compute_artifact_sha256(local_dir: Path) -> str:
    """Compute a deterministic SHA-256 digest over model artifact files."""
    hasher = hashlib.sha256()
    if local_dir.is_file():
        hasher.update(local_dir.read_bytes())
        return hasher.hexdigest()
    for p in sorted(local_dir.rglob("*")):
        if p.is_file():
            rel = p.relative_to(local_dir).as_posix().encode("utf-8")
            hasher.update(rel)
            hasher.update(p.read_bytes())
    return hasher.hexdigest()


def stamp_model_artifact_integrity(
    model_name: str,
    version: int | str,
    tracking_uri: str | None = None,
) -> str:
    """Hash registered model artifact files and record ``artifact_sha256`` tag in MLflow."""
    client = configure_mlflow(tracking_uri)
    mv = client.get_model_version(model_name, str(version))
    local_path = Path(download_artifacts(artifact_uri=mv.source))
    digest = _compute_artifact_sha256(local_path)
    client.set_model_version_tag(model_name, str(version), "artifact_sha256", digest)
    return digest


def load_champion_model(
    model_name: str = REGISTERED_MODEL_NAME,
    tracking_uri: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Load the active ``@champion`` scikit-learn pipeline after verifying artifact integrity."""
    client = configure_mlflow(tracking_uri)
    info = get_champion_info(model_name=model_name, tracking_uri=tracking_uri)
    mv = client.get_model_version(model_name, str(info["version"]))
    expected_sha = mv.tags.get("artifact_sha256")
    local_path = Path(download_artifacts(artifact_uri=mv.source))
    actual_sha = _compute_artifact_sha256(local_path)
    if expected_sha and expected_sha != actual_sha:
        raise RuntimeError(
            f"Artifact integrity check failed for {model_name} v{info['version']}: "
            f"expected {expected_sha[:12]}, got {actual_sha[:12]}"
        )
    info["artifact_sha256"] = actual_sha
    model = mlflow.sklearn.load_model(str(local_path))
    return model, info
