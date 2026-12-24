"""
Safe Sentence-Level Incremental Streaming LLM-to-TTS Pipeline (Task 08 / Phase C04).

Guarantees:
- Incremental sentence segmentation from streamed LLM tokens.
- OutputGuard / ClaimVerifier gate BEFORE any sentence is synthesized to audio:
  unverified commercial claims (prices, stock, discounts, payment status) are NEVER spoken.
- Bounded asyncio.Queue(maxsize=4) for backpressure and strict sequence ordering.
- Instant barge-in / disconnect cancellation via asyncio.Event (cancels pending synthesis
  and prevents stale audio frames from playing).
- Real time-to-first-audio and complete-audio telemetry.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from typing import AsyncIterator, Optional

from src.ai.output_guard import ClaimVerifier, EvidenceEnvelope
from src.backend.voice.speech_engines import SpeechEngineUnavailableError
from src.backend.voice.speech_normalizer import normalize_for_speech
from src.backend.voice.tts_providers import DEFAULT_PROFILE, PROVIDER_PIPER, get_speech_service

logger = logging.getLogger("SalesAI.StreamingTTS")

_SENTENCE_END = re.compile(r"(?<=[.!?؟\n])\s+")
# A clause ends at punctuation followed by a space, so "1,5" or "12:30" is never cut.
_CLAUSE_END = re.compile(r"(?<=[,;:،؛])\s+")
MIN_CLAUSE_CHARS, MIN_REST_CHARS = 18, 15


def split_first_clause(sentence: str) -> list[str]:
    """[first clause, rest] when both are long enough to sound natural alone, else [sentence] (C16)."""
    for m in _CLAUSE_END.finditer(sentence):
        if m.start() >= MIN_CLAUSE_CHARS:
            return [sentence[:m.start()], sentence[m.end():]] if len(sentence) - m.end() >= MIN_REST_CHARS else [sentence]
    return [sentence]


@dataclass
class SynthesizedAudioChunk:
    seq: int
    sentence: str
    wav_bytes: bytes
    sample_rate: int
    voice_name: str
    tts_ms: float
    elapsed_since_start_ms: float
    is_final: bool = False
    provider: str = "piper"
    ttfb_ms: Optional[float] = None  # provider time-to-first-byte (NOT end-to-end telephone latency)
    fallback_reason: Optional[str] = None


async def segment_sentences(
    token_stream: AsyncIterator[str],
    *,
    min_chars: int = 18,
    cancel_event: Optional[asyncio.Event] = None,
) -> AsyncIterator[str]:
    """Yields complete sentences incrementally from an async token stream."""
    buf = ""
    async for token in token_stream:
        if cancel_event and cancel_event.is_set():
            return
        if not token:
            continue
        buf += token
        while True:
            match = _SENTENCE_END.search(buf)
            if not match:
                break
            candidate = buf[: match.start()].strip()
            rest = buf[match.end() :]
            if len(candidate) >= min_chars:
                yield candidate
                buf = rest
            else:
                break
    tail = buf.strip()
    if tail and not (cancel_event and cancel_event.is_set()):
        yield tail


class StreamingTTSSynthesizer:
    """
    Producer-consumer streaming TTS pipeline with bounded queue, OutputGuard claim
    verification before speech, and instant cancellation on barge-in/disconnect.
    """

    def __init__(self, *, max_queue_size: int = 4):
        self.max_queue_size = max(1, max_queue_size)

    async def stream_audio(
        self,
        token_stream: AsyncIterator[str],
        *,
        language: str = "fr-FR",
        evidence: Optional[EvidenceEnvelope] = None,
        cancel_event: Optional[asyncio.Event] = None,
        tenant_id: str = "-",
        profile: str = DEFAULT_PROFILE,
        synthetic: bool = False,
    ) -> AsyncIterator[SynthesizedAudioChunk]:
        speech = get_speech_service()
        cfg = getattr(speech, "cfg", None)
        split_first = (getattr(cfg, "tts_first_clause_split", False)
                       and getattr(cfg, "tts_provider", PROVIDER_PIPER) == PROVIDER_PIPER)
        started = time.perf_counter()
        cancel = cancel_event or asyncio.Event()
        queue: asyncio.Queue[Optional[SynthesizedAudioChunk]] = asyncio.Queue(maxsize=self.max_queue_size)
        producer_error: list[BaseException] = []

        async def _producer() -> None:
            seq = 0
            prev_sentence = ""
            try:
                async for sentence in segment_sentences(token_stream, cancel_event=cancel):
                    if cancel.is_set():
                        break
                    # Task 09 Safety gate: verify BOTH the standalone sentence AND a rolling
                    # 2-sentence window so claims split across punctuation cannot bypass OutputGuard.
                    is_valid, violations = ClaimVerifier.verify(sentence, evidence)
                    if is_valid and prev_sentence:
                        is_valid_win, win_violations = ClaimVerifier.verify(
                            f"{prev_sentence} {sentence}", evidence
                        )
                        if not is_valid_win:
                            is_valid = False
                            violations = win_violations
                    if not is_valid:
                        logger.warning(
                            "StreamingTTS blocked unverified claim in sentence seq=%d: %s",
                            seq,
                            [v.violation_type for v in violations],
                        )
                        sentence = (
                            "Je dois vérifier ces informations commerciales auprès de notre système "
                            "avant de vous les confirmer."
                        )
                    prev_sentence = sentence
                    spoken_sentence = normalize_for_speech(sentence, language)
                    # Verified and normalised as a whole above; only the synthesis is split, and only for local Piper
                    # (a remote provider would be billed and rate-limited for two requests).
                    parts = split_first_clause(spoken_sentence) if seq == 0 and split_first else [spoken_sentence]
                    stopped = False
                    for part in parts:
                        t_tts0 = time.perf_counter()
                        try:
                            # ElevenLabs when approved/available, Piper otherwise; cancelled -> None.
                            result = await speech.synthesize_async(
                                part, language, tenant_id=tenant_id, profile=profile,
                                synthetic=synthetic, cancel_event=cancel,
                            )
                        except SpeechEngineUnavailableError as exc:
                            logger.warning("StreamingTTS engine unavailable on seq=%d: %s", seq, exc)
                            stopped = True
                            break
                        if result is None or cancel.is_set():
                            stopped = True
                            break
                        wav, rate, voice_name = result.as_tuple()
                        t_tts = (time.perf_counter() - t_tts0) * 1000.0
                        chunk = SynthesizedAudioChunk(
                            seq=seq,
                            sentence=sentence if len(parts) == 1 else part,
                            wav_bytes=wav,
                            sample_rate=rate,
                            voice_name=voice_name,
                            tts_ms=round(t_tts, 1),
                            elapsed_since_start_ms=round((time.perf_counter() - started) * 1000.0, 1),
                            provider=result.provider,
                            ttfb_ms=result.ttfb_ms,
                            fallback_reason=result.fallback_reason,
                        )
                        await queue.put(chunk)
                        seq += 1
                    if stopped:
                        break
            except BaseException as exc:  # noqa: BLE001
                producer_error.append(exc)
            finally:
                await queue.put(None)

        task = asyncio.create_task(_producer())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                if cancel.is_set():
                    break
                yield item
        finally:
            cancel.set()
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            if producer_error and not isinstance(producer_error[0], asyncio.CancelledError):
                raise producer_error[0]
