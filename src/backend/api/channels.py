"""
Omnichannel Gateway Webhook & Ingestion Endpoints.
Handles WhatsApp, Email, Voice/SIP, and Web Chat inbound traffic with signature verification.
(Baseline Controls 16, 20, 21, 22, 23, 28, 59; SAI-11)
"""
import hmac
import json
import uuid
from typing import Dict, Any, Optional, Type, TypeVar
from fastapi import APIRouter, Request, Header, HTTPException, status, Depends, Query, Response
from pydantic import BaseModel, ValidationError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.core.config import settings
from src.backend.core.database import get_db_session, current_tenant_id_ctx, engine, resolve_channel_tenant
from src.backend.core.rate_limit import (
    RateLimitUnavailable, get_rate_limiter,
    WEBCHAT_MESSAGES_PER_IP, WEBCHAT_MESSAGES_PER_SESSION, WEBCHAT_SESSIONS_PER_IP, WEBCHAT_WINDOW_S,
)
from src.backend.core.webchat_tokens import (
    TOKEN_HEADER, WebChatTokenError, new_webchat_claims, sign_webchat_token, verify_webchat_token,
)
from src.backend.models.entities import Tenant, TenantChannelIntegration
from src.backend.schemas.webchat import WebChatSendRequest, WebChatSessionRequest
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
        refusal = HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Cross-tenant injection rejected: asset '{provider_asset_id}' is not registered to this tenant"
        )
        refusal.reason = "CHANNEL_TENANT_MISMATCH"  # read by refusal_audit
        raise refusal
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
# 4. PUBLIC WEB CHAT (signed visitor sessions, docs/security/WEB_CHAT_SESSIONS.md)
# -----------------------------------------------------------------------------

WEBCHAT_BODY_LIMIT = 64 * 1024
_Model = TypeVar("_Model", bound=BaseModel)


def _webchat_refused() -> HTTPException:
    """One answer for an unknown widget, an inactive one and a wrong origin: nothing to enumerate."""
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Web chat is not available for this site.")


async def _limit_webchat(scope: str, identifier: str, limit: int, tenant_id: Optional[str] = None) -> None:
    limiter = get_rate_limiter()
    try:
        count = await limiter.hit(limiter.key(scope, identifier, tenant_id), WEBCHAT_WINDOW_S)
    except RateLimitUnavailable:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="Web chat is temporarily unavailable. Try again shortly.", headers={"Retry-After": "30"})
    if count > limit:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail="Too many web chat requests. Try again later.",
                            headers={"Retry-After": str(WEBCHAT_WINDOW_S)})


def _client_address(request: Request) -> str:
    # Behind Caddy this is the real peer (docs/security/RATE_LIMIT_POLICY.md, "Client IP").
    return request.client.host if request.client else "unknown"


async def _webchat_body(request: Request, model: Type[_Model]) -> _Model:
    """Reads at most WEBCHAT_BODY_LIMIT bytes, then validates. Declared as a plain body parameter,
    FastAPI would read the whole body into memory before the rate limit and the token check."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > WEBCHAT_BODY_LIMIT:
            raise HTTPException(status_code=413, detail="Request body too large.")
    try:
        return model.model_validate_json(bytes(body))
    except ValidationError as exc:
        # Same shape as FastAPI's own 422, without echoing the visitor's input.
        raise HTTPException(status_code=422, detail=[
            {"type": e["type"], "loc": ["body", *e["loc"]], "msg": e["msg"]} for e in exc.errors(include_url=False)])


def _webchat_openapi(model: Type[BaseModel]) -> Dict[str, Any]:
    return {"requestBody": {"required": True, "content": {"application/json": {"schema": model.model_json_schema()}}}}


async def _webchat_widget_allowed(db: AsyncSession, tenant_id: str, widget_id: str, origin: str) -> bool:
    """Binds the tenant, then checks under RLS that it is active and still owns an active widget
    that lists this exact origin. Run on every message, so disabling a widget takes effect at once."""
    try:
        await activate_and_validate_tenant(db, tenant_id)
    except HTTPException:
        return False
    config_json = (await db.execute(select(TenantChannelIntegration.config_json).where(
        TenantChannelIntegration.tenant_id == tenant_id,
        TenantChannelIntegration.channel_type == "WEB_CHAT",
        TenantChannelIntegration.provider_asset_id == widget_id,
        TenantChannelIntegration.is_active.is_(True)
    ))).scalars().first()
    try:
        allowed = json.loads(config_json or "{}")["allowed_origins"]
        return origin.startswith(("https://", "http://")) and origin in [o.strip().rstrip("/").lower() for o in allowed]
    except (ValueError, KeyError, TypeError, AttributeError):
        return False  # no usable allowlist: closed


@router.post("/webchat/session", openapi_extra=_webchat_openapi(WebChatSessionRequest))
async def webchat_open_session(request: Request, response: Response, db: AsyncSession = Depends(get_db_session)):
    """
    Issues a short-lived signed session token to a page that embeds a registered widget. The tenant
    comes from the widget registration. Sending a still valid token renews that same session.
    """
    await _limit_webchat("webchat-session-ip", _client_address(request), WEBCHAT_SESSIONS_PER_IP)
    widget_id = (await _webchat_body(request, WebChatSessionRequest)).widget_id
    origin = request.headers.get("origin") or ""

    owner = await resolve_channel_tenant(db, "WEB_CHAT", widget_id)
    if owner is None or not await _webchat_widget_allowed(db, owner[0], widget_id, origin):
        raise _webchat_refused()
    try:
        current = verify_webchat_token(request.headers.get(TOKEN_HEADER))
    except WebChatTokenError:
        current = None
    claims = new_webchat_claims(owner[0], widget_id, origin, renew=current)
    response.headers["Cache-Control"] = "no-store"
    return {"session_token": sign_webchat_token(claims), "session_id": claims.session_id, "expires_at": claims.expires_at}


@router.post("/webchat/send", openapi_extra=_webchat_openapi(WebChatSendRequest))
async def webchat_send_message(request: Request, db: AsyncSession = Depends(get_db_session)):
    """
    Accepts one visitor message. Tenant and session come only from the verified X-WebChat-Session-Token.
    (Baseline Controls 16, 21, 28, 34, 41)
    """
    await _limit_webchat("webchat-send-ip", _client_address(request), WEBCHAT_MESSAGES_PER_IP)
    try:
        claims = verify_webchat_token(request.headers.get(TOKEN_HEADER))
    except WebChatTokenError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))
    if request.headers.get("origin") != claims.origin:
        raise _webchat_refused()
    await _limit_webchat("webchat-send-session", claims.session_id, WEBCHAT_MESSAGES_PER_SESSION, claims.tenant_id)
    message = await _webchat_body(request, WebChatSendRequest)
    if not await _webchat_widget_allowed(db, claims.tenant_id, claims.widget_id, claims.origin):
        raise _webchat_refused()

    # Scoped to the session, so one visitor cannot use up another visitor's message ID.
    provider_event_id = f"web_{claims.session_id}_{message.message_id or uuid.uuid4().hex}"
    payload = {**message.model_dump(exclude_none=True), "message_id": provider_event_id,
               "session_id": claims.session_id, "widget_id": claims.widget_id, "origin": claims.origin}

    raw_event = await ConversationService.ingest_raw_event(
        session=db,
        tenant_id=claims.tenant_id,
        channel_type="WEB_CHAT",
        provider_event_id=provider_event_id,
        payload_dict=payload,
        signature_verified=True
    )
    if raw_event.processing_status == "DUPLICATE":
        return {"status": "duplicate_ignored", "provider_event_id": provider_event_id}

    normalized_events = webchat_adapter.parse_inbound_event(headers={}, payload=payload, tenant_id=claims.tenant_id)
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
