"""
SSI-04 Sales Playbook Administration API.

- RS256 `get_security_context`: tenant comes from the verified token, never from the client.
- Read: `crm:read` or `ai:manage`. Publish / rollback: `ai:manage` + step-up MFA.
- Validation (playbook_store.validate_config) rejects unknown techniques, invalid weights and any
  attempt to configure a mandatory safeguard. Every mutation is versioned and audited.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.core.auth_middleware import SecurityContext, get_security_context
from src.backend.core.database import get_db_session
from src.backend.core.policy_service import PolicyService
from src.backend.sales_intel import playbook_store as store

router = APIRouter(prefix="/sales-intel/playbooks", tags=["Sales Intelligence Playbooks"])


def _require_read(ctx: SecurityContext) -> None:
    if not (PolicyService.check_permission(ctx.roles, "crm:read") or PolicyService.check_permission(ctx.roles, "ai:manage")):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="crm:read or ai:manage permission required.")


def _require_write(ctx: SecurityContext) -> None:
    if not PolicyService.check_permission(ctx.roles, "ai:manage"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Playbook configuration requires ai:manage.")
    if not ctx.mfa_verified:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Playbook changes require step-up MFA.")


def _key(playbook_key: str) -> str:
    if playbook_key not in store.PLAYBOOKS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown playbook.")
    return playbook_key


class PublishBody(BaseModel):
    config: Dict[str, Any]
    change_note: Optional[str] = Field(default=None, max_length=300)
    make_default: Optional[bool] = None


class RollbackBody(BaseModel):
    to_version: int = Field(..., ge=1)


@router.get("")
async def list_playbooks(ctx: SecurityContext = Depends(get_security_context), db: AsyncSession = Depends(get_db_session)):
    _require_read(ctx)
    return {"playbooks": await store.list_playbooks(db, ctx.tenant_id),
            "mandatory_safeguards": store.MANDATORY_SAFEGUARDS, "permitted_actions": list(store.PERMITTED_ACTIONS)}


@router.get("/{playbook_key}")
async def get_playbook(playbook_key: str, ctx: SecurityContext = Depends(get_security_context),
                       db: AsyncSession = Depends(get_db_session)):
    _require_read(ctx)
    active = await store.resolve_active_playbook(db, ctx.tenant_id, _key(playbook_key))
    if active is None or active["playbook_id"] != playbook_key:
        return {"playbook_key": playbook_key, "source": "CODE_DEFAULT", "version": None,
                "config": store.PlaybookConfig().model_dump()}
    return active


@router.get("/{playbook_key}/versions")
async def playbook_versions(playbook_key: str, ctx: SecurityContext = Depends(get_security_context),
                            db: AsyncSession = Depends(get_db_session)):
    _require_read(ctx)
    return {"playbook_key": playbook_key, "versions": await store.history(db, ctx.tenant_id, _key(playbook_key))}


@router.put("/{playbook_key}")
async def publish_playbook(playbook_key: str, body: PublishBody, ctx: SecurityContext = Depends(get_security_context),
                           db: AsyncSession = Depends(get_db_session)):
    _require_write(ctx)
    try:
        out = await store.publish(db, ctx.tenant_id, _key(playbook_key), body.config, ctx.user_id,
                                  note=body.change_note, make_default=body.make_default)
    except (ValueError, ValidationError) as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)[:600])
    await db.commit()
    return out


@router.post("/{playbook_key}/rollback")
async def rollback_playbook(playbook_key: str, body: RollbackBody, ctx: SecurityContext = Depends(get_security_context),
                            db: AsyncSession = Depends(get_db_session)):
    _require_write(ctx)
    try:
        out = await store.rollback(db, ctx.tenant_id, _key(playbook_key), body.to_version, ctx.user_id)
    except LookupError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Version not found.")
    await db.commit()
    return out
