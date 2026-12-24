"""
Asterisk AudioSocket Bidirectional Media Bridge (Phase C05 — Tasks 10, 11, 12).

Implements Asterisk's native binary AudioSocket TCP protocol:
  Header: 1-byte kind + 2-byte big-endian payload length (`!BH`)
    0x00 = HANGUP (clean call termination)
    0x01 = UUID (16-byte binary call UUID)
    0x03 = DTMF (1-byte ASCII digit; e.g. '0' triggers immediate human transfer)
    0x10 = AUDIO_SLIN_8K (8 kHz signed 16-bit little-endian mono PCM)
    0xFF = ERROR

Reuses Selia's existing CustomerVoiceAgent, SpeechToTextEngine, TextToSpeechEngine,
and VoiceActivityDetector rather than creating a second AI pipeline.
Enforces bounded audio buffers, instant hangup/barge-in cancellation, and clean
session teardown.
"""
from __future__ import annotations

import asyncio
import logging
import struct
import time
import uuid
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Dict, Optional, Tuple

import numpy as np

from src.backend.voice.security import PromptInjectionDetectedError

logger = logging.getLogger("SalesAI.AudioSocketBridge")

KIND_HANGUP = 0x00
KIND_UUID = 0x01
KIND_DTMF = 0x03
KIND_AUDIO_8K = 0x10
KIND_ERROR = 0xFF
THINK_KEEPALIVE_S = 0.5  # well inside Asterisk's 2000 ms AudioSocket inactivity timeout

# Calls whose in-flight turn has already been committed by the turn handler (it then still synthesizes speech).
# Such a turn must never be merged with the caller's next fragment, or its words would be processed twice.
_COMMITTED_TURNS: set = set()


def mark_turn_committed(call_uuid: str) -> None:
    """Called by a turn handler right after it has persisted the turn."""
    _COMMITTED_TURNS.add(call_uuid)

HEADER_FMT = "!BH"
HEADER_SIZE = 3
FRAME_8K_20MS_BYTES = 320  # 160 samples * 2 bytes @ 8kHz


def encode_frame(kind: int, payload: bytes = b"") -> bytes:
    if len(payload) > 65535:
        raise ValueError("AudioSocket frame payload exceeds 65535 bytes")
    return struct.pack(HEADER_FMT, kind, len(payload)) + payload


async def read_frame(reader: asyncio.StreamReader) -> Tuple[int, bytes]:
    hdr = await reader.readexactly(HEADER_SIZE)
    kind, length = struct.unpack(HEADER_FMT, hdr)
    payload = await reader.readexactly(length) if length else b""
    return kind, payload


def resample_pcm16(pcm_bytes: bytes, src_rate: int, dst_rate: int) -> bytes:
    """Linear PCM16 mono resampling (8kHz <-> 16kHz/22.05kHz)."""
    if not pcm_bytes or src_rate == dst_rate:
        return pcm_bytes
    samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32)
    if len(samples) == 0:
        return b""
    out_len = max(1, int(round(len(samples) * dst_rate / src_rate)))
    resampled = np.interp(
        np.linspace(0, len(samples) - 1, out_len),
        np.arange(len(samples)),
        samples,
    )
    return np.clip(resampled, -32768, 32767).astype(np.int16).tobytes()


PLAYBACK_LEAD_S = 0.06  # 3 frames of jitter headroom


def _accepts_kw(fn, name: str) -> bool:
    if fn is None:
        return False
    import inspect
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind == p.VAR_KEYWORD for p in params.values())


def injection_refusal(language: str) -> str:
    """Localized answer spoken when a caller utterance is blocked as prompt injection."""
    from src.backend.voice.agent_texts import t
    return t("injection_refusal", language)


@dataclass
class AudioSocketSessionState:
    call_uuid: str
    tenant_id: str
    active: bool = True
    frames_in: int = 0
    frames_out: int = 0
    dtmf_digits: list[str] = field(default_factory=list)
    human_transfer_requested: bool = False
    transfer_result: Optional[Dict[str, object]] = None
    admission_granted: bool = False
    admission_denied: bool = False
    admission_reason: str = ""
    hangup_received: bool = False
    last_tx: float = 0.0  # monotonic time of the last frame sent to Asterisk (idle keepalive)
    human_escalation_ext: str = "2000"
    assigned_agent_role: str = "customer_voice_agent"
    max_concurrent_calls: int = 5
    recording_enabled: bool = False
    recording_retention_days: int = 90
    cancel_playback: asyncio.Event = field(default_factory=asyncio.Event)
    # Turn-taking: audio of the utterance whose turn is still being processed (no reply yet), and whether
    # the current turn's handler has returned (its state is committed and its reply is ready or playing).
    inflight_utterance: bytes = b""
    turn_answered: bool = True
    caller_resumed: bool = False
    # DTMF language IVR (language_ivr.py). ivr_phase: OFF (no IVR, previous behaviour) | MENU | DISCLOSURE |
    # CONVERSATION | TRANSFERRED. Caller audio is discarded in MENU and DISCLOSURE.
    ivr: Optional[object] = None
    ivr_phase: str = "OFF"
    ivr_deadline: Optional[float] = None
    ivr_started_at: float = 0.0
    selected_language: Optional[str] = None
    language_selection_source: str = "unspecified"
    language_selection: Optional[Dict[str, object]] = None


# Callback signature: (call_uuid, tenant_id, pcm16_16k_bytes) -> (reply_wav_bytes, sample_rate)
TurnHandler = Callable[[str, str, bytes], Awaitable[Tuple[bytes, int]]]
DestinationResolver = Callable[[str], Awaitable[Optional[Dict[str, object]]]]
HumanTransferHandler = Callable[[AudioSocketSessionState], Awaitable[Dict[str, object]]]


class AudioSocketServer:
    """
    Loopback-bound Asterisk AudioSocket TCP server connecting SIP calls to Selia's
    existing voice pipeline with bounded buffers, distributed Redis call admission,
    authoritative PostgreSQL tenant routing, DTMF-0 human transfer, and instant
    hangup/barge-in cleanup.
    """

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 9092,
        default_tenant_id: str = "tenant-default",
        destination_ext: Optional[str] = None,
        destination_resolver: Optional[DestinationResolver] = None,
        admission=None,
        max_concurrent_calls: int = 5,
        on_human_transfer: Optional[HumanTransferHandler] = None,
        on_call_end=None,  # async (call_uuid, tenant_id, reason) -> None; fire-and-forget (SSI-06)
        greeting_audio: Optional[Tuple[bytes, int]] = None,
        turn_handler: Optional[TurnHandler] = None,
        max_utterance_bytes: int = 160_000,  # ~10s at 8kHz PCM16 (bounded)
        silence_frames_to_commit: int = 12,
        energy_threshold: int = 350,
        ivr_config_loader=None,  # async (tenant_id, destination_cfg) -> IvrConfig | None (language_ivr.py)
        ivr_prompts=None,  # IvrPromptCache
        on_language_selected=None,  # async (call_uuid, tenant_id, selection_dict) -> None
        turn_timeout_s: Optional[float] = None,  # C14: None -> settings.audiosocket_turn_timeout_seconds
        timeout_prompt=None,  # (language) -> (pcm, rate); None -> IvrPromptCache.turn_timeout (Piper)
        warm_timeout_prompts: bool = False,  # production: pre-synthesise the fallback prompts at start()
    ):
        self.host = host
        self.port = port
        self.default_tenant_id = default_tenant_id
        self.destination_ext = destination_ext
        self.destination_resolver = destination_resolver
        self.admission = admission
        self.max_concurrent_calls = max_concurrent_calls
        self.on_human_transfer = on_human_transfer
        self.on_call_end = on_call_end
        self.greeting_audio = greeting_audio
        self.turn_handler = turn_handler
        self.max_utterance_bytes = max_utterance_bytes
        self.silence_frames_to_commit = silence_frames_to_commit
        self.energy_threshold = energy_threshold
        self.ivr_config_loader = ivr_config_loader
        self.ivr_prompts = ivr_prompts
        self.on_language_selected = on_language_selected
        self._handler_takes_language = _accepts_kw(turn_handler, "language")
        if turn_timeout_s is None:
            from src.backend.core.config import settings as _settings
            turn_timeout_s = _settings.audiosocket_turn_timeout_seconds
        self.turn_timeout_s = float(turn_timeout_s)
        self._timeout_prompt = timeout_prompt
        self._warm_on_start = warm_timeout_prompts
        self.turn_timeouts: list[Dict[str, object]] = []  # structured events, also counted in Prometheus
        self._server: Optional[asyncio.AbstractServer] = None
        self._writers: set[asyncio.StreamWriter] = set()
        self._handler_tasks: set[asyncio.Task] = set()
        self.sessions: Dict[str, AudioSocketSessionState] = {}

    def _timeout_prompt_audio(self, language: Optional[str]) -> Tuple[bytes, int]:
        if self._timeout_prompt is not None:
            return self._timeout_prompt(language)
        if self.ivr_prompts is None:
            from src.backend.voice.language_ivr import IvrPromptCache
            self.ivr_prompts = IvrPromptCache()
        return self.ivr_prompts.turn_timeout(language)

    def _warm_speech_engines(self) -> None:
        """C16: load Whisper before the first call, then the Piper voices through the fallback prompts. One thread,
        one after the other: loading both at once doubles the memory peak."""
        from src.backend.voice.speech_engines import SpeechToTextEngine
        try:
            SpeechToTextEngine.warm_up()
        except Exception as exc:  # noqa: BLE001 - best effort; the call path reports the real failure
            logger.warning("speech-to-text warm-up failed: %s", exc)
        self._warm_timeout_prompts()

    def _warm_timeout_prompts(self) -> None:
        """Synthesise the fallback prompts before any call needs them: a turn times out precisely when the
        host is overloaded, which is the worst moment for a cold Piper synthesis."""
        from src.backend.voice.language_ivr import TURN_TIMEOUT_TEXT
        for lang in TURN_TIMEOUT_TEXT:
            try:
                self._timeout_prompt_audio(lang)
            except Exception as exc:  # noqa: BLE001 - warming is best effort; the call path retries
                logger.warning("turn-timeout prompt warm-up failed for %s: %s", lang, exc)

    async def start(self) -> Tuple[str, int]:
        self._server = await asyncio.start_server(self._handle_client, self.host, self.port)
        if self.turn_handler is not None and self._warm_on_start:
            asyncio.get_running_loop().run_in_executor(None, self._warm_speech_engines)
        sock = self._server.sockets[0]
        addr = sock.getsockname()
        logger.info("AudioSocketServer listening on %s:%s", addr[0], addr[1])
        return str(addr[0]), int(addr[1])

    async def stop(self) -> None:
        for st in self.sessions.values():
            st.active = False
            st.cancel_playback.set()
        for w in list(self._writers):
            try:
                w.close()
            except Exception:  # noqa: BLE001
                pass
        tasks = [t for t in list(self._handler_tasks) if not t.done()]
        for t in tasks:
            t.cancel()
        if tasks:
            try:
                await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=2.0)
            except asyncio.TimeoutError:
                logger.warning("AudioSocketServer handler tasks did not finish within 2.0s")
        if self._server is not None:
            self._server.close()
            try:
                await asyncio.wait_for(self._server.wait_closed(), timeout=2.0)
            except asyncio.TimeoutError:
                logger.warning("AudioSocketServer.wait_closed() timed out after 2.0s; forcing shutdown")
            self._server = None

    @staticmethod
    def _frame_rms(pcm_bytes: bytes) -> float:
        if len(pcm_bytes) < 2:
            return 0.0
        arr = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32)
        return float(np.sqrt(np.mean(arr * arr))) if len(arr) else 0.0

    async def _send_audio_8k(
        self,
        writer: asyncio.StreamWriter,
        state: AudioSocketSessionState,
        wav_or_pcm: bytes,
        sample_rate: int,
    ) -> None:
        pcm = wav_or_pcm[44:] if wav_or_pcm[:4] == b"RIFF" else wav_or_pcm
        pcm_8k = resample_pcm16(pcm, sample_rate, 8000)
        # Real-time schedule with a fixed lead: at most PLAYBACK_LEAD_S of audio is ever queued ahead in Asterisk.
        # (A fixed 18 ms sleep per 20 ms frame drifted ~10 % ahead: after a 13 s menu ~1.3 s was still buffered
        # in Asterisk when the caller pressed a key, so barge-in could not stop it.)
        t_start = time.monotonic()
        sent = 0
        for offset in range(0, len(pcm_8k), FRAME_8K_20MS_BYTES):
            if state.cancel_playback.is_set() or not state.active:
                break
            chunk = pcm_8k[offset : offset + FRAME_8K_20MS_BYTES].ljust(FRAME_8K_20MS_BYTES, b"\x00")
            try:
                writer.write(encode_frame(KIND_AUDIO_8K, chunk))
                state.frames_out += 1
                state.last_tx = time.monotonic()
                await writer.drain()
            except (ConnectionResetError, BrokenPipeError):
                state.active = False
                break
            sent += 1
            delay = t_start + sent * 0.020 - PLAYBACK_LEAD_S - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        current_task = asyncio.current_task()
        if current_task is not None:
            self._handler_tasks.add(current_task)
        self._writers.add(writer)
        call_uuid = str(uuid.uuid4())
        state = AudioSocketSessionState(
            call_uuid=call_uuid,
            tenant_id=self.default_tenant_id,
            max_concurrent_calls=self.max_concurrent_calls,
        )
        speech_buf = bytearray()
        speaking = False
        silence_run = 0
        playback_task: Optional[asyncio.Task] = None
        lease_task: Optional[asyncio.Task] = None
        dest_cfg: Optional[Dict[str, object]] = None
        ivr_watch_task: Optional[asyncio.Task] = None
        selection_tasks: set = set()

        async def _lease_renew_loop() -> None:
            if not self.admission:
                return
            interval = max(2.0, float(getattr(self.admission, "lease_ttl_s", 60)) / 2.0)
            while state.active and state.admission_granted:
                await asyncio.sleep(interval)
                if state.active and state.admission_granted:
                    await self.admission.renew_lease(state.tenant_id, state.call_uuid)

        async def _stop_playback() -> None:
            nonlocal playback_task
            state.cancel_playback.set()
            if playback_task is not None and not playback_task.done():
                playback_task.cancel()
                try:
                    await playback_task
                except asyncio.CancelledError:
                    pass
            playback_task = None

        async def _idle_keepalive() -> None:
            """Asterisk's AudioSocket app hangs up after 2 s without frames *from Selia* (observed on the genuine SIP
            acceptance run: while the agent thinks, and while the caller speaks after a reply). Whenever nothing
            has been sent for THINK_KEEPALIVE_S, 20 ms of silence is sent; playback frames reset the timer, so
            silence is never interleaved with speech."""
            frame = encode_frame(KIND_AUDIO_8K, b"\x00" * 320)
            state.last_tx = time.monotonic()
            try:
                while state.active:
                    await asyncio.sleep(0.1)
                    if state.active and time.monotonic() - state.last_tx >= THINK_KEEPALIVE_S and not writer.is_closing():
                        writer.write(frame)
                        state.last_tx = time.monotonic()
                        await writer.drain()
            except (asyncio.CancelledError, ConnectionError, OSError):
                return

        async def _play_ivr_prompt(audio: Tuple[bytes, int], kind: str) -> None:
            """Menu / invalid+menu / disclosure. Any key interrupts the menu; the menu's silence timer
            starts only once it has been heard to the end."""
            nonlocal playback_task
            await _stop_playback()
            state.cancel_playback.clear()
            state.ivr_deadline = None

            async def _run() -> None:
                await self._send_audio_8k(writer, state, audio[0], audio[1])
                if state.cancel_playback.is_set() or not state.active:
                    return
                if kind == "menu" and state.ivr_phase == "MENU":
                    state.ivr_deadline = time.monotonic() + state.ivr.config.timeout_s
                elif kind == "disclosure" and state.ivr_phase == "DISCLOSURE":
                    state.ivr_phase = "CONVERSATION"
            playback_task = asyncio.create_task(_run())

        async def _apply_ivr(decision) -> None:
            if decision.action == "play_menu":
                await _play_ivr_prompt(await asyncio.to_thread(self.ivr_prompts.menu, state.ivr.config), "menu")
            elif decision.action == "play_invalid":
                inv = await asyncio.to_thread(self.ivr_prompts.invalid)
                menu = await asyncio.to_thread(self.ivr_prompts.menu, state.ivr.config)
                await _play_ivr_prompt((inv[0] + menu[0], 8000), "menu")
            elif decision.action == "lock":
                state.selected_language = decision.language
                state.language_selection_source = decision.source
                ivr = state.ivr
                state.language_selection = {
                    "language": decision.language, "source": decision.source, "digit": ivr.digit,
                    "attempts": {"invalid": ivr.invalid, "timeouts": ivr.timeouts, "replays": ivr.replays},
                    "locked_after_ms": round((time.monotonic() - state.ivr_started_at) * 1000, 1),
                    "asr_language_locked": True, "channel": "SIP/AudioSocket DTMF (RFC 4733 -> 0x03)",
                }
                state.ivr_phase = "DISCLOSURE"
                if self.on_language_selected is not None:
                    t = asyncio.create_task(self.on_language_selected(state.call_uuid, state.tenant_id,
                                                                      dict(state.language_selection)))
                    selection_tasks.add(t)
                await _play_ivr_prompt(await asyncio.to_thread(self.ivr_prompts.disclosure, decision.language), "disclosure")

        async def _ivr_watch() -> None:
            try:
                while state.active and state.ivr_phase == "MENU":
                    await asyncio.sleep(0.1)
                    if state.ivr_phase == "MENU" and state.ivr_deadline and time.monotonic() >= state.ivr_deadline:
                        state.ivr_deadline = None
                        await _apply_ivr(state.ivr.on_timeout())
            except asyncio.CancelledError:
                return

        async def _on_turn_timeout(stage: str, played_chunks: int) -> None:
            """C14: the turn ran past its deadline. The hung work is already cancelled; the call stays up (the
            idle keep-alive keeps Asterisk's 2 s inactivity timer satisfied) and the caller is asked to repeat
            or press 0, in their locked language."""
            state.turn_answered = True
            state.inflight_utterance = b""
            event = {"call_uuid": state.call_uuid, "tenant_id": state.tenant_id, "stage": stage,
                     "timeout_s": self.turn_timeout_s, "played_chunks": played_chunks,
                     "language": state.selected_language, "at": time.time()}
            self.turn_timeouts.append(event)
            try:
                from src.backend.core.operations import VOICE_TURN_TIMEOUTS
                VOICE_TURN_TIMEOUTS.labels(channel="audiosocket", stage=stage).inc()
            except Exception:  # noqa: BLE001 - metrics never break a call
                pass
            logger.warning("AudioSocket turn timeout", extra={"call_uuid": state.call_uuid, "stage": stage,
                                                               "timeout_s": self.turn_timeout_s})
            if state.cancel_playback.is_set() or not state.active or state.caller_resumed:
                return  # the caller hung up or is already speaking again: do not talk over them
            try:
                audio, rate = await asyncio.to_thread(self._timeout_prompt_audio, state.selected_language)
                if audio and state.active and not state.cancel_playback.is_set():
                    event["fallback_started"] = True
                    await self._send_audio_8k(writer, state, audio, rate)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("turn-timeout fallback prompt failed for %s: %s", state.call_uuid, exc)

        async def _run_turn_and_play(utterance_16k: bytes) -> None:
            if not self.turn_handler:
                return
            reply = None
            played = 0
            try:
                kw = {"language": state.selected_language} if (state.selected_language and self._handler_takes_language) else {}
                try:
                    reply = await asyncio.wait_for(
                        self.turn_handler(state.call_uuid, state.tenant_id, utterance_16k, **kw),
                        timeout=self.turn_timeout_s)
                except asyncio.TimeoutError:
                    await _on_turn_timeout("handler", 0)
                    return
                state.turn_answered = True
                state.inflight_utterance = b""
                if state.caller_resumed:
                    # The caller went on speaking while we were thinking: their next fragment is answered
                    # instead; this turn's state is committed but its reply would talk over them.
                    return
                if isinstance(reply, tuple):  # (pcm_or_wav, rate): whole reply at once
                    reply_audio, reply_rate = reply
                    if reply_audio and not state.cancel_playback.is_set() and state.active:
                        await self._send_audio_8k(writer, state, reply_audio, reply_rate)
                elif reply is not None:  # async iterator of (pcm, rate): play each sentence as soon as it is ready
                    chunks = reply.__aiter__()
                    while True:
                        try:  # each sentence is bounded too: a stalled synthesis must not leave the caller in silence
                            pcm, rate = await asyncio.wait_for(chunks.__anext__(), timeout=self.turn_timeout_s)
                        except StopAsyncIteration:
                            break
                        except asyncio.TimeoutError:
                            await _on_turn_timeout("stream", played)
                            break
                        if state.cancel_playback.is_set() or not state.active:
                            break
                        await self._send_audio_8k(writer, state, pcm, rate)
                        played += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("AudioSocket turn handler failed for %s: %s", state.call_uuid, exc)
            finally:
                aclose = getattr(reply, "aclose", None)
                if aclose is not None:
                    try:
                        await aclose()  # barge-in/hang-up: stop synthesizing the rest of the reply
                    except Exception:  # noqa: BLE001
                        pass

        keepalive_task = asyncio.create_task(_idle_keepalive())
        try:
            while state.active:
                try:
                    kind, payload = await asyncio.wait_for(read_frame(reader), timeout=60.0)
                except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionResetError, BrokenPipeError, OSError):
                    break

                if kind == KIND_UUID and len(payload) == 16:
                    call_uuid = str(uuid.UUID(bytes=payload))
                    state.call_uuid = call_uuid
                    # Authoritative PostgreSQL destination -> tenant resolution (Task 03)
                    if self.destination_resolver and self.destination_ext:
                        try:
                            cfg = dest_cfg = await self.destination_resolver(self.destination_ext)
                        except Exception as exc:  # noqa: BLE001
                            logger.error("Telephony destination lookup failed (fail-closed): %s", exc)
                            state.admission_denied = True
                            state.admission_reason = "ROUTING_LOOKUP_ERROR"
                            state.active = False
                            writer.write(encode_frame(KIND_HANGUP))
                            await writer.drain()
                            self.sessions[call_uuid] = state
                            break
                        if not cfg or not cfg.get("is_enabled", True):
                            state.admission_denied = True
                            state.admission_reason = "DESTINATION_DISABLED_OR_UNKNOWN"
                            state.active = False
                            writer.write(encode_frame(KIND_HANGUP))
                            await writer.drain()
                            self.sessions[call_uuid] = state
                            break
                        state.tenant_id = str(cfg["tenant_id"])
                        state.max_concurrent_calls = int(cfg.get("max_concurrent_calls") or self.max_concurrent_calls)
                        state.human_escalation_ext = str(cfg.get("human_escalation_ext") or "2000")
                        state.assigned_agent_role = str(cfg.get("assigned_agent_role") or "customer_voice_agent")
                        state.recording_enabled = bool(cfg.get("recording_enabled", False))
                        state.recording_retention_days = min(90, int(cfg.get("recording_retention_days") or 90))

                    # Distributed Redis call admission (Task 02, fail-closed on quota or outage)
                    if self.admission is not None:
                        try:
                            ok, reason = await self.admission.acquire(
                                state.tenant_id, call_uuid, max_concurrent=state.max_concurrent_calls
                            )
                        except Exception as exc:  # noqa: BLE001
                            logger.error("Distributed call admission unavailable (fail-closed): %s", exc)
                            ok, reason = False, "ADMISSION_BACKEND_UNAVAILABLE"
                        if not ok:
                            state.admission_denied = True
                            state.admission_reason = reason
                            state.active = False
                            writer.write(encode_frame(KIND_HANGUP))
                            await writer.drain()
                            self.sessions[call_uuid] = state
                            break
                        state.admission_granted = True
                        state.admission_reason = reason
                        lease_task = asyncio.create_task(_lease_renew_loop())

                    self.sessions[call_uuid] = state

                    ivr_cfg = None
                    if self.ivr_config_loader is not None and self.ivr_prompts is not None:
                        try:
                            ivr_cfg = await self.ivr_config_loader(state.tenant_id, dest_cfg)
                        except Exception as exc:  # noqa: BLE001 - a config read failure must not drop the call
                            logger.warning("IVR config unavailable for %s; call continues without menu: %s", call_uuid, exc)
                    if ivr_cfg is not None and ivr_cfg.enabled:
                        from src.backend.voice.language_ivr import LanguageIvr
                        state.ivr = LanguageIvr(ivr_cfg)
                        state.ivr_phase = "MENU"
                        state.ivr_started_at = time.monotonic()
                        await _play_ivr_prompt(await asyncio.to_thread(self.ivr_prompts.menu, ivr_cfg), "menu")
                        ivr_watch_task = asyncio.create_task(_ivr_watch())
                    # Optional immediate outbound/inbound greeting audio (barge-in cancellable)
                    elif self.greeting_audio is not None:
                        g_bytes, g_rate = self.greeting_audio
                        state.cancel_playback.clear()
                        playback_task = asyncio.create_task(
                            self._send_audio_8k(writer, state, g_bytes, g_rate)
                        )
                    continue

                if kind == KIND_HANGUP:
                    state.hangup_received = True
                    state.active = False
                    await _stop_playback()
                    break

                if kind == KIND_DTMF and payload:
                    digit = payload[:1].decode("ascii", errors="ignore")
                    state.dtmf_digits.append(digit)
                    if digit == "0" and state.ivr is not None:
                        state.ivr.transferred()
                        if state.ivr_phase == "MENU":
                            state.ivr_phase = "TRANSFERRED"
                    elif state.ivr is not None:
                        decision = state.ivr.on_digit(digit)  # stray keys after the choice are ignored
                        if decision.action != "ignore":
                            await _stop_playback()  # DTMF barge-in on the menu
                            await _apply_ivr(decision)
                        continue
                    if digit == "0" and not state.human_transfer_requested:
                        state.human_transfer_requested = True
                        await _stop_playback()
                        if self.on_human_transfer is not None:
                            try:
                                state.transfer_result = await self.on_human_transfer(state)
                            except Exception as exc:  # noqa: BLE001
                                state.transfer_result = {"transferred": False, "error": str(exc)}
                    continue

                if kind == KIND_AUDIO_8K and payload:
                    state.frames_in += 1
                    if state.ivr_phase in ("MENU", "DISCLOSURE", "TRANSFERRED"):
                        continue  # nothing the caller says is processed before the disclosure in their language
                    rms = self._frame_rms(payload)
                    if rms >= self.energy_threshold:
                        if playback_task is not None and not playback_task.done():
                            if state.turn_answered:
                                # Real barge-in: caller speaks while the AI is playing -> cancel playback immediately.
                                await _stop_playback()
                            else:
                                # Still thinking: the caller only paused mid-sentence. Keep the turn running; the
                                # fragments are merged when this one commits (see below).
                                state.caller_resumed = True
                        speaking = True
                        silence_run = 0
                        if len(speech_buf) + len(payload) <= self.max_utterance_bytes:
                            speech_buf.extend(payload)
                    elif speaking:
                        silence_run += 1
                        if len(speech_buf) + len(payload) <= self.max_utterance_bytes:
                            speech_buf.extend(payload)
                        if silence_run >= self.silence_frames_to_commit:
                            utterance_16k = resample_pcm16(bytes(speech_buf), 8000, 16000)
                            speech_buf.clear()
                            speaking = False
                            silence_run = 0
                            if self.turn_handler and utterance_16k:
                                if (playback_task is not None and not playback_task.done() and not state.turn_answered
                                        and state.call_uuid not in _COMMITTED_TURNS):
                                    # The previous fragment has not been answered (nothing committed, nothing said):
                                    # answer the whole utterance once instead of losing its first part.
                                    utterance_16k = state.inflight_utterance + utterance_16k
                                await _stop_playback()
                                state.cancel_playback.clear()
                                state.inflight_utterance = utterance_16k
                                state.turn_answered = False
                                _COMMITTED_TURNS.discard(state.call_uuid)
                                state.caller_resumed = False
                                playback_task = asyncio.create_task(_run_turn_and_play(utterance_16k))
        finally:
            if current_task is not None:
                self._handler_tasks.discard(current_task)
            self._writers.discard(writer)
            state.active = False
            keepalive_task.cancel()
            if ivr_watch_task is not None:
                ivr_watch_task.cancel()
            if selection_tasks:  # the language record is part of the call record: let it land
                await asyncio.wait(selection_tasks, timeout=5.0)
            _COMMITTED_TURNS.discard(state.call_uuid)
            if lease_task is not None and not lease_task.done():
                lease_task.cancel()
                try:
                    await lease_task
                except asyncio.CancelledError:
                    pass
            if self.admission is not None and state.admission_granted:
                try:
                    await self.admission.release(state.tenant_id, state.call_uuid)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed to release call admission for %s: %s", state.call_uuid, exc)
            await _stop_playback()
            if self.on_call_end is not None and getattr(state, "call_uuid", None) and \
                    (state.admission_granted or self.admission is None):
                reason = ("TRANSFERRED" if state.human_transfer_requested and (state.transfer_result or {}).get("transferred")
                          else "COMPLETED" if getattr(state, "hangup_received", False) else "DISCONNECTED")
                try:  # never block or fail connection teardown on analysis
                    asyncio.get_running_loop().create_task(self.on_call_end(state.call_uuid, state.tenant_id, reason))
                except Exception as exc:  # noqa: BLE001
                    logger.warning("call-end hook not scheduled for %s: %s", state.call_uuid, exc)
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass


async def _record_sip_transcripts(db, tenant_id: str, sess, utterance: str, turn_res: dict, language: str) -> None:
    """Persist the turn like the Voice WebSocket path does (customer + agent, redacted text), so SIP calls are
    reviewable by post-call analysis and coaching. Same transaction as the turn itself."""
    from src.backend.models.entities import VoiceTranscript
    idx = int(sess.turns_count or 0) + 1
    redacted = turn_res.get("redacted_transcript") or utterance
    db.add(VoiceTranscript(tenant_id=tenant_id, session_id=sess.session_id, turn_index=idx, speaker_type="USER",
                           raw_text=redacted, redacted_text=redacted, language=language))
    reply = (turn_res.get("agent_response") or "").strip()
    if reply:
        db.add(VoiceTranscript(tenant_id=tenant_id, session_id=sess.session_id, turn_index=idx, speaker_type="AGENT",
                               raw_text=reply, redacted_text=reply, language=language))
    sess.turns_count = idx
    await db.flush()


def build_selia_audiosocket_turn_handler(
    *,
    language: str = "fr-FR",
    session_factory=None,
) -> TurnHandler:
    """
    Connects AudioSocketServer directly to Selia's live voice pipeline (Task 03):
      8kHz->16kHz PCM16 -> SpeechToTextEngine (faster-whisper)
      -> VoiceSessionService + CustomerVoiceAgent (18-role ecosystem + Qwen + Tools + OutputGuard)
      -> StreamingTTSSynthesizer (Piper) -> 8kHz PCM16 back to Asterisk RTP.
    """
    default_language = language
    from src.ai.output_guard import EvidenceEnvelope
    from src.backend.core.database import AsyncSessionLocal, bind_tenant_context
    from src.backend.voice.customer_agent import CustomerVoiceAgent
    from src.backend.voice.service import VoiceSessionService
    from src.backend.voice.speech_engines import SpeechToTextEngine, resample_pcm16
    from src.backend.voice.streaming_tts import StreamingTTSSynthesizer

    factory = session_factory or AsyncSessionLocal
    synth = StreamingTTSSynthesizer(max_queue_size=4)

    async def _handler(call_uuid: str, tenant_id: str, pcm16_16k: bytes, language: Optional[str] = None) -> Tuple[bytes, int]:
        # A language chosen in the IVR is locked for ASR (Whisper skips detection), the agent and TTS.
        locked = language
        hint = locked or default_language
        tr = await asyncio.to_thread(SpeechToTextEngine.transcribe, pcm16_16k, 16000, hint)
        if locked:
            tr.language = locked
        utterance = (tr.text or "").strip()
        if not utterance:
            return b"", 16000

        async with factory() as db:
            # Tenant comes from server-side routing; bind it so PostgreSQL RLS (FORCE) accepts the writes.
            await bind_tenant_context(db, tenant_id)
            svc = VoiceSessionService(db)
            sess_id = f"sip_{call_uuid[:16]}"
            sess = await svc.get_session(tenant_id, sess_id)
            if not sess:
                sess = await svc.create_session(
                    tenant_id=tenant_id,
                    voice_mode="CUSTOMER",
                    channel_type="SIP",
                    caller_identifier=f"sip:{call_uuid[:8]}",
                    language=tr.language or hint,
                    recording_consent=False,
                    session_id=sess_id,
                )
            agent = CustomerVoiceAgent(db, tenant_id)
            try:
                turn_res = await agent.process_turn(
                    session_id=sess.session_id,
                    user_utterance=utterance,
                    is_caller_verified=bool(sess.is_caller_verified),
                    language=tr.language or hint,
                )
                await _record_sip_transcripts(db, tenant_id, sess, utterance, turn_res, tr.language or hint)
                await db.commit()
                mark_turn_committed(call_uuid)
            except PromptInjectionDetectedError:
                # Blocked before any model or tool ran; the caller still hears a safe, localized answer
                # instead of silence (nothing was executed, nothing is committed).
                await db.rollback()
                turn_res = {"agent_response": injection_refusal(tr.language or hint), "verified_prices": {}}

        reply_text = (turn_res.get("agent_response") or "").strip()
        if not reply_text:
            return b"", 16000

        # Stream through StreamingTTSSynthesizer (verified sentence-by-sentence)
        async def _verified_tokens():
            yield reply_text

        # Sentence-streamed reply: a producer synthesizes sentence by sentence into a queue while the bridge plays
        # what is ready, so the caller hears sentence 1 while sentence 2 is synthesized (measured: first sentence
        # ~0.4-1.2 s vs ~1.2-2.8 s for the whole reply, ssi_latency_breakdown.json).
        queue: asyncio.Queue = asyncio.Queue()
        lang = tr.language or hint

        async def _produce() -> None:
            try:
                async for ch in synth.stream_audio(
                    _verified_tokens(),
                    language=lang,
                    evidence=EvidenceEnvelope(
                        tenant_id=tenant_id,
                        verified_prices=dict(turn_res.get("verified_prices") or {}),
                    ),
                    tenant_id=tenant_id,
                    profile="customer_sales_agent",
                ):
                    pcm = ch.wav_bytes[44:] if ch.wav_bytes[:4] == b"RIFF" else ch.wav_bytes
                    await queue.put((pcm, ch.sample_rate))
            except Exception as exc:  # noqa: BLE001 - the caller keeps the sentences already played
                logger.warning("AudioSocket reply synthesis failed for %s: %s", call_uuid, exc)
            finally:
                await queue.put(None)

        producer = asyncio.create_task(_produce())

        async def _chunks():
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        return
                    yield item
            finally:
                if not producer.done():
                    producer.cancel()

        return _chunks()

    return _handler

