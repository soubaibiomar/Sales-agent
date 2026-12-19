"""C12 client for the isolated commercial MLOps API (:8092) /commercial/* routes.

* The tenant id comes only from the verified RS256 SecurityContext; its key is derived server-side
  (HMAC-SHA256 of COMMERCIAL_ML_TENANT_KEY_SECRET) and never accepted from a client.
* Commercial routes refuse the frozen academic port :8090 in every environment (also in development).
* Fail closed: no URL or no secret -> 503; service down (connection refused / connect timeout) -> 503; other transport error -> 502;
  timeout -> 504. Never a guessed value.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
from typing import Any, Dict, Optional

import httpx
from fastapi import HTTPException, status

from src.backend.core.config import settings

logger = logging.getLogger("SalesAI.CommercialML")
KEY_CONTEXT = "selia-commercial-ml:v1:"   # must match services/commercial-mlops/selia_commercial_ml/auth.py


def derive_tenant_key(secret: str, tenant_id: str) -> str:
    return hmac.new(secret.encode("utf-8"), (KEY_CONTEXT + tenant_id).encode("utf-8"), hashlib.sha256).hexdigest()


def is_configured() -> bool:
    return bool((settings.commercial_ml_tenant_key_secret or "").strip() and (settings.mlops_service_url or "").strip())


def _base_url() -> str:
    base = (settings.mlops_service_url or "").strip().rstrip("/")
    if not base:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Commercial MLOps service URL is not configured.")
    if ":8090" in base:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "Commercial ML routes never target the frozen academic port :8090; use the commercial stack (:8092).")
    return base


async def _send(method: str, url: str, *, payload: Optional[Dict[str, Any]], params: Optional[Dict[str, Any]],
                headers: Dict[str, str], timeout: float) -> httpx.Response:
    async with httpx.AsyncClient(timeout=timeout) as client:
        return await client.request(method, url, json=payload, params=params, headers=headers)


async def call(method: str, path: str, tenant_id: str, *, payload: Optional[Dict[str, Any]] = None,
               params: Optional[Dict[str, Any]] = None, admin: bool = False, timeout: Optional[float] = None,
               passthrough_404: bool = False) -> Dict[str, Any]:
    secret = (settings.commercial_ml_tenant_key_secret or "").strip()
    if not secret:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Commercial ML tenant credentials are not configured (fail-closed).")
    headers = {"X-Selia-Tenant-ID": tenant_id, "X-API-Key": derive_tenant_key(secret, tenant_id), "Accept": "application/json"}
    if admin:
        key = (settings.mlops_admin_api_key or "").strip()
        if not key:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Commercial ML admin key is not configured (fail-closed).")
        headers["X-Admin-Key"] = key
    url = _base_url() + path
    try:
        resp = await _send(method, url, payload=payload, params=params, headers=headers,
                           timeout=timeout or settings.mlops_request_timeout_seconds)
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        logger.warning("commercial ML down on %s %s", method, path)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Commercial MLOps service is down (fail-closed).") from exc
    except httpx.TimeoutException as exc:
        logger.warning("commercial ML timeout on %s %s", method, path)
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, "Commercial MLOps service timed out.") from exc
    except httpx.HTTPError as exc:
        logger.warning("commercial ML unreachable on %s %s: %s", method, path, type(exc).__name__)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Commercial MLOps service is unreachable.") from exc
    if resp.status_code == 404 and passthrough_404:
        return {"_not_found": True, "detail": _detail(resp)}
    if resp.status_code >= 400:
        raise HTTPException(resp.status_code, _detail(resp))
    return resp.json()


def _detail(resp: httpx.Response) -> Any:
    try:
        return resp.json().get("detail", f"Upstream commercial ML returned HTTP {resp.status_code}")
    except Exception:  # noqa: BLE001
        return f"Upstream commercial ML returned HTTP {resp.status_code}"
