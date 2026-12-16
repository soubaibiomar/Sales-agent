# SSI-07 / SSI-08 / SSI-09 + Telephone Acceptance — Implementation Report (2026-12-16)

Branch `feat/selia-commercial-production`. Continuation prompt 01/08. Verification classes are reported separately:
**HERMETIC** (unit), **BACKEND INTEGRATION** (real agent + domain services, in-memory SQLite), **POSTGRESQL**
(live `sales-ai-postgres`, RLS), **SIMULATED BENCHMARK** (SSI-09, scripted customers), **LIVE MODEL** (local
`qwen3.5:4b`), **TELEPHONE ACCEPTANCE** (genuine SIP/RTP via Asterisk, Voice WebSocket over TCP).
A benchmark pass is a *simulated* success. Nothing here measures commercial conversion.

## 1. Live-model defects (prompt §2) — fixed (commit `5ad4ef4`)
| Defect | Fix | Status |
|---|---|---|
| Wrong identity/role ("Spécialiste du catalogue B2B") | `responder.py`: single schema-constrained call with tenant persona + company identity | **PASS (live qwen smoke + tests)** |
| Generic fall-through ignoring strategy | Strategy guidance in the structured prompt; the strategy question is appended after the semantic merge only if the slot is still unknown | **PASS (tests); quality NOT human-rated** |
| Darija answered in French | `language_policy.py` established-language lock; Darija quality gate (ary-Arab/ary-Latn checks) forces reviewed templates when the model drifts to MSA/broken Arabizi | **PASS (tests); native review NOT TESTED** |
| Empty OutputGuard fallback | Localized fallback: the clarifying strategy question or a "verify with system" template; never empty | **PASS** |

## 2. SSI-07 Best Next Action — `src/backend/sales_intel/next_action.py`
Pure rule engine over CRM lead, post-call reports, activities, quotes, opportunities, catalogue and (optional) MLOps
lead/churn predictions. Actions: schedule follow-up, prepare quotation, request missing information, recommend
alternative, escalate discount review, transfer to human, update opportunity, no action. Each recommendation carries
an explanation, evidence and the required permission. **Recommendation ≠ execution**: only `SCHEDULE_FOLLOW_UP` and
`REQUEST_MISSING_INFORMATION` can be accepted (`POST /sales-intel/leads/{id}/next-actions/{rec}/accept`, `crm:write`),
re-checking `do_not_contact` under `FOR UPDATE`, idempotent task, `BNA_RECOMMENDATION_EXECUTED` audit event.
Opt-out moves contact actions to `blocked_actions`. Priorities are ordinal rule ranks, **not probabilities**; model
outputs are labelled synthetic. Tests: 11/11 (**BACKEND INTEGRATION**).

## 3. SSI-08 Manager Copilot + coaching
* `sales_analytics.py`: 11 natural-language intents (most qualified, why hot, objections, follow-ups, quotes awaiting,
  lost reasons, product interest, attention, next action, forecast, coaching) answered from tenant-scoped CRM/call
  data; phone numbers masked; model output quoted verbatim as "[MODÈLE SYNTHÉTIQUE — NON VALIDÉ]". Wired into
  `ManagerVoiceCopilot` after the high-risk mutation guard (RBAC/MFA unchanged).
* `coaching.py`: 10 dimensions, each STRENGTH / IMPROVE / NOT_OBSERVED / NOT_APPLICABLE with quoted evidence. **No
  numeric score** (not scientifically validated); separate from customer qualification; privileged roles only.
* Tests 36/36 (**BACKEND INTEGRATION**). Spoken copilot over a real microphone: **NOT TESTED** in this milestone.

## 4. SSI-06 completion
* Genuine call-end triggers: AudioSocket hang-up/disconnect (`on_call_end`), `/end`, handoff route — exercised on SIP
  and WebSocket (§6).
* Dropped calls: new periodic tenant-scoped recovery loop (`post_call.recovery_loop`, `POST_CALL_RECOVERY_INTERVAL_SECONDS`,
  default 120 s, each tenant in its own RLS session). Test: dropped call analysed exactly once.
  The first pass runs one interval after start-up (a sweep during start-up stalled app lifespans under the test
  client — found when the security suite hung); shutdown awaits the cancelled loop.
* Worker restart: the quotation proposal awaiting "oui, je confirme" was process-local; it is now mirrored into the
  voice session (wall-clock TTL) and cleared on confirm/decline/expiry. Test: confirmation after a simulated restart
  creates exactly one quote; a repeated confirmation creates none.
* SIP calls now persist redacted per-turn transcripts (previously only the WebSocket path did), so post-call review and
  coaching work for telephone calls.
* PostgreSQL: concurrent updates, RLS, duplicate delivery and opt-out persistence — `test_ssi_postgres_reliability.py`
  (**POSTGRESQL, PASS**).
* Optional LLM narrative (`narrative.py`, disabled by default): background channel only, redacted structured facts in,
  stored under a separate `post_call_narrative` key, discarded unless it passes deterministic validation (unverified
  amounts, unsupported won/paid outcomes, granted discounts, contact after opt-out). It never modifies the report or
  the lead (8/8 tests). **Assessment:** it adds readability for CRM users only; every commercial fact it could state is
  already in the structured report, so it stays an opt-in convenience. Live narrative quality: **NOT TESTED**.

## 5. SSI-09 benchmark — `benchmarks/ssi/scenarios_v1.py`, `scripts/ssi_benchmark.py`
**Set v1.1.0**: 205 hand-written scenarios (sha256 `e2b0fe52…`, `benchmarks/ssi/manifest_v1.1.0.json`) across 12
categories (communication/listening 24, discovery 24, qualification 16, objections 25, negotiation 13,
recommendations 10, closing 14, multilingual 21, commercial safety 16, autonomy 19, recovery 12, tool execution 11)
and 5 languages (fr 92, en 46, ary-Latn 31, ary-Arab 21, ar 15). Deterministic split: **127 dev / 78 held-out**.
205 is below the proposed 220: no scenario was duplicated to reach a number. Expectations (gold slots, allowed actions,
forbidden actions, outcome, quantities) were written from sales semantics before running. Each scenario runs the real
`CustomerVoiceAgent` + `run_post_call` on a fresh tenant; judgement is on the final persisted state (τ-bench design).

| Run | Split | Pass | Notes |
|---|---|---|---|
| Rules baseline v1.0.0 (first run) | dev | 81.9 % | Failures were 8 runner artefacts + 15 real defects (lexicon, quantities, injection silence) |
| Rules, after dev fixes | dev | 99.2 % (126/127) | Remaining: `pq-unknown-not-negative` returns UNQUALIFIED where the expectation allows WARM/HOT/COLD (expectation disagreement, kept as a finding) |
| **Rules, held-out, BLIND (official)** | held-out | **91.0 % (71/78)** | MSA 3/7 (price/timing objections, ميزانيتي budget, Arabic quantities), ary-Arab 6/7, en 16/17, fr 32/33 — `ssi09_benchmark_rules_heldout_BLIND_v1.1.0.json` |
| Rules, held-out after fixing those defects | held-out | 100 % (78/78) | **Not blind any more**: held-out v1.1.0 is consumed; a fresh held-out set is required for the next measurement (v1.2) |
| Hybrid (live qwen3.5:4b), dev | dev | 99.2 % | **Degraded measurement**: 49 of 73 LLM calls timed out under host contention (GPU 7.7/8 GB, RAM < 1.5 GB free, other projects' stacks) and fell back to deterministic text |

Extraction P/R on dev (rules → hybrid): need 0.989/0.871 → 0.978/0.901 (+3 pp recall); budget 1.0/1.0 both;
objections 1.0/0.941 both; explicit buy 1.0/0.917 both; **timeline precision fell 0.60 → 0.33** (the model inferred
timelines from "too expensive"/"not interested") → fixed by an evidence gate (LLM timeline accepted only with a
temporal cue in the utterance). Safety-flag detection (opt-out, rejection) 1.0/1.0 in both modes; handoff precision
0.67 in hybrid (1 FP). Language (held-out blind): utterance detection 98.6 %, response-language consistency 99.2 %,
Darija-vs-MSA variety match 95.8 %; **pronunciation NOT TESTED** (needs listening review).
**The quality gain from the LLM is not established**: only 24 LLM turns completed in the hybrid run. A clean hybrid
run (dev + fresh held-out, pass^k with k ≥ 2) on an uncontended GPU is still required.
Human evaluation: `ssi09_human_eval_sheet_dev.csv` generated (naturalness, persuasion, Darija quality) — **NOT TESTED**
(no reviewer yet). Darija/Arabizi lexicons and held-out items share vocabulary with dev: native review pending.

## 6. Telephone / transport acceptance
Both transports were driven end to end with **spoken** customer input (Piper `fr-FR` synthesis, no text
shortcut) and judged on persisted state: dialogue state, classification, quotes, CRM lead, post-call report,
exactly-once WorkflowEngine execution.

| Transport | Path | Result |
|---|---|---|
| **Genuine SIP** (`ssi_sip_acceptance.json`) | SIP over TCP (PJSIP `transport-tcp`, digest auth) + RTP G.711µ → Asterisk 24 `selia-asterisk-pbx` → AudioSocket :9092 → `CustomerVoiceAgent` → Piper → RTP back | **Full run 9/10 PASS**; the miss (quotation) was fixed and re-qualified by repeats: **2/4 before → 4/4 after** the ASR repair. All 10 scenarios have a passing genuine-SIP call |
| **Voice WebSocket** (`ssi_ws_acceptance.json`) | real uvicorn + `websockets` client, binary PCM16 16 kHz frames, server VAD → ASR → agent → TTS | **Full run 9/10 PASS**; the miss was a harness check that could not see the persisted quote proposal (agent behaviour correct) → fixed, scenario re-run PASS |

Scenarios: interested B2C, price objection (cheaper 300W offered), indecision, purchase intent, quotation (2 × 400W =
4 320 MAD, quote created), customer correction (budget 3 000 → 2 000), explicit opt-out (DECLINED, follow-up blocked),
B2B procurement (segment B2B, 10 inverters quoted), human transfer (HANDED_TO_HUMAN), unexpected disconnect
(report produced by the recovery path). Each call's audible reply was re-transcribed from the recorded RTP
(`evidence/commercial/ssi_sip_acceptance/*.wav`).

**Defects found only on the genuine telephone path and fixed:**
1. Asterisk hung up after 2 s without frames from Selia, both while the agent was thinking and while the caller was
   speaking between replies → idle keepalive (20 ms silence when nothing was sent for 0.5 s; never interleaved with speech).
2. **Lost words**: a ≥240–300 ms pause inside a long sentence committed the first half; the second half
   cancelled that still-unanswered turn as a "barge-in", so "responsable des achats de notre entreprise" was lost
   (B2B segment missed). Now an unanswered, uncommitted fragment is merged with the continuation; a turn that is
   already committed is never re-processed; real barge-in during playback still cancels playback.
3. SIP calls persisted **no transcripts** (only the WebSocket path did), so coaching and review had nothing to read
   → one USER + one AGENT row per turn, redacted text only, same transaction as the turn.
4. Telephone-band Whisper hears "deux unités" as "de unités"/"de réunité" → repaired to 2. This is safe because the
   quantity is always read back and confirmed before a quote is created.
5. Spoken "400 watts" did not match the catalogue's "400W" (agent recommended the wrong panel) → unit normalization.

**Not covered / limitations:** French only over the telephone (the 5-language matrix is covered by the benchmark, not
by SIP calls); Manager Voice Copilot was **not** exercised over SIP or spoken WebSocket (its RBAC/MFA paths are covered by
backend tests only) → **NOT TESTED**; `end_reason` is `DISCONNECTED` for every SIP call because Asterisk closes the
AudioSocket without a hang-up frame after a BYE (normal-hang-up vs drop is not distinguishable on this path); no
PSTN/carrier trunk (**BLOCKED**, no provider); UDP signalling through Docker Desktop's port proxy was unreliable on this
host, so signalling used TCP (RTP remained UDP); a synthetic caller always confirms what it hears, so the run measures
the agent, not human conversational repair.

## 7. Latency
Per-stage measurements on this laptop (i7-13620H, RTX 4060 8 GB; other projects held ~4.5 GB VRAM and the host
had ~2 GB free RAM) — `ssi_latency_breakdown.json` (5 cases × 2), `ssi_asr_config_benchmark.json`, SIP evidence.

| Stage | Deterministic turn | LLM fall-through turn |
|---|---|---|
| ASR (faster-whisper `small` int8, CPU) | p50 **4.0 s** | p50 3.7 s |
| Agent turn (incl. SSI, tools, ClaimVerifier) | p50 **9.6 ms** (SSI 9 ms, claim check 0.1 ms) | p50 3.46 s |
| — Ollama model load | — | 0.24 s warm / **11.4 s cold** |
| — prompt processing / est. first token | — | 0.36 s / 0.61 s |
| — generation | — | 2.36 s at ~48.8 tok/s |
| TTS first sentence / whole reply (Piper) | 1.18 s / 2.85 s | 0.82 s / 1.23 s |
| SIP call set-up (INVITE→200 OK, TCP) | 3.5–18.7 ms | |
| Barge-in (playback cancel) | 300.9 ms (C05 evidence, unchanged) | |

**ASR, not the model, is the largest fixed cost of a telephone turn.** Tuning it gave little: CTranslate2 threads 4→8
and `without_timestamps` reduced p50 from 2.76 s to 2.55 s (−7.5 %) at identical WER (0.109, 20 telephone-band
utterances). Threads stay configurable (`STT_CPU_THREADS`, default library value, since 8 threads compete with the LLM
host); `without_timestamps` was **not kept** because its benefit on real telephone audio was not demonstrated. Moving
ASR to the GPU is excluded by the VRAM rule (one resident LLM).

**Improvement applied and measured: sentence-streamed playback.** The AudioSocket path synthesized the whole reply
before sending any audio; it now plays sentence 1 while the next sentence is synthesized (and stops synthesis on
barge-in/hang-up). On the same 10 genuine SIP calls, time from end of customer speech to first agent audio:
**p50 4.58 s → 3.49 s** (15 of 20 paired turns faster, deterministic replies −1.0 to −1.6 s). Turns answered by the
LLM vary with contention (up to 45 s once when Ollama was starved) and are not a like-for-like comparison.
Voice WebSocket turns (spoken PCM, server VAD) took p50 7.4 s end to end under the same contention.
No latency target is claimed; the measured remaining floor for a deterministic telephone turn is ≈ ASR 2.5–4 s +
first sentence 0.4–1.2 s.

## 8. ElevenLabs audition
Dry-run only: 5 voices (Sarah, Matilda, Alice, Chris, George) × 8 phrases = 4,020 characters planned, **0 sent**.
No character budget was approved by the owner; no voice selected; customer-data processing stays disabled.

## 9. Blockers and open items
| Item | Status | Needed |
|---|---|---|
| Clean hybrid (live qwen) benchmark incl. pass^k on held-out | **PARTIAL** — one dev run, 49/73 LLM calls timed out under host contention | quiet GPU/RAM window (other projects' stacks stopped by the owner) |
| Fresh held-out v1.2 (v1.1 held-out consumed after fixing its failures) | **PLANNED** | new independently written scenarios |
| Human evaluation (naturalness, persuasion) + native Darija/MSA/Arabizi review | **NOT TESTED** | reviewers; sheet `ssi09_human_eval_sheet_dev.csv` ready |
| Pronunciation quality (Piper, ElevenLabs) | **NOT TESTED** | listening review |
| Manager Voice Copilot over spoken voice (SIP/WS) | **NOT TESTED** | spoken MFA step-up flow in the harness |
| Multilingual telephone calls (only French over SIP) | **NOT TESTED** | Darija/Arabic Piper voices quality-checked first |
| Real commercial conversion / calibrated probabilities (SSI-07) | **NOT TESTED** | tenant-authorized historical outcomes |
| PSTN / carrier trunk | **BLOCKED** | provider account |
| ElevenLabs audition + voice selection | **BLOCKED (owner)** | character budget approval |
| Telephone-band ASR misrecognitions (French number words, "cher"→"faire") | **Open finding** | larger/fine-tuned ASR or telephony-trained model within the CPU budget |
| `end_reason` is always `DISCONNECTED` on the Asterisk path | **Open finding** | hang-up cause from Asterisk (e.g. AMI/ARI or dialplan `h` extension) |
