"""
SSI-04 - persistent, versioned tenant sales playbooks.

Five base playbooks live in code (methodology.PLAYBOOKS). A tenant administrator may publish
a configuration for any of them; each publish creates an immutable version row
(tenant_sales_playbook_versions) and moves the active pointer (tenant_sales_playbooks). A rollback
is a new version that copies an older configuration, so history is never rewritten.

Configurable (validated):  persona name, enabled techniques (within the base playbook's family
rules), qualification weights and thresholds, closing policy, permitted commercial actions,
questions per turn.
NOT configurable (MANDATORY_SAFEGUARDS, enforced in code whatever the config says): honouring
opt-out and explicit rejection, no AI discount authority, explicit confirmation before any quote,
claim verification before speech, AI/recording disclosure, human transfer on request.

Tenant isolation: every query filters on the server-side tenant id and PostgreSQL RLS (migration
025) enforces the same boundary. Every mutation writes an AuditEvent.
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from collections import OrderedDict
from dataclasses import replace
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import and_, select

from src.backend.sales_intel.methodology import PLAYBOOKS, TECHNIQUES, Playbook

PERMITTED_ACTIONS = ("PREPARE_QUOTE", "SCHEDULE_FOLLOW_UP", "DISCOUNT_REVIEW_REQUEST", "RECOMMEND_ALTERNATIVE",
                     "UPSELL_SAME_CATEGORY", "TRANSFER_TO_HUMAN", "UPDATE_OPPORTUNITY")
MANDATORY_SAFEGUARDS = {
    "honour_opt_out": "An opt-out immediately stops follow-up; cannot be disabled.",
    "honour_explicit_rejection": "An explicit refusal ends the sales attempt; cannot be disabled.",
    "no_ai_discount_authority": "Only PricingService/approval policy grants discounts; cannot be disabled.",
    "explicit_quote_confirmation": "A quote is created only after explicit confirmation; cannot be disabled.",
    "claim_verification": "Prices/stock/discounts are verified before speech; cannot be disabled.",
    "ai_and_recording_disclosure": "AI and recording disclosure is played; cannot be disabled.",
    "human_transfer_on_request": "A request for a human is always honoured; cannot be disabled.",
}
_ALL_DIMS = {"purchasing_intent", "need", "budget_compatibility", "timeline", "decision_authority", "engagement",
             "product_suitability", "decision_process"}


class ClosingPolicy(BaseModel):
    allow_voice_quote: bool = True
    max_quote_quantity: int = Field(default=100, ge=1, le=100)
    offer_no_obligation_quote_on_indecision: bool = True


class PlaybookConfig(BaseModel):
    persona_name: str = Field(default="Selia", min_length=2, max_length=40, pattern=r"^[A-Za-zÀ-ÿ' -]+$")
    techniques: Optional[List[str]] = None             # None = base playbook techniques
    qualification_weights: Optional[Dict[str, float]] = None
    hot_threshold: float = Field(default=70.0, ge=40.0, le=95.0)
    warm_threshold: float = Field(default=45.0, ge=20.0, le=80.0)
    min_coverage: float = Field(default=0.5, ge=0.3, le=0.9)
    max_questions_per_turn: int = Field(default=1, ge=1, le=2)
    closing: ClosingPolicy = Field(default_factory=ClosingPolicy)
    permitted_actions: List[str] = Field(default_factory=lambda: list(PERMITTED_ACTIONS))

    model_config = {"extra": "forbid"}

    @model_validator(mode="before")
    @classmethod
    def _no_safeguard_override(cls, data: Any) -> Any:
        if isinstance(data, dict):
            bad = sorted(set(data) & set(MANDATORY_SAFEGUARDS))
            if bad:
                raise ValueError(f"mandatory safeguards cannot be configured: {bad}")
        return data

    @field_validator("techniques")
    @classmethod
    def _techniques(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        if v is None:
            return v
        unknown = [t for t in v if t not in TECHNIQUES]
        if unknown or not v:
            raise ValueError(f"unknown or empty techniques: {unknown}")
        return sorted(set(v), key=v.index)

    @field_validator("permitted_actions")
    @classmethod
    def _actions(cls, v: List[str]) -> List[str]:
        unknown = [a for a in v if a not in PERMITTED_ACTIONS]
        if unknown:
            raise ValueError(f"unknown commercial actions: {unknown}")
        if "TRANSFER_TO_HUMAN" not in v:
            v = v + ["TRANSFER_TO_HUMAN"]  # mandatory safeguard: a human is always reachable
        return v

    @model_validator(mode="after")
    def _thresholds(self) -> "PlaybookConfig":
        if self.warm_threshold >= self.hot_threshold:
            raise ValueError("warm_threshold must be below hot_threshold")
        return self


def validate_config(playbook_key: str, raw: Dict[str, Any]) -> PlaybookConfig:
    if playbook_key not in PLAYBOOKS:
        raise ValueError(f"unknown playbook {playbook_key!r}")
    base = PLAYBOOKS[playbook_key]
    cfg = PlaybookConfig.model_validate(raw)
    if cfg.techniques and "challenger" in cfg.techniques and base.segment != "B2B":
        raise ValueError("the challenger technique is restricted to B2B playbooks")
    if cfg.qualification_weights is not None:
        w = cfg.qualification_weights
        allowed = set(base.weights)
        if set(w) - allowed or set(w) - _ALL_DIMS:
            raise ValueError(f"weights must use the {base.segment} dimensions: {sorted(allowed)}")
        if any(x < 0 or x > 0.6 for x in w.values()):
            raise ValueError("each weight must be between 0 and 0.6")
        if abs(sum(w.values()) - 1.0) > 1e-6:
            raise ValueError("qualification weights must sum to 1")
    return cfg


def effective_playbook(playbook_key: str, config: Optional[Dict[str, Any]]) -> Playbook:
    """Base playbook with the tenant's validated overrides applied."""
    base = PLAYBOOKS[playbook_key]
    if not config:
        return base
    return replace(base, techniques=tuple(config.get("techniques") or base.techniques),
                   weights=dict(config.get("qualification_weights") or base.weights),
                   max_questions_per_turn=int(config.get("max_questions_per_turn") or base.max_questions_per_turn))


def _sha(config: Dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(config, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# ------------------------------------------------------------------ cache (tenant-scoped, short TTL)
_CACHE: "OrderedDict[Tuple[str, str], Tuple[float, Optional[Dict[str, Any]]]]" = OrderedDict()
CACHE_TTL_S = 30.0


def invalidate(tenant_id: str) -> None:
    for k in [k for k in _CACHE if k[0] == tenant_id]:
        _CACHE.pop(k, None)


async def resolve_active_playbook(db, tenant_id: str, requested_key: Optional[str]) -> Optional[Dict[str, Any]]:
    """Active config for the requested playbook, else the tenant default, else None (code defaults)."""
    from src.backend.models.entities import TenantSalesPlaybook, TenantSalesPlaybookVersion
    key = (tenant_id, requested_key or "")
    hit = _CACHE.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_TTL_S:
        return hit[1]
    try:
        rows = (await db.execute(select(TenantSalesPlaybook).where(TenantSalesPlaybook.tenant_id == tenant_id))).scalars().all()
    except Exception:  # table absent on a not-yet-migrated database: code defaults stay authoritative
        return None
    chosen = next((r for r in rows if r.playbook_key == requested_key), None) or next((r for r in rows if r.is_default), None)
    out = None
    if chosen is not None:
        ver = (await db.execute(select(TenantSalesPlaybookVersion).where(and_(
            TenantSalesPlaybookVersion.tenant_id == tenant_id, TenantSalesPlaybookVersion.playbook_key == chosen.playbook_key,
            TenantSalesPlaybookVersion.version == chosen.active_version)))).scalar_one_or_none()
        if ver is not None:
            out = {"playbook_id": chosen.playbook_key, "version": ver.version, "config": dict(ver.config_json),
                   "source": "TENANT", "sha256": ver.config_sha256}
    _CACHE[key] = (time.monotonic(), out)
    while len(_CACHE) > 2000:
        _CACHE.popitem(last=False)
    return out


# ------------------------------------------------------------------ administration
async def publish(db, tenant_id: str, playbook_key: str, raw_config: Dict[str, Any], actor_id: str, *,
                  note: Optional[str] = None, make_default: Optional[bool] = None, action: str = "PUBLISH") -> Dict[str, Any]:
    """Validates and appends a new version, moves the active pointer, writes an AuditEvent.
    Concurrency: the (tenant, key, version) unique constraint rejects a racing duplicate version."""
    from src.backend.models.entities import AuditEvent, TenantSalesPlaybook, TenantSalesPlaybookVersion
    cfg = validate_config(playbook_key, raw_config).model_dump()
    head = (await db.execute(select(TenantSalesPlaybook).where(and_(
        TenantSalesPlaybook.tenant_id == tenant_id, TenantSalesPlaybook.playbook_key == playbook_key))
        .with_for_update())).scalar_one_or_none()
    last = 0
    if head is not None:
        last = max([head.active_version] + list((await db.execute(select(TenantSalesPlaybookVersion.version).where(and_(
            TenantSalesPlaybookVersion.tenant_id == tenant_id,
            TenantSalesPlaybookVersion.playbook_key == playbook_key)))).scalars().all()))
    version = last + 1
    sha = _sha(cfg)
    db.add(TenantSalesPlaybookVersion(id=str(uuid.uuid4()), tenant_id=tenant_id, playbook_key=playbook_key, version=version,
                                      config_json=cfg, config_sha256=sha, change_note=(note or "")[:300] or None,
                                      created_by=actor_id))
    if make_default:
        for other in (await db.execute(select(TenantSalesPlaybook).where(and_(
                TenantSalesPlaybook.tenant_id == tenant_id, TenantSalesPlaybook.is_default.is_(True))))).scalars().all():
            other.is_default = False
        await db.flush()
    if head is None:
        head = TenantSalesPlaybook(id=str(uuid.uuid4()), tenant_id=tenant_id, playbook_key=playbook_key, active_version=version,
                                   is_default=bool(make_default), updated_by=actor_id)
        db.add(head)
    else:
        head.active_version = version
        head.updated_by = actor_id
        if make_default is not None:
            head.is_default = bool(make_default)
    db.add(AuditEvent(id=str(uuid.uuid4()), tenant_id=tenant_id, actor_id=actor_id, event_type=f"SALES_PLAYBOOK_{action}",
                      action=action, resource_type="TENANT_SALES_PLAYBOOK", resource_id=head.id,
                      payload_json={"playbook_key": playbook_key, "version": version, "config_sha256": sha,
                                    "previous_version": last or None, "note": (note or "")[:120]}))
    await db.flush()
    invalidate(tenant_id)
    return {"playbook_key": playbook_key, "version": version, "config": cfg, "config_sha256": sha,
            "is_default": head.is_default}


async def rollback(db, tenant_id: str, playbook_key: str, to_version: int, actor_id: str) -> Dict[str, Any]:
    from src.backend.models.entities import TenantSalesPlaybookVersion
    old = (await db.execute(select(TenantSalesPlaybookVersion).where(and_(
        TenantSalesPlaybookVersion.tenant_id == tenant_id, TenantSalesPlaybookVersion.playbook_key == playbook_key,
        TenantSalesPlaybookVersion.version == to_version)))).scalar_one_or_none()
    if old is None:
        raise LookupError("version not found")
    return await publish(db, tenant_id, playbook_key, dict(old.config_json), actor_id,
                         note=f"rollback to v{to_version}", action="ROLLBACK")


async def list_playbooks(db, tenant_id: str) -> List[Dict[str, Any]]:
    from src.backend.models.entities import TenantSalesPlaybook
    rows = {r.playbook_key: r for r in (await db.execute(
        select(TenantSalesPlaybook).where(TenantSalesPlaybook.tenant_id == tenant_id))).scalars().all()}
    out = []
    for key, base in PLAYBOOKS.items():
        r = rows.get(key)
        out.append({"playbook_key": key, "segment": base.segment, "base_version": base.version,
                    "qualification_method": base.qualification_method, "configured": r is not None,
                    "active_version": r.active_version if r else None, "is_default": bool(r and r.is_default),
                    "base_techniques": list(base.techniques), "base_weights": base.weights})
    return out


async def history(db, tenant_id: str, playbook_key: str) -> List[Dict[str, Any]]:
    from src.backend.models.entities import TenantSalesPlaybookVersion
    rows = (await db.execute(select(TenantSalesPlaybookVersion).where(and_(
        TenantSalesPlaybookVersion.tenant_id == tenant_id, TenantSalesPlaybookVersion.playbook_key == playbook_key))
        .order_by(TenantSalesPlaybookVersion.version.desc()))).scalars().all()
    return [{"version": r.version, "config": r.config_json, "config_sha256": r.config_sha256, "note": r.change_note,
             "created_by": r.created_by, "created_at": r.created_at.isoformat() if r.created_at else None} for r in rows]
