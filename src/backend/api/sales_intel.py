"""
SSI-07 Best Next Action API (and SSI-08 sales-intelligence read endpoints).

- RS256 `get_security_context`: tenant comes from the verified token; RLS session via get_db_session.
- Read: `crm:read`. Accepting a recommendation: `crm:write`, and only low-risk CRM actions
  (next_action.EXECUTABLE); commercial actions stay in their own domain workflows and approvals.
- Predictive signals come from the commercial MLOps bridge when it is configured for the tenant;
  unavailability is reported, never replaced by a guessed value.
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.core.auth_middleware import SecurityContext, get_security_context
from src.backend.core.database import get_db_session
from src.backend.core.policy_service import PolicyService
from src.backend.sales_intel import next_action as BNA

router = APIRouter(prefix="/sales-intel", tags=["Sales Intelligence"])


def _require(ctx: SecurityContext, perm: str) -> None:
    if not PolicyService.check_permission(ctx.roles, perm):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"{perm} permission required.")


def mlops_predictor(ctx: SecurityContext, db: AsyncSession | None = None):
    """Async lead-score predictor. With the C12 commercial stack configured, the score comes from this tenant's
    promoted champion (provenance tenant_historical) or a labelled heuristic, on features rebuilt from its CRM records
    under RLS; otherwise from the legacy synthetic bridge. Tenant/key are always resolved server-side."""
    from src.backend.api.mlops_bridge import LeadPredictionProxyRequest, _proxy_request
    from src.backend.ml import client as commercial_client, service as ml_service

    async def predict(features: Dict[str, Any]) -> Dict[str, Any]:
        if db is not None and commercial_client.is_configured():
            return await ml_service.predict_lead(db, ctx.tenant_id, features["lead_id"])
        body = LeadPredictionProxyRequest(**features)
        out = await _proxy_request("POST", "/predict", ctx, payload=body.model_dump())
        out.setdefault("provenance", "synthetic_bootstrap")
        return out
    return predict


@router.get("/leads/{lead_id}/next-actions")
async def next_actions(lead_id: str, include_predictions: bool = Query(default=True),
                       ctx: SecurityContext = Depends(get_security_context), db: AsyncSession = Depends(get_db_session)):
    _require(ctx, "crm:read")
    out = await BNA.generate(db, ctx.tenant_id, lead_id, predictor=mlops_predictor(ctx, db) if include_predictions else None)
    if out is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found.")
    await db.commit()
    return out


@router.post("/leads/{lead_id}/next-actions/{rec_id}/accept")
async def accept_next_action(lead_id: str, rec_id: str, ctx: SecurityContext = Depends(get_security_context),
                             db: AsyncSession = Depends(get_db_session)):
    _require(ctx, "crm:write")
    try:
        res = await BNA.accept_recommendation(db, ctx.tenant_id, lead_id, rec_id, ctx.user_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    await db.commit()
    return res


def _require_manager(ctx: SecurityContext) -> None:
    """Coaching is a management function: privileged roles only (sales_manager, tenant_admin, super_admin)."""
    if not PolicyService.has_privileged_role(ctx.roles):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Sales coaching is restricted to managers.")


@router.get("/calls/{session_id}/coaching")
async def call_coaching(session_id: str, ctx: SecurityContext = Depends(get_security_context),
                        db: AsyncSession = Depends(get_db_session)):
    from src.backend.sales_intel import coaching as C
    _require_manager(ctx)
    out = await C.coach_call(db, ctx.tenant_id, session_id)
    if out is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call not found.")
    return out


@router.get("/coaching/summary")
async def coaching_summary(limit: int = Query(default=50, ge=1, le=200), ctx: SecurityContext = Depends(get_security_context),
                           db: AsyncSession = Depends(get_db_session)):
    from src.backend.sales_intel import coaching as C
    _require_manager(ctx)
    return await C.coaching_summary(db, ctx.tenant_id, limit=limit)
