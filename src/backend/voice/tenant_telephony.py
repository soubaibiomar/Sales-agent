"""
Multi-Tenant Commercial Telephony Configuration, Routing & Asterisk AMI Client
(Phase C05 Tasks 01, 04 & Phase C07 Task 11).

Provides:
1. Authoritative destination-extension / trunk -> tenant configuration routing
   (never trusts caller ID or arbitrary client headers for tenant identity).
2. Per-tenant telephony policy: SIP extensions, supported languages, business hours,
   concurrent call quotas, human escalation destination, recording consent policy,
   and retention days (capped <= 90 days per Law 09-08 / GDPR).
3. Loopback-only authenticated Asterisk Manager Interface (AMI) client for:
   - Genuine local outbound SIP call origination (`Originate`)
   - Genuine live channel transfer (`Redirect`) to a human-agent SIP endpoint
   - Clean call hangup (`Hangup`)
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional, Set, Tuple

logger = logging.getLogger("SalesAI.TenantTelephony")


@dataclass(frozen=True)
class TenantTelephonyProfile:
    tenant_id: str
    company_name: str
    inbound_extensions: Tuple[str, ...]
    outbound_trunk: str = "PJSIP"
    assigned_agent_role: str = "customer_voice_agent"
    supported_languages: Tuple[str, ...] = ("fr-FR", "en-US", "ar-MA")
    business_hours_utc: Tuple[int, int] = (8, 19)  # 08:00–19:00 UTC
    human_escalation_ext: str = "2000"
    max_concurrent_calls: int = 5
    recording_enabled: bool = False
    recording_retention_days: int = 90
    allow_outbound_calls: bool = True

    def is_within_business_hours(self, now_utc: Optional[datetime] = None) -> bool:
        dt = now_utc or datetime.now(timezone.utc)
        start_h, end_h = self.business_hours_utc
        return start_h <= dt.hour < end_h


class TenantTelephonyRouter:
    """
    Authoritative registry mapping SIP destination extensions / AudioSocket ports
    to tenant telephony profiles and enforcing per-tenant concurrent call admission.
    """

    def __init__(self, profiles: Optional[List[TenantTelephonyProfile]] = None):
        self._by_tenant: Dict[str, TenantTelephonyProfile] = {}
        self._by_extension: Dict[str, str] = {}
        self._active_calls: Dict[str, Set[str]] = {}
        for p in (profiles or []):
            self.register(p)

    def register(self, profile: TenantTelephonyProfile) -> None:
        if profile.recording_retention_days > 90:
            raise ValueError("Audio recording retention cannot exceed 90 days (Law 09-08 / GDPR).")
        self._by_tenant[profile.tenant_id] = profile
        for ext in profile.inbound_extensions:
            self._by_extension[ext] = profile.tenant_id

    def resolve_extension(self, extension: str) -> Optional[TenantTelephonyProfile]:
        tid = self._by_extension.get(extension)
        return self._by_tenant.get(tid) if tid else None

    def get_tenant(self, tenant_id: str) -> Optional[TenantTelephonyProfile]:
        return self._by_tenant.get(tenant_id)

    def admit_call(self, tenant_id: str, call_uuid: str) -> Tuple[bool, str]:
        prof = self._by_tenant.get(tenant_id)
        if not prof:
            return False, "UNKNOWN_TENANT"
        active = self._active_calls.setdefault(tenant_id, set())
        if call_uuid not in active and len(active) >= prof.max_concurrent_calls:
            return False, "CONCURRENT_CALL_QUOTA_EXCEEDED"
        active.add(call_uuid)
        return True, "ADMITTED"

    def release_call(self, tenant_id: str, call_uuid: str) -> None:
        active = self._active_calls.get(tenant_id)
        if active:
            active.discard(call_uuid)

    def active_call_count(self, tenant_id: str) -> int:
        return len(self._active_calls.get(tenant_id, set()))


class DistributedCallAdmission:
    """
    Redis-backed distributed concurrent-call admission control (Task A4 / Phase C07).
    Shares tenant call quotas atomically across multiple API / AudioSocket workers,
    uses bounded TTL leases so crashed workers auto-release slots, and tracks held
    call_uuids locally so duplicate release calls cannot free another call's slot.
    """

    def __init__(self, limiter=None, *, lease_ttl_s: int = 1800):
        from src.backend.core.rate_limit import get_rate_limiter
        self._limiter = limiter or get_rate_limiter()
        self.lease_ttl_s = max(5, int(lease_ttl_s))
        self._held: Set[Tuple[str, str]] = set()

    async def acquire(self, tenant_id: str, call_uuid: str, max_concurrent: int) -> Tuple[bool, str]:
        if (tenant_id, call_uuid) in self._held:
            return True, "ALREADY_ADMITTED"
        key = self._limiter.key("sip-concurrent", tenant_id, tenant_id)
        ok = await self._limiter.acquire_slot(key, max_concurrent=max_concurrent, ttl_s=self.lease_ttl_s)
        if not ok:
            return False, "CONCURRENT_CALL_QUOTA_EXCEEDED"
        self._held.add((tenant_id, call_uuid))
        return True, "ADMITTED"

    async def release(self, tenant_id: str, call_uuid: str) -> bool:
        if (tenant_id, call_uuid) not in self._held:
            return False  # duplicate release protection: never decrement another call's slot
        self._held.discard((tenant_id, call_uuid))
        key = self._limiter.key("sip-concurrent", tenant_id, tenant_id)
        await self._limiter.release_slot(key)
        return True

    async def renew_lease(self, tenant_id: str, call_uuid: str) -> bool:
        """Refreshes the Redis TTL lease for an active call so long calls never expire prematurely."""
        if (tenant_id, call_uuid) not in self._held:
            return False
        key = self._limiter.key("sip-concurrent", tenant_id, tenant_id)
        getter = getattr(self._limiter, "_redis", None)
        redis_client = getter() if callable(getter) else getter
        if redis_client is not None:
            try:
                await redis_client.expire(key, self.lease_ttl_s)
                return True
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to renew Redis call lease for %s/%s: %s", tenant_id, call_uuid, exc)
                return False
        return True


async def resolve_telephony_destination_from_db(
    destination: str,
    session_factory=None,
) -> Optional[Dict[str, object]]:
    """
    Authoritative PostgreSQL lookup using SECURITY DEFINER `resolve_telephony_destination(TEXT)`
    (Migration 024). Returns tenant_id, endpoint_name, assigned_agent_role, max_concurrent_calls,
    human_escalation_ext, recording_enabled, recording_retention_days, config_version
    and, with migration 026, the tenant's DTMF language-IVR settings.
    """
    from sqlalchemy import text
    from src.backend.core.database import AsyncSessionLocal

    factory = session_factory or AsyncSessionLocal
    async with factory() as db:
        res = await db.execute(
            text(
                # `*`: the 024 columns, plus the IVR settings once migration 026 is applied
                # (ivr_enabled, ivr_language_map, ivr_default_language, ivr_timeout_ms).
                "SELECT * FROM resolve_telephony_destination(:dest)"
            ),
            {"dest": destination},
        )
        row = res.mappings().first()
        return dict(row) if row else None


class AsteriskAMIClient:
    """
    Minimal async Asterisk Manager Interface (AMI) client (loopback-only) for
    genuine local outbound SIP origination and live human-agent channel transfer.
    """

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 5038,
        username: str = "selia_ami",
        secret: str = "",
        timeout_s: float = 10.0,
    ):
        self.host = host
        self.port = port
        self.username = username
        self.secret = secret
        self.timeout_s = timeout_s

    async def _send_action(self, action_lines: List[str]) -> str:
        if not self.secret:
            raise RuntimeError("AMI secret is not configured (fail-closed).")
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port), timeout=self.timeout_s
        )
        try:
            # Read AMI banner
            await asyncio.wait_for(reader.readline(), timeout=self.timeout_s)
            login_pkt = (
                "Action: Login\r\n"
                f"Username: {self.username}\r\n"
                f"Secret: {self.secret}\r\n"
                "Events: off\r\n\r\n"
            ).encode("utf-8")
            writer.write(login_pkt)
            await writer.drain()
            login_resp = await self._read_packet(reader)
            if "Response: Success" not in login_resp:
                raise PermissionError(f"AMI login failed: {login_resp.strip()}")

            cmd_pkt = ("\r\n".join(action_lines) + "\r\n\r\n").encode("utf-8")
            writer.write(cmd_pkt)
            await writer.drain()
            action_resp = await self._read_packet(reader)

            writer.write(b"Action: Logoff\r\n\r\n")
            await writer.drain()
            return action_resp
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass

    async def _read_packet(self, reader: asyncio.StreamReader) -> str:
        lines: List[str] = []
        while True:
            raw = await asyncio.wait_for(reader.readline(), timeout=self.timeout_s)
            if not raw:
                break
            line = raw.decode("utf-8", errors="ignore")
            lines.append(line)
            if line in ("\r\n", "\n"):
                break
        return "".join(lines)

    async def originate_local_call(
        self,
        *,
        endpoint: str,
        context: str = "selia-inbound",
        exten: str = "7000",
        caller_id: str = "Selia AI <7000>",
        timeout_ms: int = 15000,
    ) -> Dict[str, object]:
        """Originates a genuine local SIP call (e.g. PJSIP/1002 -> selia-inbound/7000)."""
        if not endpoint.startswith("PJSIP/10"):
            raise ValueError("Outbound origination is restricted to authorized local PJSIP/10xx endpoints.")
        resp = await self._send_action(
            [
                "Action: Originate",
                f"Channel: {endpoint}",
                f"Context: {context}",
                f"Exten: {exten}",
                "Priority: 1",
                f"CallerID: {caller_id}",
                f"Timeout: {timeout_ms}",
                "Async: true",
            ]
        )
        return {
            "accepted": "Response: Success" in resp,
            "raw_response": resp.strip(),
            "endpoint": endpoint,
            "target_exten": exten,
        }

    async def redirect_channel_to_human(
        self,
        *,
        channel: str,
        human_exten: str = "2000",
        context: str = "selia-transfer",
    ) -> Dict[str, object]:
        """Transfers a live Asterisk channel to a dedicated human-agent SIP endpoint."""
        resp = await self._send_action(
            [
                "Action: Redirect",
                f"Channel: {channel}",
                f"Context: {context}",
                f"Exten: {human_exten}",
                "Priority: 1",
            ]
        )
        return {
            "transferred": "Response: Success" in resp,
            "raw_response": resp.strip(),
            "channel": channel,
            "human_exten": human_exten,
        }
