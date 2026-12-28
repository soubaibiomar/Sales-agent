"""
Voice AI Platform API Routes.
Customer Voice Agent, Manager Voice Copilot, VAD/Barge-in, Multilingual Audio,
Real-Time WebSocket Streaming, and Telephony/SIP Inbound Gateway.
Step 10: Complete Customer Voice AI & Manager Voice AI Copilot
(Controls 04-07, 28, 35, 39-40, 48-49, 55, 63-67, 70; SAI-01 to SAI-05, SAI-09 to SAI-12)
"""
import asyncio
import base64
import json
import time
import uuid
import logging
from functools import partial
from typing import Optional, List, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, status, Header, WebSocket, WebSocketDisconnect, Query, Request
from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.core.rate_limit import RateLimitUnavailable, get_rate_limiter
from src.backend.core.database import bind_tenant_per_transaction, get_db_session, release_connection
from src.backend.core.auth_middleware import (
    get_security_context,
    get_optional_security_context,
    require_permission,
    SecurityContext
)
from src.backend.core.config import settings
from src.backend.core.auth_middleware import security_bearer, get_correlation_id
from src.backend.core.database import bind_tenant_context, resolve_channel_tenant
from src.backend.core.step_up import verify_user_totp
from src.backend.models.entities import TenantChannelIntegration
from src.backend.voice.service import VoiceSessionService, VoiceSessionNotFoundError
from src.backend.voice.session_tokens import (
    issue_voice_session_token, verify_voice_session_token, VoiceSessionTokenError
)
from src.backend.voice.otp_delivery import OtpDeliveryUnavailableError
from src.backend.voice.security import (
    VoiceSecurityError,
    CallerUnverifiedError,
    PromptInjectionDetectedError
)
from src.backend.voice.audio_pipeline import AudioChunk, VoiceActivityDetector, BargeInManager
from src.backend.voice.agent_texts import pick_thinking_cue
from src.backend.voice.customer_agent import CustomerVoiceAgent
from src.backend.voice.multilingual_voice import MultilingualVoiceEngine
from src.backend.voice.speech_engines import SpeechEngineUnavailableError, SpeechToTextEngine
from src.backend.voice.telephony import (
    TelephonySignatureVerifier,
    VoiceCallRateLimiter,
    VoiceCallbackQueue,
    G711Codec,
    TelephonySecurityError,
    ReplayAttackDetectedError,
    CallRateLimitExceededError
)
from src.backend.schemas.voice import (
    VoiceSessionCreateRequest,
    VoiceSessionResponse,
    VoiceSessionEndRequest,
    CustomerVerificationRequest,
    CustomerVerificationResponse,
    VoiceTurnRequest,
    VoiceTurnResponse,
    VoiceBargeInNotification,
    ManagerCommandRequest,
    ManagerCommandResponse,
    ManagerConfirmationRequest,
    ManagerConfirmationResponse,
    VoiceHandoffRequest,
    VoiceHandoffResponse,
    VoiceTranscriptResponse
)

logger = logging.getLogger("SalesAI.VoiceAPI")
router = APIRouter(prefix="/api/v1/voice", tags=["Voice AI Platform"])

# Shared telephony infrastructure singletons
telephony_verifier = TelephonySignatureVerifier()
call_rate_limiter = VoiceCallRateLimiter(max_concurrent=5, max_calls_per_minute=20)
callback_queue = VoiceCallbackQueue()


async def resolve_voice_tenant(
    session_id: str,
    request: Request,
    credentials=Depends(security_bearer),
    correlation_id: str = Depends(get_correlation_id)
) -> str:
    """
    F-01/F-13: the tenant of a voice session is established server-side only:
      * staff/manager callers: verified bearer JWT (any session of their tenant);
      * anonymous customer callers: the signed X-Voice-Session-Token issued when the
        session was created, which must match the session in the path.
    Client-supplied X-Tenant-ID headers are ignored.
    """
    if credentials and credentials.credentials:
        ctx = await get_security_context(request, credentials, correlation_id)
        return ctx.tenant_id
    try:
        claims = verify_voice_session_token(request.headers.get("X-Voice-Session-Token"))
    except VoiceSessionTokenError as e:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(e))
    if claims.session_id != session_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Voice session token does not match this session.")
    from src.backend.core.database import current_tenant_id_ctx
    current_tenant_id_ctx.set(claims.tenant_id)
    return claims.tenant_id


@router.post("/sessions", response_model=VoiceSessionResponse, status_code=status.HTTP_201_CREATED)
async def create_voice_session(
    req: VoiceSessionCreateRequest,
    ctx: SecurityContext = Depends(get_security_context),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Initializes a customer voice session or authenticated manager voice copilot session.
    Plays mandatory AI & recording disclosure before bi-directional audio.
    F-01: creation requires an authenticated caller (staff, portal or widget backend);
    the response carries a signed session token that anonymous customers use afterwards.
    PSTN calls create sessions through the signature-verified telephony webhook instead.
    """
    tenant_id = ctx.tenant_id

    manager_user_id = ctx.user_id if req.voice_mode.upper() == "MANAGER" else None

    # Enforce manager permission
    if req.voice_mode.upper() == "MANAGER":
        if not ctx or "voice:copilot" not in ctx.permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Manager Voice Copilot requires 'voice:copilot' permission."
            )

    service = VoiceSessionService(db)
    session = await service.create_session(
        tenant_id=tenant_id,
        voice_mode=req.voice_mode,
        channel_type=req.channel_type,
        caller_identifier=req.caller_identifier,
        language=req.language,
        recording_consent=req.recording_consent,
        manager_user_id=manager_user_id,
        metadata=req.metadata
    )
    await db.commit()

    disc_text = CustomerVoiceAgent.MANDATORY_DISCLOSURE_TEXT.get(
        session.language,
        CustomerVoiceAgent.MANDATORY_DISCLOSURE_TEXT["fr-FR"]
    )

    return VoiceSessionResponse(
        id=session.id,
        tenant_id=session.tenant_id,
        session_id=session.session_id,
        channel_type=session.channel_type,
        voice_mode=session.voice_mode,
        caller_identifier=session.caller_identifier,
        status=session.status,
        language=session.language,
        is_caller_verified=session.is_caller_verified,
        recording_consent_given=session.recording_consent_given,
        disclosure_played=session.disclosure_played,
        disclosure_text=disc_text,
        turns_count=session.turns_count,
        started_at=session.started_at,
        ended_at=session.ended_at,
        metadata_json=session.metadata_json,
        created_at=session.created_at,
        session_token=issue_voice_session_token(session.tenant_id, session.session_id, user_id=ctx.user_id)
    )


@router.get("/sessions/{session_id}", response_model=VoiceSessionResponse)
async def get_voice_session(
    session_id: str,
    tenant_id: str = Depends(resolve_voice_tenant),
    db: AsyncSession = Depends(get_db_session)
):

    service = VoiceSessionService(db)
    session = await service.get_session(tenant_id, session_id)
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Voice session '{session_id}' not found.")

    disc_text = CustomerVoiceAgent.MANDATORY_DISCLOSURE_TEXT.get(
        session.language,
        CustomerVoiceAgent.MANDATORY_DISCLOSURE_TEXT["fr-FR"]
    )

    return VoiceSessionResponse(
        id=session.id,
        tenant_id=session.tenant_id,
        session_id=session.session_id,
        channel_type=session.channel_type,
        voice_mode=session.voice_mode,
        caller_identifier=session.caller_identifier,
        status=session.status,
        language=session.language,
        is_caller_verified=session.is_caller_verified,
        recording_consent_given=session.recording_consent_given,
        disclosure_played=session.disclosure_played,
        disclosure_text=disc_text,
        turns_count=session.turns_count,
        started_at=session.started_at,
        ended_at=session.ended_at,
        metadata_json=session.metadata_json,
        created_at=session.created_at
    )


@router.post("/sessions/{session_id}/request-otp", status_code=status.HTTP_202_ACCEPTED)
async def request_caller_otp(
    session_id: str,
    tenant_id: str = Depends(resolve_voice_tenant),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Issues a single-use verification code delivered out of band (SMS/WhatsApp) to the
    caller identifier on file (SAI-01/SAI-03). The code is never returned here.
    Fails closed with 503 when no delivery provider is configured.
    """
    service = VoiceSessionService(db)
    try:
        await service.issue_caller_otp(tenant_id, session_id)
    except VoiceSessionNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except OtpDeliveryUnavailableError as e:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e))
    except VoiceSecurityError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return {"status": "OTP_SENT", "session_id": session_id}


@router.post("/sessions/{session_id}/verify-caller", response_model=CustomerVerificationResponse)
async def verify_caller_identity(
    session_id: str,
    req: CustomerVerificationRequest,
    tenant_id: str = Depends(resolve_voice_tenant),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Customer verification via OTP/PIN (Control SAI-01, SAI-03).
    Prevents caller-ID spoofing from disclosing sensitive customer records.
    """

    service = VoiceSessionService(db)
    try:
        res = await service.verify_caller_identity(tenant_id, session_id, req.otp_code)
        await db.commit()
        return CustomerVerificationResponse(
            verified=res["verified"],
            message=res["message"],
            customer_name="Verified Customer" if res["verified"] else None
        )
    except VoiceSessionNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post("/sessions/{session_id}/turn", response_model=VoiceTurnResponse)
async def execute_voice_turn(
    session_id: str,
    req: VoiceTurnRequest,
    tenant_id: str = Depends(resolve_voice_tenant),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Processes a voice turn with text or streaming audio input.
    Enforces VAD, language identification, tool execution, and audio synthesis.
    """

    service = VoiceSessionService(db)
    audio_chunk = None
    if req.audio_base64:
        try:
            raw_audio = base64.b64decode(req.audio_base64)
            audio_chunk = AudioChunk(raw_audio)
        except Exception as e:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid audio format: {e}")

    try:
        turn_result = await service.process_turn(
            tenant_id=tenant_id,
            session_id=session_id,
            input_text=req.input_text,
            audio_chunk=audio_chunk,
            is_barge_in=req.is_barge_in
        )
        await db.commit()
        return VoiceTurnResponse(**turn_result)
    except VoiceSessionNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except PromptInjectionDetectedError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except VoiceSecurityError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


@router.post("/sessions/{session_id}/barge-in", status_code=status.HTTP_200_OK)
async def handle_barge_in_interruption(
    session_id: str,
    req: VoiceBargeInNotification,
    tenant_id: str = Depends(resolve_voice_tenant),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Signals user interruption (barge-in).
    Cancels in-flight audio synthesis and queues user input turn.
    """

    service = VoiceSessionService(db)
    session = await service.get_session(tenant_id, session_id)
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Voice session '{session_id}' not found.")

    return {
        "status": "BARGE_IN_PROCESSED",
        "session_id": session_id,
        "interrupted_turn_index": req.interrupted_turn_index
    }


@router.post("/sessions/{session_id}/handoff", response_model=VoiceHandoffResponse)
async def escalate_to_human(
    session_id: str,
    req: VoiceHandoffRequest,
    tenant_id: str = Depends(resolve_voice_tenant),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Escalates voice call to a human operator (Control SAI-11).
    """

    service = VoiceSessionService(db)
    session = await service.get_session(tenant_id, session_id)
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Voice session '{session_id}' not found.")

    session.status = "TRANSFERRED"
    await db.commit()
    from src.backend.sales_intel.post_call import schedule_post_call, session_factory_for
    schedule_post_call(tenant_id, session_id, "TRANSFERRED", session_factory=session_factory_for(db),
                       caller_identifier=session.caller_identifier)

    from datetime import datetime, timezone
    return VoiceHandoffResponse(
        session_id=session_id,
        handoff_status="TRANSFERRED",
        assigned_queue=f"{req.target_department}_QUEUE",
        summary_for_agent=f"Escalation requested. Reason: {req.reason}",
        timestamp=datetime.now(timezone.utc)
    )


@router.post("/sessions/{session_id}/end", response_model=VoiceSessionResponse)
async def end_voice_session(
    session_id: str,
    req: VoiceSessionEndRequest,
    tenant_id: str = Depends(resolve_voice_tenant),
    db: AsyncSession = Depends(get_db_session)
):

    service = VoiceSessionService(db)
    try:
        session = await service.end_session(tenant_id, session_id)
        await db.commit()
        # SSI-06: post-call analysis + CRM persistence, off the request path, same engine, idempotent.
        from src.backend.sales_intel.post_call import schedule_post_call, session_factory_for
        schedule_post_call(tenant_id, session_id, "COMPLETED", session_factory=session_factory_for(db),
                           caller_identifier=session.caller_identifier)
        disc_text = CustomerVoiceAgent.MANDATORY_DISCLOSURE_TEXT.get(
            session.language,
            CustomerVoiceAgent.MANDATORY_DISCLOSURE_TEXT["fr-FR"]
        )
        return VoiceSessionResponse(
            id=session.id,
            tenant_id=session.tenant_id,
            session_id=session.session_id,
            channel_type=session.channel_type,
            voice_mode=session.voice_mode,
            caller_identifier=session.caller_identifier,
            status=session.status,
            language=session.language,
            is_caller_verified=session.is_caller_verified,
            recording_consent_given=session.recording_consent_given,
            disclosure_played=session.disclosure_played,
            disclosure_text=disc_text,
            turns_count=session.turns_count,
            started_at=session.started_at,
            ended_at=session.ended_at,
            metadata_json=session.metadata_json,
            created_at=session.created_at
        )
    except VoiceSessionNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


_MAX_MANAGER_AUDIO_BYTES = 1_000_000  # 30 s of 16 kHz mono PCM16 plus a WAV header


def _manager_audio_pcm16(raw: bytes) -> bytes:
    """WAV (mono 16-bit, any rate) or raw 16 kHz PCM16 -> 16 kHz PCM16."""
    if raw[:4] == b"RIFF":
        import io
        import wave
        from src.backend.voice.speech_engines import resample_pcm16
        with wave.open(io.BytesIO(raw)) as w:
            if w.getnchannels() != 1 or w.getsampwidth() != 2:
                raise ValueError("WAV audio must be mono 16-bit PCM")
            return resample_pcm16(w.readframes(w.getnframes()), w.getframerate(), 16000)
    if len(raw) % 2:
        raise ValueError("raw audio must be 16-bit PCM")
    return raw


async def _transcribe_manager_audio(audio_b64: str, language: Optional[str]):
    import asyncio as _aio
    import binascii
    from src.backend.voice.speech_engines import SpeechEngineUnavailableError, SpeechToTextEngine
    try:
        raw = base64.b64decode(audio_b64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="audio_base64 is not valid base64")
    if not raw or len(raw) > _MAX_MANAGER_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="audio must be between 1 byte and 30 seconds")
    try:
        pcm = _manager_audio_pcm16(raw)
    except Exception:  # noqa: BLE001 - malformed container
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="unsupported audio format")
    try:
        heard = await _aio.to_thread(SpeechToTextEngine.transcribe, pcm, 16000, language)
    except SpeechEngineUnavailableError:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="speech recognition unavailable")
    if not heard.text.strip():
        raise HTTPException(status_code=422, detail="no speech recognised in the audio")
    return heard


@router.post("/copilot/command", response_model=ManagerCommandResponse)
async def execute_manager_voice_command(
    req: ManagerCommandRequest,
    ctx: SecurityContext = Depends(require_permission("voice:copilot")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Executes an authenticated manager voice command.
    Guards high-risk mutations by returning an ActionPreview requiring confirmation (Control 55; SAI-02).
    """
    from src.backend.voice.manager_copilot import ManagerVoiceCopilot
    copilot = ManagerVoiceCopilot(db, ctx.tenant_id, ctx.user_id)
    heard = None
    if req.command_text and req.command_text.strip():
        cmd = req.command_text
    elif req.audio_base64:
        # C14: the spoken command is really transcribed (before, audio was ignored and a default question ran).
        heard = await _transcribe_manager_audio(req.audio_base64, req.language)
        cmd = heard.text
    else:
        raise HTTPException(status_code=422, detail="command_text or audio_base64 is required")

    try:
        res = await copilot.process_manager_command(cmd)
        return ManagerCommandResponse(
            session_id="copilot_session",
            insight_text=res["insight_text"],
            action_preview=res.get("action_preview"),
            requires_confirmation=res["requires_confirmation"],
            sales_intelligence=res.get("sales_intelligence"),
            transcript=heard.text if heard else None,
            transcript_language=heard.language if heard else None,
            transcript_confidence=heard.confidence if heard else None,
        )
    except PromptInjectionDetectedError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/copilot/confirm-action", response_model=ManagerConfirmationResponse)
async def confirm_manager_action(
    req: ManagerConfirmationRequest,
    ctx: SecurityContext = Depends(require_permission("voice:copilot")),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Executes second-factor confirmation (step-up TOTP) for high-risk manager commands.
    """
    from src.backend.voice.manager_copilot import ManagerVoiceCopilot
    copilot = ManagerVoiceCopilot(db, ctx.tenant_id, ctx.user_id)

    # F-06: spoken high-risk commands always need a FRESH TOTP verified against the
    # manager's enrolled seed (session-level MFA is not enough for the voice channel).
    step_up_ok = await verify_user_totp(db, ctx.tenant_id, ctx.user_id, req.totp_code)
    try:
        action = await copilot.action_guard.consume_action(
            req.action_token,
            tenant_id=ctx.tenant_id,
            user_id=ctx.user_id,
            step_up_verified=step_up_ok
        )
    except VoiceSecurityError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    if not req.confirmed:
        return ManagerConfirmationResponse(
            action_token=req.action_token, executed=False,
            result={"status": "CANCELLED_BY_USER", "action_type": action["action_type"]},
            message="Action annulée : rien n'a été exécuté.")
    # Execute through the owning domain service (it re-applies its own rules), with the
    # caller's own domain permission; unresolved or console-only actions are not executed.
    from src.backend.voice.action_executor import VoiceActionExecutor, VoiceActionPermissionError
    try:
        executed, result, message = await VoiceActionExecutor(db, ctx).execute(action)
    except VoiceActionPermissionError as e:
        await db.commit()  # keep the consumed token and the DENIED audit event
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    return ManagerConfirmationResponse(action_token=req.action_token, executed=executed, result=result, message=message)


@router.get("/sessions/{session_id}/transcripts", response_model=List[VoiceTranscriptResponse])
async def list_session_transcripts(
    session_id: str,
    tenant_id: str = Depends(resolve_voice_tenant),
    db: AsyncSession = Depends(get_db_session)
):

    from src.backend.models.entities import VoiceTranscript
    stmt = select(VoiceTranscript).where(
        and_(VoiceTranscript.tenant_id == tenant_id, VoiceTranscript.session_id == session_id)
    ).order_by(VoiceTranscript.turn_index.asc())

    res = await db.execute(stmt)
    return list(res.scalars().all())


# =============================================================================
# REAL-TIME WEBSOCKET STREAMING ENDPOINT (PCM Chunks, VAD, Barge-in, Playback)
# =============================================================================

# Kept before the detector calls it speech: the quiet start of the first word (500 ms of 16 kHz PCM16).
_SPEECH_LEAD_IN_BYTES = 16000


class _StreamPlaces:
    """
    The places one voice stream takes in the per-user and per-tenant limits, shared by all API processes.
    They expire unless renewed, so a crashed process does not lock its users out.
    """
    RENEW_EVERY_S = 30.0

    def __init__(self, tenant_id: str, user: str):
        self._limiter, self._holder = get_rate_limiter(), uuid.uuid4().hex
        # The user's own limit first: somebody over it never uses up a place of the tenant.
        self._limits = ((self._limiter.key("voice-ws-user", user, tenant_id), settings.voice_ws_max_per_user),
                        (self._limiter.key("voice-ws-tenant", tenant_id, tenant_id), settings.voice_ws_max_per_tenant))
        self._ttl = int(2 * settings.voice_ws_idle_timeout_seconds + 2 * self.RENEW_EVERY_S)
        self._renewed = 0.0

    async def take(self) -> bool:
        self._renewed = time.monotonic()
        for key, limit in self._limits:
            if not await self._limiter.acquire_lease(key, self._holder, limit, self._ttl):
                return False
        return True

    async def renew(self) -> None:
        if time.monotonic() - self._renewed >= self.RENEW_EVERY_S:
            try:
                await self.take()
            except RateLimitUnavailable:
                pass  # a call that was let in goes on while Redis is away

    async def release(self) -> None:
        for key, _limit in self._limits:
            await self._limiter.release_lease(key, self._holder)


@router.websocket("/ws/{session_id}")
async def websocket_voice_streaming(
    websocket: WebSocket,
    session_id: str,
    token: Optional[str] = Query(None, description="Signed voice session token"),
    thinking_cue: bool = Query(False, description="Opt in to delayed TURN_THINKING cues on slow turns"),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Bi-directional full-duplex real-time voice streaming over WebSocket.
    Processes live audio chunks, continuous VAD turn detection, barge-in cancellation,
    and streams back audio playback frames and transcripts.
    (Controls 28, 70; SAI-04, SAI-05)
    F-13: the connection must present the signed session token issued at session
    creation; the tenant comes from that token. Sessions are never auto-created here,
    and recording consent is whatever was explicitly recorded for the session.
    """
    try:
        claims = verify_voice_session_token(token)
    except VoiceSessionTokenError:
        await websocket.close(code=4401)
        return
    if claims.session_id != session_id:
        await websocket.close(code=4403)
        return
    places = _StreamPlaces(claims.tenant_id, claims.user_id or f"session:{session_id}")
    try:
        try:
            allowed = await places.take()
        except RateLimitUnavailable:
            await websocket.close(code=1013)
            return
        if not allowed:
            logger.warning(f"Voice stream refused for session {session_id}: too many open streams for this user or tenant")
            await websocket.close(code=4429)
            return
        await _run_voice_stream(websocket, session_id, claims.tenant_id, db, places, thinking_cue=thinking_cue)
    finally:
        await places.release()


async def _run_voice_stream(
    websocket: WebSocket,
    session_id: str,
    t_id: str,
    db: AsyncSession,
    places: _StreamPlaces,
    *,
    thinking_cue: bool = False,
) -> None:
    # The database session holds a connection only during a step that uses it: an open call that is silent, listening,
    # thinking or speaking holds none. Every step ends with release_connection.
    bind_tenant_per_transaction(db, t_id)
    service = VoiceSessionService(db)

    session = await service.get_session(t_id, session_id)
    await release_connection(db)
    if not session:
        await websocket.close(code=4404)
        return
    await websocket.accept()

    disc_text = CustomerVoiceAgent.MANDATORY_DISCLOSURE_TEXT.get(
        session.language,
        CustomerVoiceAgent.MANDATORY_DISCLOSURE_TEXT["fr-FR"]
    )

    await websocket.send_json({
        "type": "SESSION_INITIALIZED",
        "session_id": session.session_id,
        "language": session.language,
        "disclosure_text": disc_text,
        "disclosure_audio_available": True,  # the client asks for it with PLAY_DISCLOSURE
        "is_caller_verified": session.is_caller_verified
    })
    disc_language = session.language

    vad = VoiceActivityDetector(energy_threshold=400.0, silence_timeout_ms=500.0)
    # 6 frames of 20 ms: as long as the VAD needs to call it speech, so a click does not cut the reply.
    barge_in_mgr = BargeInManager(consecutive_frames_required=6)
    # Two tasks: read_client never waits for a turn, so interruptions and keep-alives work during a long one.
    # run_jobs is the only user of the database session and runs one job at a time, in order.
    jobs: asyncio.Queue = asyncio.Queue(maxsize=8)
    job_running = turn_running = False
    silence_reply = False  # interrupted before the reply was ready: send its text without audio
    client_gone = False
    turn_counter = 0

    async def send(frame: Dict[str, Any]) -> None:
        if not client_gone:
            await websocket.send_json(frame)

    async def _delayed_thinking_cue(delay_s: float, cue_index: int) -> None:
        try:
            await asyncio.sleep(delay_s)
            if turn_running and not silence_reply and not client_gone:
                await send({
                    "type": "TURN_THINKING",
                    "session_id": session_id,
                    "phase": "THINKING",
                    "cue_text": pick_thinking_cue(disc_language, cue_index),
                    "elapsed_ms": int(delay_s * 1000),
                })
        except asyncio.CancelledError:
            return
        except Exception:  # noqa: BLE001 - UI cue must never fail a turn
            return

    async def run_turn(**turn_input) -> None:
        nonlocal turn_running, silence_reply, turn_counter, disc_language
        turn_running, silence_reply = True, False
        turn_counter += 1
        cue_task = (
            asyncio.create_task(_delayed_thinking_cue(settings.voice_thinking_cue_delay_ms / 1000.0, turn_counter - 1))
            if thinking_cue
            else None
        )
        try:
            turn_res = await service.process_turn(tenant_id=t_id, session_id=session_id, **turn_input)
            await release_connection(db)
        finally:
            turn_running = False
            if cue_task is not None:
                cue_task.cancel()
                try:
                    await cue_task
                except asyncio.CancelledError:
                    pass
        if turn_res.get("detected_language"):
            disc_language = turn_res["detected_language"]
        await send({
            "type": "TURN_COMPLETED",
            "turn_index": turn_res["turn_index"],
            "user_transcript": turn_res["user_transcript"],
            "agent_response": turn_res["agent_response_text"],
            "audio_base64": None if silence_reply else turn_res.get("audio_base64"),
            "interrupted": silence_reply,
            "detected_language": turn_res.get("detected_language")
        })

    async def verify_caller(otp_code: str) -> None:
        v_res = await service.verify_caller_identity(t_id, session_id, otp_code)
        await release_connection(db)
        await send({"type": "CALLER_VERIFIED", "verified": v_res["verified"], "message": v_res["message"]})

    async def request_otp() -> None:
        try:
            await service.issue_caller_otp(t_id, session_id)
            await send({"type": "OTP_SENT", "session_id": session_id})
        except OtpDeliveryUnavailableError:
            await send({"type": "OTP_UNAVAILABLE", "session_id": session_id})

    async def speak_disclosure() -> None:
        """The notice as speech, to be heard before the microphone opens. Speech recognition loads meanwhile, after
        the voice: loading both at once doubles the memory peak."""
        try:
            audio, _meta = await asyncio.to_thread(MultilingualVoiceEngine.synthesize_speech, disc_text, disc_language,
                                                   16000, tenant_id=t_id)
        except SpeechEngineUnavailableError as exc:
            logger.error(f"Spoken disclosure unavailable for session {session_id}: {exc}")
            audio = None
        await send({"type": "DISCLOSURE_AUDIO", "audio_base64": audio.to_base64_wav() if audio is not None else None})
        asyncio.get_running_loop().run_in_executor(None, SpeechToTextEngine.warm_up_once)
        if settings.voice_warmup_llm_on_session_start:
            from src.ai.providers.ollama_provider import OllamaProvider
            asyncio.create_task(OllamaProvider.warm_up_once())

    async def run_jobs() -> None:
        nonlocal job_running
        while (job := await jobs.get()) is not None:
            job_running = True
            try:
                await job()
                await release_connection(db)
            finally:
                job_running = False

    async def read_client() -> None:
        nonlocal silence_reply
        speech_buffer = bytearray()
        speech_announced = disclosure_asked = False
        while True:
            await places.renew()
            try:
                message = await asyncio.wait_for(websocket.receive(), settings.voice_ws_idle_timeout_seconds)
            except asyncio.TimeoutError:
                if job_running or not jobs.empty():
                    continue  # the caller is waiting for an answer
                logger.info(f"Voice session {session_id} closed: no message for {settings.voice_ws_idle_timeout_seconds:g} s")
                await websocket.close(code=1008, reason="idle")  # 1008: the app shell does not reconnect by itself
                return
            if message.get("type") == "websocket.disconnect":
                # normal client close: receiving again would raise RuntimeError and be logged as a failure
                logger.info(f"WebSocket client disconnected for voice session {session_id}")
                return
            if "bytes" in message and message["bytes"]:
                pcm_data = message["bytes"]
                chunk = AudioChunk(pcm_data)
                vad_result = vad.process_chunk(chunk)

                # Only while the client reports that a reply is playing (PLAYBACK_STARTED / PLAYBACK_ENDED).
                interrupted, cancel_token = barge_in_mgr.process_chunk(chunk)
                if interrupted:
                    silence_reply = turn_running
                    speech_announced = True  # the interruption already says that the caller speaks
                    await send({"type": "BARGE_IN_TRIGGERED", "session_id": session_id, "cancel_token": cancel_token})

                # Keep the whole utterance, quiet frames included: without its soft consonants and pauses "chaise"
                # was heard as "chez". Before speech is detected only a short lead-in is kept.
                speech_buffer.extend(pcm_data)
                if not vad_result["in_speech_turn"] and not vad_result["turn_completed"]:
                    del speech_buffer[:-_SPEECH_LEAD_IN_BYTES]
                if vad_result["is_speech_frame"] and vad_result["in_speech_turn"] and not speech_announced:
                    speech_announced = True
                    await send({"type": "VAD_SPEECH_START"})

                # On turn complete: process turn through service
                if vad_result["turn_completed"] and len(speech_buffer) > 0:
                    await send({"type": "VAD_SPEECH_STOP"})
                    speech_announced = False
                    await jobs.put(partial(run_turn, audio_chunk=AudioChunk(bytes(speech_buffer))))
                    speech_buffer.clear()

            elif "text" in message and message["text"]:
                data = json.loads(message["text"])
                msg_type = data.get("type", "TEXT_TURN").upper()

                if msg_type == "TEXT_TURN":
                    await jobs.put(partial(run_turn, input_text=data.get("text", "")))

                elif msg_type == "PLAY_DISCLOSURE":
                    if not disclosure_asked:  # once per stream
                        disclosure_asked = True
                        await jobs.put(speak_disclosure)

                elif msg_type == "PLAYBACK_STARTED":
                    barge_in_mgr.set_ai_speaking(True)

                elif msg_type == "PLAYBACK_ENDED":
                    barge_in_mgr.set_ai_speaking(False)

                elif msg_type == "BARGE_IN":
                    barge_in_mgr.abort()
                    silence_reply = turn_running
                    await send({
                        "type": "BARGE_IN_CONFIRMED",
                        "session_id": session_id,
                        "status": "PLAYBACK_CANCELLED"
                    })

                elif msg_type == "VERIFY_CALLER":
                    await jobs.put(partial(verify_caller, data.get("otp_code", "")))

                elif msg_type == "REQUEST_OTP":
                    await jobs.put(request_otp)

                elif msg_type == "PING":
                    await send({"type": "PONG", "timestamp": time.time()})

    reader, worker = asyncio.create_task(read_client()), asyncio.create_task(run_jobs())
    try:
        await asyncio.wait({reader, worker}, return_when=asyncio.FIRST_COMPLETED)
        if reader.done():
            # The turn in progress is finished and saved, as it may have changed a quote; the waiting ones are dropped.
            client_gone = reader.exception() is None
            while not jobs.empty():
                jobs.get_nowait()
            jobs.put_nowait(None)
            await worker
            await reader
        else:
            await worker  # raises what stopped it

    except WebSocketDisconnect:
        logger.info(f"WebSocket client disconnected cleanly for voice session {session_id}")
    except Exception as e:
        # Never leave the client waiting on a dead session: report a generic error frame
        # (no internal details) and close with 1011 so callers and tests fail fast.
        logger.warning(f"Voice WebSocket session {session_id} ended: {type(e).__name__}: {e}")
        try:
            await websocket.send_json({"type": "ERROR", "session_id": session_id,
                                       "error": "VOICE_SESSION_FAILED", "error_class": type(e).__name__})
            await websocket.close(code=1011)
        except Exception:  # noqa: BLE001 - the socket may already be gone
            pass
    finally:
        for task in (reader, worker):
            task.cancel()
        await asyncio.gather(reader, worker, return_exceptions=True)


# =============================================================================
# TELEPHONY / SIP INBOUND WEBHOOK & CALLBACK QUEUE ENDPOINTS
# =============================================================================

async def _verify_telephony_request(request: Request, db: AsyncSession) -> tuple:
    """
    F-13: every telephony callback must be signed. The tenant is the owner of the
    called number ('To') registered as a VOICE_SIP integration, and the signature is
    verified with THAT integration's secret. Returns (params, integration).
    """
    body_bytes = await request.body()
    content_type = request.headers.get("content-type", "")
    params: Dict[str, Any] = {}
    if "application/json" in content_type:
        params = json.loads(body_bytes.decode("utf-8")) if body_bytes else {}
    elif "application/x-www-form-urlencoded" in content_type:
        from urllib.parse import parse_qs
        params = {k: v[0] for k, v in parse_qs(body_bytes.decode("utf-8")).items()}

    signature = request.headers.get("x-twilio-signature") or request.headers.get("x-telephony-signature")
    ts_header = request.headers.get("x-telephony-timestamp")
    called_number = params.get("To") or params.get("called_number")
    if not signature or not ts_header or not called_number:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Signed telephony callback required (signature, timestamp and called number).")

    # FORCE RLS (migration 021): resolve the number's owner via the SECURITY DEFINER lookup,
    # bind that tenant, then read its integration under RLS.
    owner = await resolve_channel_tenant(db, "VOICE_SIP", str(called_number))
    integration = None
    if owner and owner[1]:
        await bind_tenant_context(db, owner[0])
        integration = (await db.execute(select(TenantChannelIntegration).where(and_(
            TenantChannelIntegration.tenant_id == owner[0],
            TenantChannelIntegration.channel_type == "VOICE_SIP",
            TenantChannelIntegration.provider_asset_id == str(called_number),
            TenantChannelIntegration.is_active.is_(True)
        )))).scalars().first()
    secret = integration.webhook_secret if integration else None
    if not integration or not secret:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unknown or unconfigured telephony number.")

    try:
        timestamp = float(ts_header)
        valid = telephony_verifier.verify_twilio_signature(
            auth_token=secret,
            webhook_url=str(request.url),
            params=params,
            signature=signature,
            timestamp=timestamp
        )
    except ReplayAttackDetectedError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except ValueError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid telephony timestamp.")
    if not valid:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid telephony webhook signature.")

    # F-29: replay protection shared by all API workers and surviving restarts
    # (unique (tenant_id, nonce) in PostgreSQL instead of a per-process dict).
    await bind_tenant_context(db, integration.tenant_id)
    nonce = f"{params.get('CallSid') or ''}:{request.url.path}:{ts_header}:{signature}"
    from datetime import datetime, timedelta, timezone as _tz
    from sqlalchemy import delete
    from sqlalchemy.exc import IntegrityError
    from src.backend.models.entities import TelephonyReplayNonce
    now = datetime.now(_tz.utc)
    await db.execute(delete(TelephonyReplayNonce).where(
        TelephonyReplayNonce.tenant_id == integration.tenant_id, TelephonyReplayNonce.expires_at < now))
    try:
        async with db.begin_nested():
            db.add(TelephonyReplayNonce(tenant_id=integration.tenant_id, nonce=nonce[:255],
                                        expires_at=now + timedelta(seconds=telephony_verifier.replay_window_seconds)))
            await db.flush()
    except IntegrityError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Telephony webhook replay detected.")
    return params, integration


@router.post("/telephony/inbound")
async def telephony_inbound_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Inbound phone call signaling webhook.
    Enforces mandatory signature verification, anti-replay freshness, and call flood rate limits.
    (Control 28, 70; SAI-04, SAI-05)
    """
    params, integration = await _verify_telephony_request(request, db)
    tenant_id = integration.tenant_id
    caller_id = params.get("From") or params.get("caller_id")
    if not caller_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing caller identifier.")

    try:
        await call_rate_limiter.acquire_call_slot_shared(tenant_id, caller_id)
    except CallRateLimitExceededError as e:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(e))
    except RateLimitUnavailable:
        # F-29 fail_closed: without the shared counters a call cannot be admitted metered,
        # so it is refused as busy (the carrier plays its busy treatment and may retry).
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="Call admission temporarily unavailable (busy).",
                            headers={"Retry-After": "30"})

    try:
        await bind_tenant_context(db, tenant_id)
        service = VoiceSessionService(db)
        session = await service.create_session(
            tenant_id=tenant_id,
            voice_mode="CUSTOMER",
            channel_type="SIP",
            caller_identifier=caller_id,
            language="fr-FR",
            recording_consent=False  # off by default until explicit consent is captured (SAI-04)
        )
        await db.commit()
    except Exception:
        # A call that never got a session must not keep holding the caller's slot.
        await call_rate_limiter.release_call_slot_shared(tenant_id, caller_id)
        raise

    session_token = issue_voice_session_token(tenant_id, session.session_id)
    disc_text = CustomerVoiceAgent.MANDATORY_DISCLOSURE_TEXT["fr-FR"]
    return {
        "status": "ACCEPTED",
        "session_id": session.session_id,
        "caller_id": caller_id,
        "disclosure_text": disc_text,
        "session_token": session_token,
        "stream_url": f"/api/v1/voice/ws/{session.session_id}?token={session_token}"
    }


@router.post("/telephony/status")
async def telephony_status_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db_session)
):
    """Releases rate limiter slots on call termination (signed callbacks only)."""
    params, integration = await _verify_telephony_request(request, db)
    caller_id = params.get("From") or params.get("caller_id")
    if caller_id:
        await call_rate_limiter.release_call_slot_shared(integration.tenant_id, caller_id)
    return {"status": "ACKNOWLEDGED"}


@router.post("/callbacks")
async def request_voice_callback(
    req: Dict[str, Any],
    ctx: SecurityContext = Depends(require_permission("conversations:write"))
):
    """Registers customer callback request when operators are unavailable (staff only, control 05)."""
    tenant_id = ctx.tenant_id
    caller_id = req.get("caller_id")
    if not caller_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="caller_id is required.")
    record = callback_queue.enqueue_callback(
        tenant_id=tenant_id,
        caller_id=caller_id,
        customer_name=req.get("customer_name"),
        reason=req.get("reason", "Customer scheduled callback"),
        priority=req.get("priority", "NORMAL")
    )
    return {"status": "QUEUED", "callback": record}


@router.get("/callbacks")
async def list_voice_callbacks(
    ctx: SecurityContext = Depends(require_permission("conversations:read"))
):
    """Lists registered customer callbacks for this tenant: caller names and phone numbers (control 05)."""
    callbacks = callback_queue.list_callbacks(tenant_id=ctx.tenant_id)
    return {"tenant_id": ctx.tenant_id, "callbacks": callbacks}


# ----------------------------------------------------------------------------- retention (Group C)
from pydantic import BaseModel as _BaseModel, Field as _Field  # noqa: E402
from src.backend.core.auth_middleware import require_permission as _require_permission  # noqa: E402
from src.backend.core.step_up import is_step_up_satisfied as _is_step_up_satisfied  # noqa: E402


class LegalHoldRequest(_BaseModel):
    hold: bool
    reason: str = _Field(default="", max_length=500)
    mfa_code: Optional[str] = None


class RetentionPolicyRequest(_BaseModel):
    audio_days: int = _Field(ge=1, le=90)
    transcript_days: int = _Field(ge=1, le=365)
    mfa_code: Optional[str] = None


@router.post("/recordings/{recording_id}/legal-hold")
async def set_recording_legal_hold(recording_id: str, req: LegalHoldRequest,
                                   ctx: SecurityContext = Depends(_require_permission("recordings:legal_hold")),
                                   db: AsyncSession = Depends(get_db_session)):
    """Places or releases a legal hold on one of the caller's tenant's recordings (MFA, audited)."""
    from src.backend.storage.recordings import RecordingRetentionService
    if not await _is_step_up_satisfied(db, ctx, req.mfa_code):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"error": "Step-up MFA required.", "mfa_required": True})
    try:
        found = await RecordingRetentionService(db, store=None).set_legal_hold(
            ctx.tenant_id, recording_id, req.hold, ctx.user_id, req.reason)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if not found:  # unknown id and another tenant's id look the same (no enumeration)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recording not found.")
    return {"recording_id": recording_id, "legal_hold": req.hold}


@router.put("/retention-policy")
async def set_retention_policy(req: RetentionPolicyRequest,
                               ctx: SecurityContext = Depends(_require_permission("recordings:retention")),
                               db: AsyncSession = Depends(get_db_session)):
    """Shortens this tenant's audio/transcript retention (never beyond 90 / 365 days)."""
    from datetime import datetime as _dt, timezone as _tz
    from sqlalchemy import select as _select
    from src.backend.models.entities import AuditEvent, TenantRetentionPolicy
    if not await _is_step_up_satisfied(db, ctx, req.mfa_code):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"error": "Step-up MFA required.", "mfa_required": True})
    row = (await db.execute(_select(TenantRetentionPolicy).where(
        TenantRetentionPolicy.tenant_id == ctx.tenant_id))).scalar_one_or_none()
    before = {"audio_days": row.audio_days, "transcript_days": row.transcript_days} if row else None
    if row is None:
        row = TenantRetentionPolicy(tenant_id=ctx.tenant_id, audio_days=req.audio_days, transcript_days=req.transcript_days)
        db.add(row)
    row.audio_days, row.transcript_days = req.audio_days, req.transcript_days
    row.updated_by, row.updated_at = ctx.user_id, _dt.now(_tz.utc)
    db.add(AuditEvent(tenant_id=ctx.tenant_id, actor_id=ctx.user_id, event_type="RETENTION_POLICY_UPDATED",
                      resource_type="tenant_retention_policy", resource_id=ctx.tenant_id, action="UPDATE",
                      payload={"before": before, "after": {"audio_days": req.audio_days, "transcript_days": req.transcript_days}}))
    return {"tenant_id": ctx.tenant_id, "audio_days": req.audio_days, "transcript_days": req.transcript_days}
