"""Tenant credentials for the commercial routes.

Each Selia tenant gets its own key, derived server-side as HMAC-SHA256(secret, "selia-commercial-ml:v1:<tenant>").
The caller sends the tenant id and its derived key; a key derived for tenant A never verifies for tenant B, so a
request can only reach the models registered under the tenant it is bound to. Academic keys are not derived from
this secret and are rejected (401). No static per-tenant key map is needed when tenants are added.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re

TENANT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
KEY_CONTEXT = "selia-commercial-ml:v1:"


def derive_tenant_key(secret: str, tenant_id: str) -> str:
    return hmac.new(secret.encode("utf-8"), (KEY_CONTEXT + tenant_id).encode("utf-8"), hashlib.sha256).hexdigest()


def tenant_key_secret() -> str:
    return os.getenv("COMM_ML_TENANT_KEY_SECRET", "").strip()


def admin_key() -> str:
    return os.getenv("MLOPS_ADMIN_API_KEY", "").strip()


def verify_tenant(secret: str, tenant_id: str | None, api_key: str | None) -> str | None:
    """Returns the tenant id when the key was derived for exactly that tenant, else None."""
    if not secret or not tenant_id or not api_key or not TENANT_ID_RE.match(tenant_id):
        return None
    return tenant_id if hmac.compare_digest(derive_tenant_key(secret, tenant_id), api_key) else None
