# C03/C04 — ElevenLabs Speech Provider Integration (Priority A)

- **Date:** 2026-12-16 · **Branch:** `feat/selia-commercial-production`
- **Status:** adapter + gating + metering + resilience **PASS (hermetic, 22/22)**; live provider path **PASS (bounded, synthetic text)**; production activation **BLOCKED on owner** (data-processing approval, voice selection, native-speaker review).

## Architecture decision
ElevenLabs is an external **speech provider only**. Agents, ClaimVerifier/OutputGuard, tools and telephony remain Selia's (no ElevenAgents).
`src/backend/voice/tts_providers.py` → `SpeechSynthesisService` routes ElevenLabs (preferred) → Piper (local fallback). Faster-Whisper stays the ASR; ElevenLabs STT was **not** evaluated (PLANNED, only if Darija ASR quality justifies it).
Call sites routed: `StreamingTTSSynthesizer` (async, cancellable), `MultilingualVoiceEngine.synthesize_speech` (REST/WebSocket voice turns, customer + manager), AudioSocket/SIP bridge (mixed-rate replies resampled to a single rate).

## Model selection (evidence: authenticated `GET /v1/models`, 2026-12-16)
| Model | TTS | Languages | Credit multiplier | Note |
|---|---|---|---|---|
| `eleven_v4_turbo` (**selected**) | yes | 129 incl. ar, fr, en | 0.5 | Owner-proposed ID **exists** on the account; "optimized for low latency" |
| `eleven_flash_v2_5` | yes | 32 incl. ar, fr, en | 0.5 | Documented alternative; 419 ms TTFB on one sample (inconclusive) |
| `eleven_v4` | yes | 129 | 1.0 | Higher cost, no latency advantage |
No model advertises Moroccan Darija (`ary`); `ar` is the closest code. Neither v4 model supports `style` / `speaker_boost` → those are never sent.

## Measured (bounded; ~700 synthetic characters total, `eleven_v4_turbo`, `pcm_16000`, HTTP streaming)
- Provider TTFB from this laptop: **149–269 ms** warm (first cold TLS call 1,000 ms); full short-sentence audio 387–639 ms. Streaming pipeline (3 sentences incl. claim-gate replacement): first audio 689 ms after start.
- **These are provider latencies, not end-to-end telephone latency** (no SIP leg measured with ElevenLabs yet — NOT TESTED).
- Evidence: `evidence/commercial/c03_elevenlabs_live_validation.json` (no credential, no real customer data).

## Controls implemented (all unit-tested)
Server-side `SecretStr` key · fail-closed customer-data gate (`ELEVENLABS_CUSTOMER_DATA_APPROVED`) · circuit breaker (fatal 401/402/403 → 10× cooldown, single half-open probe) · bounded retries with jitter · per-request deadline · non-blocking concurrency admission (overflow served by Piper, never queued) · in-flight duplicate coalescing (billed once) · per-tenant + global daily character quotas (reserve/commit/release) · barge-in cancels the HTTP stream and releases quota · ClaimVerifier verified to run **before** any text reaches the provider.
**Metering is ESTIMATED** (characters × published multiplier). Actual charges/credits are **not observable**: the key lacks `user_read`.

## Voice profiles (8, initial heuristics — listening review NOT DONE)
customer_sales_agent, b2c_retail, b2c_consultative, b2b_sales, negotiation, customer_support, manager_copilot, customer_retention (stability / similarity_boost / speed only). Voice IDs come from `ELEVENLABS_VOICE_ID` / `ELEVENLABS_VOICE_MAP_JSON`; no voice cloning. The account currently exposes 21 premade voices, all English-labelled.

## Open items / owner decisions
1. **BLOCKED (owner):** verify ElevenLabs data-processing, retention (zero-retention is enterprise-only; default retains history) and commercial licence for the plan, then set `ELEVENLABS_CUSTOMER_DATA_APPROVED=true`.
2. **BLOCKED (owner):** choose `ELEVENLABS_VOICE_ID` (`.env` has none) and `TTS_PROVIDER=elevenlabs` to activate; default stays `piper`.
3. **NOT TESTED:** native-speaker review of French, Arabic, Darija (Arabic-script Darija is sent as `ar` and flagged *approximate*), code-switching, Arabizi, names, dirhams, phone numbers.
4. **PLANNED:** sub-sentence frame emission, WebSocket multi-context streaming, PostgreSQL usage ledger with RLS, telephone end-to-end latency with ElevenLabs, 8 kHz µ-law output for the SIP leg.

## Follow-up (2026-12-16, second pass)
- **Cancellation:** the "1 chunk after cancellation" in the first live run was the chunk received *before* `cancel.set()` (the script cancelled after receiving it). New test `test_no_chunk_is_yielded_after_cancel_even_if_consumer_keeps_iterating`: a consumer that keeps iterating after cancelling receives **0** further chunks and the in-flight HTTP stream is closed. **Provider cancellation is not audible interruption:** audio already written to the AudioSocket/RTP leg is stopped by the bridge's playback cancellation (measured 300.9 ms with Piper in C05); audible barge-in with ElevenLabs is **NOT TESTED**.
- **Quotas across workers/restarts:** the process-local meter did not hold across workers or restarts. New `SharedQuotaTTSUsageMeter` (default, `ELEVENLABS_QUOTA_BACKEND=redis`): atomic Lua reservation on tenant-namespaced daily Redis keys; fail-closed to Piper when Redis is down. Verified on live Redis with two independent service instances (`test_shared_quota_on_live_redis_holds_across_service_instances`). Remaining gap: a Redis flush resets the day; PostgreSQL usage ledger **PLANNED**.
- **Voice audition:** `config/voice/elevenlabs_audition.json` + `scripts/elevenlabs_voice_audition.py` (dry-run by default; `--execute --budget-chars N` required). 5 premade candidates provider-verified for en+fr+ar (Sarah, Matilda, Alice, Chris, George); Bella (used for validation) is verified for English only and excluded. 8 phrases (FR names/places, dirhams, phone, quote ref; EN objection; MSA; Darija; FR–Darija code-switch; Arabizi). Full plan = 4,020 chars (~2,010 estimated credits). **No paid audition generated** — credits are not observable with this key. Owner selects the voice.
