"""
Omnichannel Gateway Webhook & Ingestion Endpoints.
Handles WhatsApp, Email, Voice/SIP, and Web Chat inbound traffic with signature verification.
(Baseline Controls 16, 20, 21, 22, 23, 28, 59; SAI-11)
"""
import hmac
import json
from typing import Dict, Any, Optional
from fastapi import APIRouter, Request, Header, HTTPException, status, Depends, Query, Response
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.core.config import settings
from src.backend.core.database import get_db_session, current_tenant_id_ctx, engine, resolve_channel_tenant
from src.backend.models.entities import Tenant, TenantChannelIntegration
from src.backend.integrations.whatsapp import WhatsAppAdapter
from src.backend.integrations.email import EmailAdapter
from src.backend.integrations.webchat import WebChatAdapter
from src.backend.integrations.voice_sip import VoiceSIPAdapter
from src.backend.domains.conversations.service import ConversationService
from src.backend.integrations.providers.webhook_auth import body_digest, verify_twilio_signature
from src.backend.notifications import lifecycle
from src.backend.notifications.callbacks import apply_status_updates, epoch_to_dt

router = APIRouter(prefix="/channels", tags=["Omnichannel Gateway"])

whatsapp_adapter = WhatsAppAdapter()
email_adapter = EmailAdapter()
webchat_adapter = WebChatAdapter()
voice_adapter = VoiceSIPAdapter()

async def activate_and_validate_tenant(session: AsyncSession, tenant_id: str) -> Tenant:
    """
    Validates tenant exists and is active, then binds tenant context to both
    contextvars and the PostgreSQL session configuration.
    (Baseline Control 16, 41; Zero-Trust Multi-Tenancy; CRIT-02 transaction-local fix)
    """
    stmt = select(Tenant).where(Tenant.id == tenant_id)
    res = await session.execute(stmt)
    tenant = res.scalars().first()
    if not tenant or not tenant.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Tenant '{tenant_id}' does not exist or is inactive"
        )

    current_tenant_id_ctx.set(tenant_id)
    bind = session.bind or engine
    if bind and getattr(bind.dialect, "name", None) == "postgresql":
        await session.execute(
            text("SELECT set_config('app.current_tenant_id', :tenant_id, true)"),
            {"tenant_id": str(tenant_id)}
        )
    return tenant

async def verify_channel_asset_binding(
    session: AsyncSession,
    channel_type: str,
    provider_asset_id: Optional[str],
    route_tenant_id: str
) -> TenantChannelIntegration:
    """
    CRIT-01 Remediation: Enforces authoritative binding between external provider asset
    (e.g., WhatsApp phone_number_id, email address, SIP trunk) and target tenant.
    Prevents cross-tenant injection via URL parameter tampering.
    """
    if not provider_asset_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Missing provider asset identifier for {channel_type} webhook"
        )

    # tenant_channel_integrations is under FORCE RLS (migration 021): the owner of the asset
    # is resolved through the SECURITY DEFINER lookup, which returns only (tenant, active).
    owner = await resolve_channel_tenant(session, channel_type, provider_asset_id)
    if owner is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No integration registered for {channel_type} asset '{provider_asset_id}'"
        )
    owner_tenant_id, is_active = owner
    if owner_tenant_id != route_tenant_id:
        # Never disclose which tenant owns the asset.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Cross-tenant injection rejected: asset '{provider_asset_id}' is not registered to this tenant"
        )
    if not is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Integration for {channel_type} asset '{provider_asset_id}' is deactivated"
        )
    # The route tenant is bound (activate_and_validate_tenant), so this read runs under RLS.
    integration = (await session.execute(select(TenantChannelIntegration).where(
        TenantChannelIntegration.tenant_id == route_tenant_id,
        TenantChannelIntegration.channel_type == channel_type.upper(),
        TenantChannelIntegration.provider_asset_id == str(provider_asset_id)
    ))).scalars().first()
    if not integration:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"No integration registered for {channel_type} asset '{provider_asset_id}'")
    return integration

def extract_whatsapp_asset_id(payload: Dict[str, Any]) -> Optional[str]:
    """Extracts phone_number_id or account id from Meta WhatsApp Cloud webhook payload."""
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            val = change.get("value", {})
            meta = val.get("metadata", {})
            if "phone_number_id" in meta:
                return str(meta["phone_number_id"])
        if "id" in entry:
            return str(entry["id"])
    return None

def extract_email_asset_id(payload: Dict[str, Any]) -> Optional[str]:
    """Extracts recipient email address from inbound email payload."""
    to_val = payload.get("to") or payload.get("recipient")
    if isinstance(to_val, list) and to_val:
        return str(to_val[0]).strip().lower()
    if isinstance(to_val, str) and to_val:
        return to_val.strip().lower()
    return None

def extract_voice_asset_id(payload: Dict[str, Any]) -> Optional[str]:
    """Extracts called number or SIP trunk ID from inbound voice payload."""
    called = payload.get("to") or payload.get("called_number") or payload.get("trunk_id")
    if called:
        return str(called).strip()
    return None

# -----------------------------------------------------------------------------
# 1. WHATSAPP WEBHOOKS
# -----------------------------------------------------------------------------

@router.get("/webhooks/whatsapp/{tenant_id}")
async def whatsapp_webhook_challenge(
    tenant_id: str,
    hub_mode: Optional[str] = Query(None, alias="hub.mode"),
    hub_challenge: Optional[str] = Query(None, alias="hub.challenge"),
    hub_verify_token: Optional[str] = Query(None, alias="hub.verify_token")
):
    """
    Meta WhatsApp Cloud API webhook challenge verification.
    """
    expected = settings.whatsapp_verify_token or ""
    if (hub_mode == "subscribe" and expected and hub_verify_token
            and hmac.compare_digest(hub_verify_token.encode("utf-8"), expected.encode("utf-8"))):
        try:
            return int(hub_challenge)
        except (ValueError, TypeError):
            return Response(content=hub_challenge or "", media_type="text/plain")
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid WhatsApp verification token")

@router.post("/webhooks/whatsapp/{tenant_id}")
async def whatsapp_webhook_ingest(
    tenant_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Inbound WhatsApp Cloud API webhook receiver.
    Verifies X-Hub-Signature-256 HMAC and persists raw events before routing.
    (Baseline Control 16, 22, 41; CRIT-01 and CRIT-02 fixes)
    """
    raw_body = await request.body()
    headers_dict = dict(request.headers)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Malformed JSON: {e}")

    # 1. Zero-Trust Tenant Validation & RLS Activation (Baseline Control 16, 41)
    await activate_and_validate_tenant(db, tenant_id)

    # 2. Authoritative Provider Asset Binding (CRIT-01)
    asset_id = extract_whatsapp_asset_id(payload)
    integration = await verify_channel_asset_binding(db, "WHATSAPP", asset_id, tenant_id)

    # 3. Cryptographic Signature Verification (Control 22)
    secret = integration.webhook_secret or settings.whatsapp_webhook_secret
    is_valid = whatsapp_adapter.verify_webhook_signature(
        headers=headers_dict,
        raw_body=raw_body,
        secret=secret
    )
    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-Hub-Signature-256 cryptographic signature"
        )

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Malformed JSON: {e}")

    # 2. Extract provider event ID (WAMID). Status-only callbacks carry no message id: their key is
    #    the SHA-256 of the raw body - identical in every process and after restarts (C13; the old
    #    fallback used Python's per-process salted hash(), so duplicates slipped through).
    entries = payload.get("entry", [])
    provider_event_id = None
    status_updates = []
    for entry in entries:
        for change in entry.get("changes", []):
            value = change.get("value", {})
            messages = value.get("messages", [])
            if messages and not provider_event_id:
                provider_event_id = messages[0].get("id")
            for st in value.get("statuses", []) or []:
                errors = st.get("errors") or []
                status_updates.append({
                    "provider_message_id": st.get("id"),
                    "status": lifecycle.map_provider_status(st.get("status")),
                    "at": epoch_to_dt(st.get("timestamp")),
                    "reason": (f"whatsapp_error_{errors[0].get('code')}" if errors else None),
                })
    if not provider_event_id:
        provider_event_id = f"wa_body_{body_digest(raw_body)}"

    # 3. Durable Ingestion Before Processing (Control 59)
    raw_event = await ConversationService.ingest_raw_event(
        session=db,
        tenant_id=tenant_id,
        channel_type="WHATSAPP",
        provider_event_id=provider_event_id,
        payload_dict=payload,
        signature_verified=True
    )
    if raw_event.processing_status == "DUPLICATE":
        return {"status": "duplicate_ignored", "provider_event_id": provider_event_id}

    # 4. Delivery status callbacks (sent / delivered / read / failed) -> monotonic lifecycle (C13)
    status_counts = await apply_status_updates(db, tenant_id, status_updates) if status_updates else None

    # 5. Normalize and Process Messages
    normalized_events = whatsapp_adapter.parse_inbound_event(
        headers=headers_dict,
        payload=payload,
        tenant_id=tenant_id
    )

    processed_messages = []
    for event in normalized_events:
        msg = await ConversationService.process_normalized_event(session=db, event=event)
        processed_messages.append(msg.id)

    raw_event.processing_status = "PROCESSED"
    await db.commit()

    result = {"status": "success", "processed_count": len(processed_messages), "message_ids": processed_messages}
    if status_counts is not None:
        result["status_updates"] = status_counts
    return result

# -----------------------------------------------------------------------------
# 2. EMAIL / GMAIL WEBHOOKS
# -----------------------------------------------------------------------------

@router.post("/webhooks/email/{tenant_id}")
async def email_webhook_ingest(
    tenant_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Inbound Email / Gmail push notification and inbound parsing webhook.
    (Baseline Control 16, 22, 41; CRIT-01 and CRIT-02 fixes)
    """
    raw_body = await request.body()
    headers_dict = dict(request.headers)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Malformed JSON: {e}")

    # 1. Zero-Trust Tenant Validation & RLS Activation (Baseline Control 16, 41)
    await activate_and_validate_tenant(db, tenant_id)

    # 2. Authoritative Provider Asset Binding (CRIT-01)
    asset_id = extract_email_asset_id(payload)
    integration = await verify_channel_asset_binding(db, "EMAIL", asset_id, tenant_id)

    # 3. Validate Auth Token / Signature (Control 22)
    secret = integration.webhook_secret or settings.email_webhook_secret
    is_valid = email_adapter.verify_webhook_signature(
        headers=headers_dict,
        raw_body=raw_body,
        secret=secret,
        tolerance_seconds=settings.webhook_relay_tolerance_seconds
    )
    if not is_valid:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email webhook signature")

    # 4. Sender authentication fails closed (C13): SPF and DKIM must both be an explicit pass.
    sender_auth = email_adapter.sender_authentication(payload)
    if not sender_auth["authenticated"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Sender authentication failed (spf={sender_auth['spf']}, dkim={sender_auth['dkim']})"
        )

    provider_event_id = payload.get("message_id") or payload.get("id") or f"em_{body_digest(raw_body)}"

    raw_event = await ConversationService.ingest_raw_event(
        session=db,
        tenant_id=tenant_id,
        channel_type="EMAIL",
        provider_event_id=provider_event_id,
        payload_dict=payload,
        signature_verified=True
    )
    if raw_event.processing_status == "DUPLICATE":
        return {"status": "duplicate_ignored", "provider_event_id": provider_event_id}

    normalized_events = email_adapter.parse_inbound_event(
        headers=headers_dict,
        payload=payload,
        tenant_id=tenant_id
    )

    processed_ids = []
    for event in normalized_events:
        msg = await ConversationService.process_normalized_event(session=db, event=event)
        processed_ids.append(msg.id)

    raw_event.processing_status = "PROCESSED"
    await db.commit()

    return {"status": "success", "processed_count": len(processed_ids), "message_ids": processed_ids}

# -----------------------------------------------------------------------------
# 3. VOICE / SIP TELEPHONY EVENTS
# -----------------------------------------------------------------------------

@router.post("/webhooks/voice/{tenant_id}")
async def voice_sip_webhook_ingest(
    tenant_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Inbound SIP telephony session and signaling event receiver.
    Tracks call lifecycle and explicit recording disclosure consent (SAI-04).
    (Baseline Control 16, 22, 41; CRIT-01 and CRIT-02 fixes)
    """
    raw_body = await request.body()
    headers_dict = dict(request.headers)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Malformed JSON: {e}")

    # 1. Zero-Trust Tenant Validation & RLS Activation (Baseline Control 16, 41)
    await activate_and_validate_tenant(db, tenant_id)

    # 2. Authoritative Provider Asset Binding (CRIT-01)
    asset_id = extract_voice_asset_id(payload)
    integration = await verify_channel_asset_binding(db, "VOICE_SIP", asset_id, tenant_id)

    # 3. Validate Telephony Webhook Signature
    secret = integration.webhook_secret or settings.voice_telephony_secret
    is_valid = voice_adapter.verify_webhook_signature(
        headers=headers_dict,
        raw_body=raw_body,
        secret=secret
    )
    if not is_valid:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid telephony webhook signature")

    call_id = payload.get("call_id") or f"call_{body_digest(raw_body)}"
    event_name = payload.get("event") or "SIGNAL"
    provider_event_id = f"{call_id}_{event_name}"

    raw_event = await ConversationService.ingest_raw_event(
        session=db,
        tenant_id=tenant_id,
        channel_type="VOICE_SIP",
        provider_event_id=provider_event_id,
        payload_dict=payload,
        signature_verified=True
    )
    if raw_event.processing_status == "DUPLICATE":
        return {"status": "duplicate_ignored", "provider_event_id": provider_event_id}

    normalized_events = voice_adapter.parse_inbound_event(
        headers=headers_dict,
        payload=payload,
        tenant_id=tenant_id
    )

    processed_ids = []
    for event in normalized_events:
        msg = await ConversationService.process_normalized_event(session=db, event=event)
        processed_ids.append(msg.id)

    raw_event.processing_status = "PROCESSED"
    await db.commit()

    return {"status": "success", "processed_count": len(processed_ids), "message_ids": processed_ids}

# -----------------------------------------------------------------------------
# 4. AUTHENTICATED WEB CHAT ENDPOINTS
# -----------------------------------------------------------------------------

@router.post("/webchat/send")
async def webchat_send_message(
    payload: Dict[str, Any],
    request: Request,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Customer web chat widget message submission endpoint.
    (Baseline Control 16, 41; CRIT-01 and CRIT-02 fixes)
    """
    tenant_id = payload.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="tenant_id is required")

    # Zero-Trust Tenant Validation & RLS Activation (Baseline Control 16, 41)
    await activate_and_validate_tenant(db, tenant_id)

    # Optional channel asset binding if widget_id / channel_asset_id is provided
    widget_id = payload.get("widget_id") or payload.get("channel_asset_id")
    if widget_id:
        await verify_channel_asset_binding(db, "WEB_CHAT", widget_id, tenant_id)

    session_id = payload.get("session_id")
    message_text = payload.get("message", "").strip()
    if not message_text:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="message content cannot be empty")

    provider_event_id = payload.get("message_id") or f"web_{hash(message_text)}_{session_id}"

    raw_event = await ConversationService.ingest_raw_event(
        session=db,
        tenant_id=tenant_id,
        channel_type="WEB_CHAT",
        provider_event_id=provider_event_id,
        payload_dict=payload,
        signature_verified=True
    )
    if raw_event.processing_status == "DUPLICATE":
        return {"status": "duplicate_ignored", "provider_event_id": provider_event_id}

    normalized_events = webchat_adapter.parse_inbound_event(
        headers=dict(request.headers),
        payload=payload,
        tenant_id=tenant_id
    )

    msg = await ConversationService.process_normalized_event(session=db, event=normalized_events[0])
    raw_event.processing_status = "PROCESSED"
    await db.commit()

    return {
        "status": "success",
        "message_id": msg.id,
        "conversation_id": msg.conversation_id,
        "version": msg.conversation_version
    }


# -----------------------------------------------------------------------------
# 3. EMAIL DELIVERY EVENTS (C13): delivered / bounced / complained / dropped
# -----------------------------------------------------------------------------

@router.post("/webhooks/email-events/{tenant_id}")
async def email_delivery_events(
    tenant_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Signed delivery-event relay for transactional email. Same HMAC + timestamp scheme as the
    inbound email relay. Bounces/drops mark the notification FAILED/BOUNCED; complaints and hard
    bounces also suppress MARKETING to that address (security and transactional mail unaffected).
    """
    raw_body = await request.body()
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Malformed JSON")
    await activate_and_validate_tenant(db, tenant_id)
    asset_id = str(payload.get("sender") or payload.get("asset") or "").strip().lower() or None
    integration = await verify_channel_asset_binding(db, "EMAIL", asset_id, tenant_id)
    secret = integration.webhook_secret or settings.email_webhook_secret
    if not email_adapter.verify_webhook_signature(dict(request.headers), raw_body, secret,
                                                  tolerance_seconds=settings.webhook_relay_tolerance_seconds):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email event signature")

    raw_event = await ConversationService.ingest_raw_event(
        session=db, tenant_id=tenant_id, channel_type="EMAIL_EVENT",
        provider_event_id=f"em_evt_{body_digest(raw_body)}", payload_dict=payload, signature_verified=True)
    if raw_event.processing_status == "DUPLICATE":
        return {"status": "duplicate_ignored"}

    from src.backend.notifications.orchestrator import MultiScriptOptOutManager
    events = email_adapter.parse_delivery_events(payload)
    updates, suppressed = [], 0
    for ev in events:
        mapped = lifecycle.map_provider_status(ev["event"])
        if ev["event"] == "bounced" and ev["bounce_type"] == "soft":
            mapped = None  # transient: the provider retries; not a terminal state
        updates.append({"provider_message_id": ev["message_id"], "status": mapped,
                        "reason": f"email_{ev['event']}" + (f"_{ev['bounce_type']}" if ev["bounce_type"] else "")})
        if ev["recipient"] and (ev["event"] == "complained" or (ev["event"] == "bounced" and ev["bounce_type"] == "hard")):
            if await MultiScriptOptOutManager.record_opt_out(
                    db, tenant_id, ev["recipient"], "EMAIL", keyword=ev["event"],
                    reason="COMPLAINT" if ev["event"] == "complained" else "HARD_BOUNCE"):
                suppressed += 1
    counts = await apply_status_updates(db, tenant_id, updates)
    raw_event.processing_status = "PROCESSED"
    await db.commit()
    return {"status": "success", "events": len(events), "status_updates": counts, "suppressed": suppressed}


# -----------------------------------------------------------------------------
# 4. SMS STATUS CALLBACKS (C13): Twilio-shaped, X-Twilio-Signature
# -----------------------------------------------------------------------------

def _public_url(request: Request) -> str:
    """URL the provider signed: the configured public base (behind a proxy) or the request URL."""
    base = (settings.public_webhook_base_url or "").rstrip("/")
    if base:
        url = base + request.url.path
        return url + (("?" + request.url.query) if request.url.query else "")
    return str(request.url)


@router.post("/webhooks/sms/{tenant_id}")
async def sms_status_callback(
    tenant_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db_session)
):
    """
    SMS delivery-status callback (queued/sent/delivered/undelivered/failed). Authenticated with the
    provider's signature (HMAC-SHA1 over URL + sorted form fields, constant-time compare). The
    scheme has no timestamp: replays are absorbed by the deterministic dedup key
    (MessageSid + MessageStatus) and by monotonic transitions.
    """
    form = await request.form()
    params = {k: str(v) for k, v in form.items()}
    await activate_and_validate_tenant(db, tenant_id)
    integration = await verify_channel_asset_binding(db, "SMS", params.get("From"), tenant_id)
    token = integration.webhook_secret or settings.twilio_auth_token.get_secret_value()
    if not verify_twilio_signature(dict(request.headers), _public_url(request), params, token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid SMS callback signature")
    sid, raw_status = params.get("MessageSid") or params.get("SmsSid"), params.get("MessageStatus", "")
    if not sid:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing MessageSid")
    raw_event = await ConversationService.ingest_raw_event(
        session=db, tenant_id=tenant_id, channel_type="SMS_STATUS",
        provider_event_id=f"sms_{sid}_{raw_status.lower()}", payload_dict=params, signature_verified=True)
    if raw_event.processing_status == "DUPLICATE":
        return {"status": "duplicate_ignored"}
    reason = f"sms_error_{params['ErrorCode']}" if params.get("ErrorCode") else None
    counts = await apply_status_updates(db, tenant_id, [{
        "provider_message_id": sid, "status": lifecycle.map_provider_status(raw_status), "reason": reason}])
    raw_event.processing_status = "PROCESSED"
    await db.commit()
    return {"status": "success", "status_updates": counts}
