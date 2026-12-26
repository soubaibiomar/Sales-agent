r"""
Authenticated Multi-Tenant Telephony Administration API (Phase C07 — Tasks 05 & 06).

Enforces:
- RS256 `get_security_context` (zero trust in client `X-Tenant-ID`).
- RBAC: read requires `integrations:manage` / `tenant:read` / `voice:copilot`;
  create/update/delete require `integrations:manage` + step-up MFA (`ctx.mfa_verified`).
- Strict validation of local SIP destinations (`^7\d{3}$` or `^10\d{2}$`) and human
  escalation extensions (`^(10\d{2}|20\d{2})$`) — blocks arbitrary SIP dial strings,
  AMI command injection, and unauthorized public PSTN numbers until C06 is approved.
- Retention capped <= 90 days (Law 09-08 / GDPR).
- AuditEvent recorded on every configuration mutation.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.core.auth_middleware import SecurityContext, get_security_context
from src.backend.core.database import get_db_session
from src.backend.core.policy_service import PolicyService
from src.backend.models.entities import AuditEvent, TenantTelephonyConfig

router = APIRouter(prefix="/telephony", tags=["Multi-Tenant Telephony Administration"])

_ALLOWED_DEST_RE = re.compile(r"^(7\d{3}|10\d{2})$")
_ALLOWED_ESC_RE = re.compile(r"^(10\d{2}|20\d{2})$")
_ALLOWED_LANGS = {"fr-FR", "en-US", "ar-MA", "ary-Arab", "ary-Latn"}
_ALLOWED_ROLES = {"customer_voice_agent", "order_payment", "product_knowledge", "support_returns"}


def _require_read(ctx: SecurityContext) -> None:
    ok = (
        PolicyService.check_permission(ctx.roles, "integrations:manage")
        or PolicyService.check_permission(ctx.roles, "tenant:read")
        or PolicyService.check_permission(ctx.roles, "voice:copilot")
    )
    if not ok:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Telephony read permission required.")


def _require_admin_write(ctx: SecurityContext) -> None:
    if not PolicyService.check_permission(ctx.roles, "integrations:manage"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Telephony administration requires integrations:manage permission.",
        )
    if not ctx.mfa_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Telephony configuration changes require step-up MFA verification.",
        )


class TelephonyConfigCreate(BaseModel):
    endpoint_name: str = Field(..., min_length=2, max_length=64)
    inbound_destination: str = Field(..., min_length=4, max_length=32)
    assigned_agent_role: str = Field(default="customer_voice_agent")
    is_enabled: bool = True
    supported_languages: List[str] = Field(default_factory=lambda: ["fr-FR", "en-US", "ar-MA"])
    business_hours_start_hour: int = Field(default=8, ge=0, le=23)
    business_hours_end_hour: int = Field(default=19, ge=1, le=24)
    timezone: str = Field(default="Africa/Casablanca", min_length=3, max_length=64)
    max_concurrent_calls: int = Field(default=5, ge=1, le=100)
    human_escalation_ext: str = Field(default="2000")
    allow_outbound_calls: bool = False
    recording_enabled: bool = False
    recording_retention_days: int = Field(default=90, ge=1, le=90)

    @field_validator("inbound_destination")
    @classmethod
    def _val_dest(cls, v: str) -> str:
        s = v.strip()
        if not _ALLOWED_DEST_RE.match(s):
            raise ValueError("Only local SIP destinations (7xxx or 10xx) are permitted until C06 PSTN authorization.")
        return s

    @field_validator("human_escalation_ext")
    @classmethod
    def _val_esc(cls, v: str) -> str:
        s = v.strip()
        if not _ALLOWED_ESC_RE.match(s):
            raise ValueError("Human escalation destination must be a local 10xx or 20xx SIP extension.")
        return s

    @field_validator("assigned_agent_role")
    @classmethod
    def _val_role(cls, v: str) -> str:
        if v not in _ALLOWED_ROLES:
            raise ValueError(f"Unsupported agent role {v!r}; allowed: {sorted(_ALLOWED_ROLES)}")
        return v

    @field_validator("supported_languages")
    @classmethod
    def _val_langs(cls, v: List[str]) -> List[str]:
        if not v or any(lang not in _ALLOWED_LANGS for lang in v):
            raise ValueError(f"Supported languages must be drawn from {sorted(_ALLOWED_LANGS)}")
        return v


class TelephonyConfigUpdate(BaseModel):
    endpoint_name: Optional[str] = Field(default=None, min_length=2, max_length=64)
    assigned_agent_role: Optional[str] = None
    is_enabled: Optional[bool] = None
    supported_languages: Optional[List[str]] = None
    business_hours_start_hour: Optional[int] = Field(default=None, ge=0, le=23)
    business_hours_end_hour: Optional[int] = Field(default=None, ge=1, le=24)
    timezone: Optional[str] = Field(default=None, min_length=3, max_length=64)
    max_concurrent_calls: Optional[int] = Field(default=None, ge=1, le=100)
    human_escalation_ext: Optional[str] = None
    allow_outbound_calls: Optional[bool] = None
    recording_enabled: Optional[bool] = None
    recording_retention_days: Optional[int] = Field(default=None, ge=1, le=90)

    @field_validator("human_escalation_ext")
    @classmethod
    def _val_esc(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        s = v.strip()
        if not _ALLOWED_ESC_RE.match(s):
            raise ValueError("Human escalation destination must be a local 10xx or 20xx SIP extension.")
        return s


def _serialize(row: TenantTelephonyConfig) -> dict:
    return {
        "id": row.id,
        "tenant_id": row.tenant_id,
        "endpoint_name": row.endpoint_name,
        "inbound_destination": row.inbound_destination,
        "assigned_agent_role": row.assigned_agent_role,
        "is_enabled": row.is_enabled,
        "supported_languages": row.supported_languages,
        "business_hours_start_hour": row.business_hours_start_hour,
        "business_hours_end_hour": row.business_hours_end_hour,
        "timezone": row.timezone,
        "max_concurrent_calls": row.max_concurrent_calls,
        "human_escalation_ext": row.human_escalation_ext,
        "allow_outbound_calls": row.allow_outbound_calls,
        "recording_enabled": row.recording_enabled,
        "recording_retention_days": row.recording_retention_days,
        "config_version": row.config_version,
        "updated_by": row.updated_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


@router.get("/configs")
async def list_telephony_configs(
    ctx: SecurityContext = Depends(get_security_context),
    db: AsyncSession = Depends(get_db_session),
):
    _require_read(ctx)
    stmt = select(TenantTelephonyConfig).where(TenantTelephonyConfig.tenant_id == ctx.tenant_id)
    rows = (await db.execute(stmt)).scalars().all()
    return {"tenant_id": ctx.tenant_id, "items": [_serialize(r) for r in rows]}


@router.get("/configs/{config_id}")
async def get_telephony_config(
    config_id: str,
    ctx: SecurityContext = Depends(get_security_context),
    db: AsyncSession = Depends(get_db_session),
):
    _require_read(ctx)
    stmt = select(TenantTelephonyConfig).where(
        and_(TenantTelephonyConfig.id == config_id, TenantTelephonyConfig.tenant_id == ctx.tenant_id)
    )
    row = (await db.execute(stmt)).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Telephony configuration not found.")
    return _serialize(row)


@router.post("/configs", status_code=status.HTTP_201_CREATED)
async def create_telephony_config(
    body: TelephonyConfigCreate,
    ctx: SecurityContext = Depends(get_security_context),
    db: AsyncSession = Depends(get_db_session),
):
    _require_admin_write(ctx)
    if body.business_hours_start_hour >= body.business_hours_end_hour:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="business_hours_start_hour must be before end_hour.")

    row = TenantTelephonyConfig(
        id=str(uuid.uuid4()),
        tenant_id=ctx.tenant_id,
        endpoint_name=body.endpoint_name,
        inbound_destination=body.inbound_destination,
        assigned_agent_role=body.assigned_agent_role,
        is_enabled=body.is_enabled,
        supported_languages=body.supported_languages,
        business_hours_start_hour=body.business_hours_start_hour,
        business_hours_end_hour=body.business_hours_end_hour,
        timezone=body.timezone,
        max_concurrent_calls=body.max_concurrent_calls,
        human_escalation_ext=body.human_escalation_ext,
        allow_outbound_calls=body.allow_outbound_calls,
        recording_enabled=body.recording_enabled,
        recording_retention_days=body.recording_retention_days,
        config_version=1,
        updated_by=ctx.user_id,
    )
    db.add(row)
    db.add(
        AuditEvent(
            id=str(uuid.uuid4()),
            tenant_id=ctx.tenant_id,
            event_type="TELEPHONY_CONFIG_CREATED",
            actor_id=ctx.user_id,
            resource_type="TENANT_TELEPHONY_CONFIG",
            resource_id=row.id,
            action="CREATE",
            payload_json={"inbound_destination": row.inbound_destination, "endpoint_name": row.endpoint_name},
        )
    )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Inbound destination is already assigned.",
        ) from exc
    await db.refresh(row)
    return _serialize(row)


@router.put("/configs/{config_id}")
async def update_telephony_config(
    config_id: str,
    body: TelephonyConfigUpdate,
    ctx: SecurityContext = Depends(get_security_context),
    db: AsyncSession = Depends(get_db_session),
):
    _require_admin_write(ctx)
    stmt = select(TenantTelephonyConfig).where(
        and_(TenantTelephonyConfig.id == config_id, TenantTelephonyConfig.tenant_id == ctx.tenant_id)
    )
    row = (await db.execute(stmt)).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Telephony configuration not found.")

    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(row, k, v)
    row.config_version += 1
    row.updated_by = ctx.user_id
    row.updated_at = datetime.now(timezone.utc)

    db.add(
        AuditEvent(
            id=str(uuid.uuid4()),
            tenant_id=ctx.tenant_id,
            event_type="TELEPHONY_CONFIG_UPDATED",
            actor_id=ctx.user_id,
            resource_type="TENANT_TELEPHONY_CONFIG",
            resource_id=row.id,
            action="UPDATE",
            payload_json={"config_version": row.config_version, "fields": sorted(changes.keys())},
        )
    )
    await db.commit()
    await db.refresh(row)
    return _serialize(row)


@router.delete("/configs/{config_id}", status_code=status.HTTP_200_OK)
async def delete_telephony_config(
    config_id: str,
    ctx: SecurityContext = Depends(get_security_context),
    db: AsyncSession = Depends(get_db_session),
):
    _require_admin_write(ctx)
    stmt = select(TenantTelephonyConfig).where(
        and_(TenantTelephonyConfig.id == config_id, TenantTelephonyConfig.tenant_id == ctx.tenant_id)
    )
    row = (await db.execute(stmt)).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Telephony configuration not found.")

    dest = row.inbound_destination
    await db.delete(row)
    db.add(
        AuditEvent(
            id=str(uuid.uuid4()),
            tenant_id=ctx.tenant_id,
            event_type="TELEPHONY_CONFIG_DELETED",
            actor_id=ctx.user_id,
            resource_type="TENANT_TELEPHONY_CONFIG",
            resource_id=config_id,
            action="DELETE",
            payload_json={"inbound_destination": dest},
        )
    )
    await db.commit()
    return {"deleted": True, "id": config_id}
