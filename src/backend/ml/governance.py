"""C12 tenant ML governance (migration 027): opt-in, consent attribution and eligibility floors.

Fail closed: a tenant without a governance row is NOT authorised. Thresholds may be raised above the platform
floors but never lowered below them (enforced here and by CHECK constraints in PostgreSQL)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.models.entities import AuditEvent, TenantMlGovernance

FLOORS: Dict[str, float] = {
    "min_lead_closed": 30, "min_lead_class_count": 5, "min_churn_accounts": 25, "min_churn_observed_days": 60,
    "min_churn_class_count": 5, "min_forecast_sales_days": 14, "min_roc_auc": 0.60,
}
MAX_ROC_AUC = 0.99


class GovernanceValidationError(ValueError):
    pass


def _to_dict(row: Optional[TenantMlGovernance], tenant_id: str) -> Dict[str, Any]:
    if row is None:
        return {"tenant_id": tenant_id, "ml_training_authorized": False, "authorized_by": None, "authorized_at": None,
                "consent_version": None, **FLOORS, "configured": False}
    out = {"tenant_id": row.tenant_id, "ml_training_authorized": bool(row.ml_training_authorized),
           "authorized_by": row.authorized_by,
           "authorized_at": row.authorized_at.isoformat() if row.authorized_at else None,
           "consent_version": row.consent_version, "configured": True}
    for k in FLOORS:
        v = getattr(row, k)
        if v is None:
            v = FLOORS[k]
        out[k] = float(Decimal(str(v))) if k == "min_roc_auc" else int(v)
    return out


async def get_policy(db: AsyncSession, tenant_id: str) -> Dict[str, Any]:
    row = (await db.execute(select(TenantMlGovernance).where(TenantMlGovernance.tenant_id == tenant_id))).scalar_one_or_none()
    return _to_dict(row, tenant_id)


async def set_policy(db: AsyncSession, tenant_id: str, actor_id: str, *, ml_training_authorized: bool,
                     consent_version: Optional[str], thresholds: Dict[str, Any]) -> Dict[str, Any]:
    if ml_training_authorized and not (consent_version and consent_version.strip()):
        raise GovernanceValidationError("consent_version is required to authorise training")
    clean: Dict[str, Any] = {}
    for k, v in (thresholds or {}).items():
        if k not in FLOORS:
            raise GovernanceValidationError(f"unknown threshold {k}")
        if v is None:
            continue
        if k == "min_roc_auc":
            v = float(v)
            if not FLOORS[k] <= v <= MAX_ROC_AUC:
                raise GovernanceValidationError(f"min_roc_auc must be within [{FLOORS[k]}, {MAX_ROC_AUC}]")
        else:
            v = int(v)
            if v < FLOORS[k]:
                raise GovernanceValidationError(f"{k} cannot be lowered below the platform floor {int(FLOORS[k])}")
        clean[k] = v
    row = (await db.execute(select(TenantMlGovernance).where(TenantMlGovernance.tenant_id == tenant_id))).scalar_one_or_none()
    before = _to_dict(row, tenant_id)
    if row is None:
        row = TenantMlGovernance(tenant_id=tenant_id)
        db.add(row)
    now = datetime.now(timezone.utc)
    row.ml_training_authorized = bool(ml_training_authorized)
    if ml_training_authorized:
        row.authorized_by, row.authorized_at, row.consent_version = actor_id, now, consent_version.strip()
    else:
        row.authorized_by = row.authorized_at = None
        row.consent_version = consent_version.strip() if consent_version else None
    for k, v in clean.items():
        setattr(row, k, v)
    row.updated_by, row.updated_at = actor_id, now
    await db.flush()
    after = _to_dict(row, tenant_id)
    db.add(AuditEvent(id=str(uuid.uuid4()), tenant_id=tenant_id, actor_id=actor_id, event_type="ML_GOVERNANCE_UPDATED",
                      action="UPDATE", resource_type="TENANT_ML_GOVERNANCE", resource_id=tenant_id,
                      payload={"before": {k: before[k] for k in ("ml_training_authorized", "consent_version", *FLOORS)},
                               "after": {k: after[k] for k in ("ml_training_authorized", "consent_version", *FLOORS)}}))
    await db.flush()
    return after
