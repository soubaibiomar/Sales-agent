"""
Tenant Lifecycle & Context Switching API Endpoints.
Guarantees tenant isolation and zero-trust validation on tenant switching.
"""
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.core.database import get_db_session, bind_tenant_context, resolve_login_tenants
from src.backend.core.step_up import consume_totp
from src.backend.core.security import SecurityService
from src.backend.core.policy_service import policy_service
from src.backend.core.auth_middleware import (
    get_security_context, SecurityContext, require_permission, require_privileged_mfa
)
from src.backend.schemas.identity import (
    TenantCreateRequest, TenantResponse
)
from src.backend.schemas.auth import (
    TenantSwitchRequest, TokenResponse, UserSummary
)
from src.backend.models.entities import Tenant, UserRole, Role, User

router = APIRouter(prefix="/tenants", tags=["Tenancy"])

@router.get("/current", response_model=TenantResponse)
async def get_current_tenant(
    context: SecurityContext = Depends(get_security_context),
    db: AsyncSession = Depends(get_db_session)
):
    """Returns details of the currently authenticated tenant."""
    stmt = select(Tenant).where(Tenant.id == context.tenant_id)
    res = await db.execute(stmt)
    tenant = res.scalars().first()
    if not tenant:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Tenant not found", "correlation_id": context.correlation_id}
        )
    return tenant

@router.post("", response_model=TenantResponse)
async def create_tenant(
    req: TenantCreateRequest,
    context: SecurityContext = Depends(require_permission("*")),
    _mfa: SecurityContext = Depends(require_privileged_mfa),
    db: AsyncSession = Depends(get_db_session)
):
    """Provisions a new tenant. Restricted to super_admin."""
    # Check slug uniqueness
    stmt = select(Tenant).where(Tenant.slug == req.slug)
    res = await db.execute(stmt)
    if res.scalars().first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": "Tenant with this slug already exists", "correlation_id": context.correlation_id}
        )

    tenant = Tenant(
        name=req.name,
        slug=req.slug,
        tier=req.tier
    )
    db.add(tenant)
    await db.commit()
    await db.refresh(tenant)
    return tenant

@router.post("/switch", response_model=TokenResponse)
async def switch_tenant(
    req: TenantSwitchRequest,
    context: SecurityContext = Depends(get_security_context),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Switches the active tenant for the logged-in identity (zero trust).

    * Membership is resolved through the SECURITY DEFINER lookup used by login: under
      FORCE RLS the current tenant's context cannot see another tenant's users, so the
      former query never found the membership and the switch could not work as the app role.
    * The tenant context is bound to the target only after membership is proven.
    * A member without any role in the target tenant is refused (no default role).
    * MFA is not carried across tenants: the target account has its own seed. The new
      token is MFA-verified only when a TOTP for the target account is supplied and
      consumed; otherwise privileged actions will ask for step-up again.
    """
    import uuid
    target_tenant_id = req.target_tenant_id
    denied = HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"error": "Cross-tenant access denied: You do not have an active membership in the target tenant.",
                "correlation_id": context.correlation_id})
    is_super_admin = policy_service.check_permission(context.roles, "*")

    if not is_super_admin and target_tenant_id not in await resolve_login_tenants(db, context.email, target_tenant_id):
        raise denied  # same answer for unknown, inactive or foreign tenants: no enumeration

    await bind_tenant_context(db, target_tenant_id)
    target_tenant = (await db.execute(
        select(Tenant).where(Tenant.id == target_tenant_id, Tenant.is_active == True)  # noqa: E712
    )).scalars().first()
    if not target_tenant:
        if not is_super_admin:
            raise denied
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail={"error": "Target tenant not found or inactive", "correlation_id": context.correlation_id})

    target_user = None
    if is_super_admin:
        effective_user_id, effective_mfa_enabled = context.user_id, True
        mfa_ok = context.mfa_verified  # same platform identity
    else:
        target_user = (await db.execute(
            select(User).where(User.email == context.email, User.tenant_id == target_tenant_id)
        )).scalars().first()
        if not target_user or not target_user.is_active:
            raise denied
        effective_user_id, effective_mfa_enabled = target_user.id, target_user.mfa_enabled
        mfa_ok = bool(target_user.mfa_enabled and req.mfa_code and await consume_totp(db, target_user, req.mfa_code))

    target_roles = [r[0] for r in (await db.execute(
        select(Role.name).join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == effective_user_id, UserRole.tenant_id == target_tenant_id)
    )).all()]
    if not target_roles:
        if not is_super_admin:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail={"error": "No role is assigned to you in the target tenant.",
                                        "correlation_id": context.correlation_id})
        target_roles = ["super_admin"]

    target_permissions = await policy_service.get_user_permissions_from_db(db, effective_user_id, target_tenant_id)
    family_id = str(uuid.uuid4())
    access_token, jti, exp = SecurityService.create_access_token(
        user_id=effective_user_id,
        tenant_id=target_tenant_id,
        email=context.email,
        roles=target_roles,
        permissions=target_permissions,
        mfa_verified=mfa_ok,
        family_id=family_id
    )
    refresh_token, _, _ = SecurityService.create_refresh_token(
        user_id=effective_user_id,
        tenant_id=target_tenant_id,
        family_id=family_id
    )

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="Bearer",
        expires_in=1800,
        mfa_required=False,
        user=UserSummary(
            id=effective_user_id,
            tenant_id=target_tenant_id,
            email=context.email,
            full_name=(target_user.full_name if target_user else context.email.split("@")[0]),
            roles=target_roles,
            mfa_enabled=effective_mfa_enabled,
            is_active=True
        )
    )
