"""
C12 commercial predictive intelligence - orchestration (tenant from the verified SecurityContext only).

train      : governance gate (403 TRAINING_NOT_AUTHORIZED) -> RLS-verified extraction -> eligibility gate
             (422 INSUFFICIENT_HISTORY with observed vs required) -> commercial API trains + quality gate +
             MLflow :5055 -> append-only commercial_ml_runs row + audit event.
promote /  : only versions this tenant trained and that passed the gate (looked up under RLS, so another tenant's
rollback     run is invisible -> 404); recorded as new run-log rows + audit events.
predict    : tenant champion (provenance tenant_historical, exact coefficient explanations). When the tenant has no
             promoted champion -> transparent heuristic, labelled `heuristic` (never `tenant_historical`). When the
             commercial service is down -> 502/503/504, never a guessed value.
Predictions are advisory: nothing here mutates CRM status, pricing, quotes, orders or ledgers.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.core.config import settings
from src.backend.domains.analytics.forecasting import ForecastingEngine
from src.backend.ml import client, extraction, features as F, governance
from src.backend.models.entities import AuditEvent, CommercialMlRun

BINARY = ("lead_scoring", "churn")
FAMILIES = BINARY + ("forecast_backtest",)
ALLOWED_C = (0.01, 0.1, 1.0, 10.0)
NOT_VALIDATED_NOTE = ("Advisory only. Trained and evaluated on this tenant's historical records with a temporal hold-out; "
                      "impact on real conversion after deployment has not been measured.")


def _err(code: int, error: str, **extra) -> HTTPException:
    return HTTPException(status_code=code, detail={"error": error, **extra})


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _run_dict(r: CommercialMlRun) -> Dict[str, Any]:
    return {"run_id": r.id, "tenant_id": r.tenant_id, "model_family": r.model_family, "data_source": r.data_source,
            "parent_run_id": r.parent_run_id, "dataset_sha256": r.dataset_sha256,
            "feature_schema_sha256": r.feature_schema_sha256, "row_count": r.row_count,
            "window_start": r.window_start.isoformat() if r.window_start else None,
            "window_end": r.window_end.isoformat() if r.window_end else None, "split_strategy": r.split_strategy,
            "metrics": r.metrics_json, "baseline_metrics": r.baseline_metrics_json, "gate_passed": r.gate_passed,
            "gate_reasons": r.gate_reasons, "mlflow_run_id": r.mlflow_run_id, "mlflow_model_name": r.mlflow_model_name,
            "mlflow_model_version": r.mlflow_model_version, "status": r.status, "reason": r.reason,
            "triggered_by": r.triggered_by, "created_at": r.created_at.isoformat() if r.created_at else None}


def _audit(db: AsyncSession, tenant_id: str, actor: str, event: str, action: str, run_id: str, payload: Dict[str, Any]):
    db.add(AuditEvent(id=str(uuid.uuid4()), tenant_id=tenant_id, actor_id=actor, event_type=event, action=action,
                      resource_type="COMMERCIAL_ML_RUN", resource_id=run_id, payload=payload))


def _parse_ts(s: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(s) if s else None


# ------------------------------------------------------------------------------------------------ training
async def train(db: AsyncSession, tenant_id: str, actor_id: str, family: str, regularization_c: float = 1.0) -> Dict[str, Any]:
    if family not in FAMILIES:
        raise _err(422, "UNKNOWN_MODEL_FAMILY", allowed=list(FAMILIES))
    if regularization_c not in ALLOWED_C:
        raise _err(422, "INVALID_REGULARIZATION", allowed=list(ALLOWED_C))
    rls_verified = await extraction.verify_rls_context(db, tenant_id)
    policy = await governance.get_policy(db, tenant_id)
    if not policy["ml_training_authorized"]:
        raise _err(status.HTTP_403_FORBIDDEN, "TRAINING_NOT_AUTHORIZED",
                   message="This tenant has not opted in to commercial model training (tenant_ml_governance).")
    if family == "forecast_backtest":
        return await _train_forecast_backtest(db, tenant_id, actor_id, policy, rls_verified)

    if family == "lead_scoring":
        hist = await extraction.lead_history(db, tenant_id)
        ds = F.build_lead_dataset(hist["leads"], hist["activities_by_lead"], hist["converted_at"])
        bal = F.class_balance(ds["rows"])
        observed = {"closed_leads_usable": len(ds["rows"]), **bal, "excluded": ds["excluded"]}
        required = {"closed_leads_usable": policy["min_lead_closed"], "per_class": policy["min_lead_class_count"]}
        eligible = len(ds["rows"]) >= required["closed_leads_usable"] and min(bal.values()) >= required["per_class"]
    else:
        hist = await extraction.account_history(db, tenant_id)
        ds = F.build_churn_dataset(hist["accounts"], hist["orders"], hist["tickets"], hist["activities"], _now(),
                                   policy["min_churn_observed_days"])
        bal = F.class_balance(ds["rows"])
        observed = {"eligible_accounts_at_test_snapshot": ds["eligible_accounts_at_test_snapshot"], "rows": len(ds["rows"]), **bal,
                    "min_observed_days": policy["min_churn_observed_days"]}
        required = {"eligible_accounts_at_test_snapshot": policy["min_churn_accounts"], "per_class": policy["min_churn_class_count"]}
        eligible = (ds["eligible_accounts_at_test_snapshot"] >= required["eligible_accounts_at_test_snapshot"]
                    and min(bal.values()) >= required["per_class"])
    if not eligible:
        raise _err(422, "INSUFFICIENT_HISTORY", model_family=family, observed=observed, required=required,
                   message="Not enough of this tenant's own history; no synthetic rows are substituted.")

    rows = [{k: r[k] for k in ("event_ts", "split", "label", "features")} for r in ds["rows"]]  # no subject ids leave
    sha = F.canonical_dataset_sha256(ds["feature_names"], rows)
    run_id = str(uuid.uuid4())
    res = await client.call("POST", "/commercial/train", tenant_id, admin=True,
                            timeout=settings.commercial_ml_train_timeout_seconds,
                            payload={"model_family": family, "feature_names": ds["feature_names"], "rows": rows,
                                     "dataset_sha256": sha, "regularization_c": regularization_c,
                                     "min_roc_auc": policy["min_roc_auc"], "window_start": rows[0]["event_ts"],
                                     "window_end": rows[-1]["event_ts"], "selia_run_id": run_id})
    run = CommercialMlRun(
        id=run_id, tenant_id=tenant_id, model_family=family, data_source="tenant_historical", dataset_sha256=sha,
        feature_schema_sha256=res.get("feature_schema_sha256"), row_count=len(rows),
        window_start=_parse_ts(rows[0]["event_ts"]), window_end=_parse_ts(rows[-1]["event_ts"]), split_strategy="temporal",
        metrics_json={**res["metrics"], "counts": res["counts"], "observed": observed,
                      "rls_context_verified": rls_verified, "regularization_c": regularization_c},
        baseline_metrics_json=res["baseline_metrics"], gate_passed=bool(res["gate_passed"]),
        gate_reasons=res.get("gate_reasons") or [], mlflow_run_id=res.get("mlflow_run_id"),
        mlflow_model_name=res.get("mlflow_model_name"), mlflow_model_version=res.get("mlflow_model_version"),
        status="trained" if res["gate_passed"] else "rejected_gate", triggered_by=actor_id, created_at=_now())
    db.add(run)
    _audit(db, tenant_id, actor_id, "ML_MODEL_TRAINED" if run.gate_passed else "ML_MODEL_REJECTED_BY_GATE", "TRAIN", run_id,
           {"model_family": family, "dataset_sha256": sha, "mlflow_model_version": run.mlflow_model_version,
            "gate_passed": run.gate_passed, "gate_reasons": run.gate_reasons})
    await db.flush()
    return {**_run_dict(run), "excluded_leaky_columns": ds.get("excluded_leaky_columns"),
            "is_production_conversion_validated": False}


def _zero_filled(daily: List[Dict[str, Any]], end: date) -> List[Dict[str, Any]]:
    if not daily:
        return []
    by = {d["date"]: d["cents"] for d in daily}
    start = date.fromisoformat(daily[0]["date"])
    out, d = [], start
    while d <= end:
        out.append({"date": str(d), "cents": int(by.get(str(d), 0))})
        d += timedelta(days=1)
    return out


async def _train_forecast_backtest(db, tenant_id, actor_id, policy, rls_verified) -> Dict[str, Any]:
    yesterday = _now().date() - timedelta(days=1)
    series = _zero_filled([d for d in await extraction.daily_revenue(db, tenant_id) if date.fromisoformat(d["date"]) <= yesterday],
                          yesterday)
    sales_days = sum(1 for d in series if d["cents"] > 0)
    if sales_days < policy["min_forecast_sales_days"]:
        raise _err(422, "INSUFFICIENT_HISTORY", model_family="forecast_backtest",
                   observed={"days_with_sales": sales_days}, required={"days_with_sales": policy["min_forecast_sales_days"]},
                   message="Not enough of this tenant's own sales days; no synthetic history is substituted.")
    values = [float(d["cents"]) for d in series]
    bt = ForecastingEngine.walk_forward_backtest(values)
    if bt["status"] != "OK":
        raise _err(422, "INSUFFICIENT_HISTORY", model_family="forecast_backtest",
                   observed={"series_days": len(values)}, required={"series_days": bt.get("required_days")})
    canon_rows = [{"event_ts": f"{d['date']}T00:00:00.000000+00:00", "split": "train", "label": 0,
                   "features": {"revenue_cents": float(d["cents"])}} for d in series]
    sha = F.canonical_dataset_sha256(["revenue_cents"], canon_rows)
    reasons = [] if bt["beats_best_baseline_wape"] else ["walk-forward WAPE not better than the best naive baseline"]
    run_id = str(uuid.uuid4())
    metrics = {f"model_{k}": v for k, v in bt["model_metrics"].items() if v is not None}
    baseline = {"naive_persistence": bt["naive_persistence_metrics"], "seasonal_naive_7": bt["seasonal_naive_7_metrics"]}
    flat_base = {f"naive_{k}": v for k, v in bt["naive_persistence_metrics"].items() if v is not None}
    flat_base.update({f"seasonal_{k}": v for k, v in bt["seasonal_naive_7_metrics"].items() if v is not None})
    res = await client.call("POST", "/commercial/backtest/record", tenant_id, admin=True,
                            payload={"dataset_sha256": sha, "row_count": len(values), "metrics": metrics,
                                     "baseline_metrics": flat_base, "gate_passed": not reasons, "gate_reasons": reasons,
                                     "params": {"method": bt["method"], "folds": len(bt["folds"])}, "selia_run_id": run_id})
    run = CommercialMlRun(
        id=run_id, tenant_id=tenant_id, model_family="forecast_backtest", data_source="tenant_historical",
        dataset_sha256=sha, row_count=len(values), window_start=_parse_ts(canon_rows[0]["event_ts"]),
        window_end=_parse_ts(canon_rows[-1]["event_ts"]), split_strategy="temporal",
        metrics_json={**bt["model_metrics"], "method": bt["method"], "folds": bt["folds"], "days_with_sales": sales_days,
                      "rls_context_verified": rls_verified},
        baseline_metrics_json=baseline, gate_passed=not reasons, gate_reasons=reasons,
        mlflow_run_id=res.get("mlflow_run_id"), status="trained" if not reasons else "rejected_gate",
        triggered_by=actor_id, created_at=_now())
    db.add(run)
    _audit(db, tenant_id, actor_id, "ML_FORECAST_BACKTESTED", "TRAIN", run_id,
           {"dataset_sha256": sha, "gate_passed": run.gate_passed, "model_wape_pct": bt["model_metrics"]["wape_pct"]})
    await db.flush()
    return {**_run_dict(run), "is_production_conversion_validated": False}


# ------------------------------------------------------------------------------------------------ lifecycle
async def _trained_run(db, tenant_id: str, family: str, version: str) -> Optional[CommercialMlRun]:
    return (await db.execute(select(CommercialMlRun).where(and_(
        CommercialMlRun.tenant_id == tenant_id, CommercialMlRun.model_family == family,
        CommercialMlRun.mlflow_model_version == str(version), CommercialMlRun.status.in_(("trained", "rejected_gate"))))
        .order_by(CommercialMlRun.created_at.desc()))).scalars().first()


async def promote(db: AsyncSession, tenant_id: str, actor_id: str, family: str, version: str, reason: str) -> Dict[str, Any]:
    if family not in BINARY:
        raise _err(422, "NOT_PROMOTABLE", message="Only lead_scoring and churn models are promoted.")
    await extraction.verify_rls_context(db, tenant_id)
    parent = await _trained_run(db, tenant_id, family, version)
    if parent is None:
        raise _err(404, "MODEL_VERSION_NOT_FOUND", message="No run of this tenant registered that version.")
    if not parent.gate_passed:
        raise _err(409, "QUALITY_GATE_FAILED", gate_reasons=parent.gate_reasons)
    res = await client.call("POST", "/commercial/model/promote", tenant_id, admin=True,
                            payload={"model_family": family, "version": str(version), "reason": reason})
    return await _lifecycle_row(db, tenant_id, actor_id, parent, "promoted", reason, res)


async def rollback(db: AsyncSession, tenant_id: str, actor_id: str, family: str, version: Optional[str], reason: str) -> Dict[str, Any]:
    if family not in BINARY:
        raise _err(422, "NOT_PROMOTABLE", message="Only lead_scoring and churn models are rolled back.")
    await extraction.verify_rls_context(db, tenant_id)
    if version is not None:
        parent = await _trained_run(db, tenant_id, family, version)
        if parent is None:
            raise _err(404, "MODEL_VERSION_NOT_FOUND", message="No run of this tenant registered that version.")
    res = await client.call("POST", "/commercial/model/rollback", tenant_id, admin=True,
                            payload={"model_family": family, "version": None if version is None else str(version),
                                     "reason": reason})
    parent = await _trained_run(db, tenant_id, family, res["active_champion_version"])
    if parent is None:
        raise _err(409, "RUN_LOG_MISSING", message="Registry champion has no matching run-log entry for this tenant.")
    return await _lifecycle_row(db, tenant_id, actor_id, parent, "rolled_back", reason, res)


async def _lifecycle_row(db, tenant_id, actor_id, parent: CommercialMlRun, status_: str, reason: str, res: Dict[str, Any]):
    row = CommercialMlRun(
        id=str(uuid.uuid4()), tenant_id=tenant_id, model_family=parent.model_family, data_source=parent.data_source,
        parent_run_id=parent.id, dataset_sha256=parent.dataset_sha256, feature_schema_sha256=parent.feature_schema_sha256,
        row_count=parent.row_count, window_start=parent.window_start, window_end=parent.window_end,
        split_strategy="temporal", metrics_json=parent.metrics_json, baseline_metrics_json=parent.baseline_metrics_json,
        gate_passed=True, gate_reasons=[], mlflow_run_id=parent.mlflow_run_id, mlflow_model_name=parent.mlflow_model_name,
        mlflow_model_version=parent.mlflow_model_version, status=status_, reason=reason[:256], triggered_by=actor_id,
        created_at=_now())
    db.add(row)
    _audit(db, tenant_id, actor_id, "ML_MODEL_PROMOTED" if status_ == "promoted" else "ML_MODEL_ROLLED_BACK",
           "PROMOTE" if status_ == "promoted" else "ROLLBACK", row.id,
           {"model_family": parent.model_family, "mlflow_model_version": parent.mlflow_model_version, "registry": res})
    await db.flush()
    return {**_run_dict(row), "registry": res}


async def list_runs(db: AsyncSession, tenant_id: str, family: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    await extraction.verify_rls_context(db, tenant_id)
    q = select(CommercialMlRun).where(CommercialMlRun.tenant_id == tenant_id)
    if family:
        q = q.where(CommercialMlRun.model_family == family)
    rows = (await db.execute(q.order_by(CommercialMlRun.created_at.desc()).limit(limit))).scalars().all()
    return [_run_dict(r) for r in rows]


async def latest_run(db: AsyncSession, tenant_id: str, family: str) -> Optional[Dict[str, Any]]:
    r = (await db.execute(select(CommercialMlRun).where(and_(CommercialMlRun.tenant_id == tenant_id,
                                                             CommercialMlRun.model_family == family))
                          .order_by(CommercialMlRun.created_at.desc()).limit(1))).scalars().first()
    return _run_dict(r) if r else None


# ------------------------------------------------------------------------------------------------ inference
def _decorate(res: Dict[str, Any]) -> Dict[str, Any]:
    res.setdefault("is_production_conversion_validated", False)
    res["advisory_note"] = NOT_VALIDATED_NOTE if res.get("provenance") == "tenant_historical" else \
        "Transparent heuristic: no tenant-trained model is promoted. Rule points, not a probability."
    return res


async def predict_lead(db: AsyncSession, tenant_id: str, lead_id: str) -> Dict[str, Any]:
    await extraction.verify_rls_context(db, tenant_id)
    data = await extraction.single_lead(db, tenant_id, lead_id)
    if data is None:
        raise _err(404, "LEAD_NOT_FOUND")
    created = F.utc(data["lead"]["created_at"])
    window_end = min(_now(), created + timedelta(days=F.LEAD_WINDOW_DAYS))
    feats = F.lead_features(data["lead"], data["activities"], window_end)
    complete = window_end >= created + timedelta(days=F.LEAD_WINDOW_DAYS)
    res = await client.call("POST", "/commercial/predict/lead_scoring", tenant_id, passthrough_404=True,
                            payload={"subject_id": lead_id, "features": feats, "observation_complete": complete})
    if res.get("_not_found"):
        h = F.heuristic_lead_score(feats)
        res = {"tenant_id": tenant_id, "task_type": "lead_scoring", "subject_id": lead_id, "lead_id": lead_id,
               "provenance": "heuristic", "win_probability": None, **h, "risk_band": None, "model_name": None,
               "model_version": None, "mlflow_run_id": None, "trained_at": None, "dataset_sha256": None,
               "observation_complete": complete, "fallback_reason": "NO_TENANT_CHAMPION"}
    res["lead_id"] = lead_id
    return _decorate(res)


async def predict_churn(db: AsyncSession, tenant_id: str, account_id: str) -> Dict[str, Any]:
    await extraction.verify_rls_context(db, tenant_id)
    hist = await extraction.account_history(db, tenant_id, account_id)
    if not hist["accounts"]:
        raise _err(404, "ACCOUNT_NOT_FOUND")
    acc = hist["accounts"][0]
    feats = F.churn_features(acc, hist["orders"].get(acc["id"], []), hist["tickets"].get(acc["id"], []),
                             hist["activities"].get(acc["id"], []), _now())
    res = await client.call("POST", "/commercial/predict/churn", tenant_id, passthrough_404=True,
                            payload={"subject_id": account_id, "features": feats})
    if res.get("_not_found"):
        h = F.heuristic_churn_score(feats)
        res = {"tenant_id": tenant_id, "task_type": "churn", "subject_id": account_id, "provenance": "heuristic",
               "churn_probability": None, **h, "risk_band": None, "model_name": None, "model_version": None,
               "mlflow_run_id": None, "trained_at": None, "dataset_sha256": None, "fallback_reason": "NO_TENANT_CHAMPION"}
    res["account_id"] = account_id
    return _decorate(res)


async def overview(db: AsyncSession, tenant_id: str) -> Dict[str, Any]:
    await extraction.verify_rls_context(db, tenant_id)
    remote = await client.call("GET", "/commercial/overview", tenant_id)
    policy = await governance.get_policy(db, tenant_id)
    models: Dict[str, Any] = {}
    for fam in BINARY:
        d = remote["families"].get(fam) or {}
        champ = d.get("champion")
        models[fam] = {**d, "serving_provenance": "tenant_historical" if champ else "heuristic",
                       "latest_run": await latest_run(db, tenant_id, fam)}
    fb = await latest_run(db, tenant_id, "forecast_backtest")
    models["forecast_backtest"] = {"serving_provenance": "deterministic", "latest_run": fb}
    lead = models["lead_scoring"]
    champ = lead.get("champion")
    return {
        "tenant_id": tenant_id,
        "provenance": lead["serving_provenance"],
        # legacy-compatible keys consumed by analytics_dashboard.js
        "champion": ({"model_name": lead.get("model_name"), "version": champ["version"], "algorithm": champ.get("algorithm"),
                      "test_roc_auc": champ.get("test_roc_auc"), "run_id": champ.get("mlflow_run_id"),
                      "dataset_sha256": champ.get("dataset_sha256"), "trained_at": champ.get("trained_at"),
                      "previous_version": lead.get("previous_version")} if champ else None),
        "drift_summary": None,
        "delayed_evaluation": {"accuracy": None, "labeled_count": 0,
                               "note": "post-deployment outcome tracking not implemented: conversion impact NOT TESTED"},
        "recent_predictions": remote.get("recent_predictions", []),
        "prediction_count": remote.get("prediction_count", 0),
        "commercial_models": models,
        "governance": {k: policy[k] for k in ("ml_training_authorized", "consent_version", "authorized_at")},
        "is_production_conversion_validated": False,
    }
