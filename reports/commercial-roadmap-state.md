# Selia — Commercial Production Roadmap State (Living Record)

- **Commercial Integration Branch:** `feat/selia-commercial-production`
- **Preserved Academic Demo Branch (Untouched):** `feat/academic-mlops-devops` (`aa3d4a1`)
- **Historical Commercial Remediation Ancestor:** `fix/group-a-p0-remediation` (`5efb963` — direct linear ancestor of `aa3d4a1`)
- **Last Updated:** 2026-12-26 (audit fixes merged, C16 qualified and signed again on `6464c7e`)

---

## Phase Progress Matrix

| Phase | Scope | Status | Evidence & Notes |
|---|---|---|---|
| **C01** | Commercial Integration Baseline (RS256 MLOps Bridge + CSP/Auth Frontend Fixes + Live Commercial/Academic Isolation) | **PASS** | Created `feat/selia-commercial-production` from `aa3d4a1` preserving `feat/academic-mlops-devops`. Fixed 3 `mlops_lab` CSP/auth regressions (`test_group_e_regressions.py` 388/388 PASS). Built RS256/RBAC/MFA `/api/v1/mlops/*` bridge (`src/backend/api/mlops_bridge.py`, fixed `target_version` promote/rollback schema mismatch caught live). Verified **full runtime isolation** (`evidence/commercial/c01_commercial_mlops_isolation_live.json`) on `infra/docker-compose.commercial-mlops.yml` (`:5055`/`:8092`): bidirectional cross-key `401`, v1 & v2 trained independently, promote v2 → predict `"2"` → rollback v1 → predict `"1"` → container restart preserved `2` predictions, and frozen academic `:8090` had **zero diff** (`41` → `41` predictions, champion unchanged). |
| **C02** | Resume Existing Remediation Roadmap (Group C F-29 Rate Limits + PostgreSQL RS256 & Recording Retention) | **PASS** | Completed F-29 with `TenantApiRateLimitMiddleware` verified on **real isolated Redis** (**17/17 PASS**, `9.38 s`, live `docker stop`/`start` fail-closed `503` → recovery). Executed all **25/25 PASS (0 skipped)** PostgreSQL Group C tests (`test_group_c_identity_rs256.py` + `test_group_c_recording_retention.py` in `20.70 s`) against live `sales-ai-postgres` (`127.0.0.1:5432`): RS256 rotation/revocation, recording retention, legal holds, RLS tenant isolation, and storage backoff verified. |
| **C03** | Complete Customer Voice Agent & Manager Voice Copilot | **PARTIAL** | **Live `qwen3.5:4b` + Genuine SIP Quotation + Confirmed Manager MFA Action Verified (`c03_live_qwen_tool_eval.json`, `c05_sip_quotation_live.json`, `c05_voice_quotation_e2e.json`, `c06_manager_copilot_spoken_e2e.json`, `c06_manager_mfa_action_executed.json`):** (1) **6/6 (100%)** live `qwen3.5:4b` tool & arg accuracy. (2) **Genuine 2-Turn SIP/RTP Quotation (`PASS`):** Live Asterisk 24.0.0 call (`1001 -> 7000`) created persisted `QT-202612-8134BD` (`432,000` cents / `4,320.00 MAD TTC`, `1` `QuoteItem`, `1` `AuditEvent`) and returned audible RTP confirmation (`478` + `555` RTP pkts, `BYE 200 OK`). (3) **Confirmed Manager MFA Action (`PASS`):** `ManagerVoiceCopilot` -> `VoiceActionExecutor` (fixed live `AuditEvent.payload` & `InventoryItem.reorder_point` bugs) -> `ProcurementService` transitioned `PO-2026-8801` `DRAFT -> APPROVED` with RBAC denial for unauthorized actor + `AuditEvent`. (4) **Native Moroccan Darija TTS (`PARTIAL`):** Formal license & candidate audit published in `reports/c03-darija-tts-evaluation.md` (MMS-TTS rejected for `CC-BY-NC-4.0`; Piper MIT fallback preserved). |
| **C04** | Real-Time Conversational Performance | **PARTIAL** | **Live Streaming LLM-to-TTS Verified (`evidence/commercial/c04_live_streaming_tts_benchmark.json`):** Implemented `StreamingTTSSynthesizer` (`src/backend/voice/streaming_tts.py`) with incremental sentence segmentation, pre-speech `ClaimVerifier` OutputGuard gate, bounded `asyncio.Queue(maxsize=4)`, and instant barge-in cancellation. Live `qwen3.5:4b` + Piper `fr_FR-siwis-medium`: **TTFA dropped from `56,489.2 ms` (non-streaming) to `8,649.9 ms` (streaming) — `6.53×` faster** (`13,309.0 ms` complete 3-sentence audio). Greeting fast path dropped from `16,957 ms` to **`5,483.7 ms`** (`3.1×` faster). Real CPU ASR kept at verified 4-thread baseline (`1,972.6 ms` median vs `4,744.5 ms` regressed on 8 threads). |
| **C05** | Local Telephony Integration (Asterisk 24.0.0 SIP/PJSIP + AudioSocket + Live Inbound/Outbound/Multi-Turn/Barge-In/Bridged Human Handoff/Recovery) | **PASS (Local Lab)** | **Live Qualified (`c05_c07_live_qualification.json`, `c05_handoff_outbound_recovery.json`, `c05_outbound_ai_conversation.json`, WAV audio proofs):** (1) Multi-turn SIP call (`first_rtp_ms: 1,255.9 ms` Turn 1, `746.6 ms` Turn 2, normalized `"dirhams"`). (2) Real mid-speech barge-in (`300.9 ms` stop interval). (3) **Genuine bridged human handoff + DTMF 0 auto-transfer:** AMI `Redirect` on `PJSIP/1001` → `selia-transfer/2000` (`Dial(PJSIP/1002)`), AI AudioSocket stopped (`ai_audiosocket_stopped: true`), bidirectional RTP exchanged (`115` pkts to human `1002`, `235` pkts / `4.7 s` to caller `1001` transcribed word-for-word as *"Bonjour, je suis votre conseiller humain et je prends le relais."* in `c05_human_handoff_received.wav`); caller-triggered `KIND_DTMF '0'` auto-transfer with AI playback cancellation & duplicate-DTMF idempotency verified in `AudioSocketServer`. (4) **Controlled Asterisk restart recovery:** `docker restart selia-asterisk-pbx` recovered in `5,503.1 ms`, immediate post-recovery SIP/RTP call succeeded (`474` pkts, `BYE 200 OK`). (5) **Complete Outbound AI SIP/RTP Conversation (`PASS`):** Fixed stale AOR contacts (`max_contacts=1` in `pjsip.conf`) and non-blocking event loop (`asyncio.to_thread`); live AMI `Originate PJSIP/1002 -> 7000` delivered **`464/464` RTP packets (`0%` loss, `9.28 s` speech, `frames_in: 278`, `frames_out: 464`)** from `CustomerVoiceAgent` + Piper TTS. |
| **C06** | Real Professional Telephone Number (Morocco) | **BLOCKED (External)** | Public PSTN/SIP trunk or GSM/LTE gateway requires owner-authorized operator subscription/hardware; local SIP verified in C05/C07. |
| **C07** | Multi-Tenant Commercial Telephony | **PASS (Local Lab)** | **PostgreSQL RLS + Hardened SECURITY DEFINER + Live AudioSocket Routing + Real-Redis Distributed Call Admission Verified:** Applied migration `024_tenant_telephony_configs.sql` (`init-db.sql` parity) with `FORCE ROW LEVEL SECURITY`, `REVOKE ALL ON FUNCTION resolve_telephony_destination(TEXT) FROM PUBLIC`, `GRANT EXECUTE ... TO sales_app_user`, and pinned `search_path=public` (verified live: `public_exec=False`, `app_exec=True`, `prosecdef=True`). Wired `destination_resolver` and `DistributedCallAdmission` (with background lease renewal, quota fail-closed `KIND_HANGUP`, abrupt disconnect release, duplicate-release protection, and Redis outage fail-closed) directly into `AudioSocketServer` (`test_c05_c07_live_admission_routing_dtmf.py` **3/3 PASS** on live Redis & PostgreSQL 16 + `test_c07_telephony_admin_and_rls.py` **2/2 PASS**). |
| **C08** | Selia UI/UX Redesign — Premium Glass UI (Carbon `#0B0B0B` / Lime `#C5F536` / Soft Lime `#DFFF9A` / Off-white `#F5F6F2` / Graphite `#292929`) | **PARTIAL (production shell + 4 flagship screens migrated; remaining module pages on the shell only)** | Previews approved by the owner 2026-12-17 and kept at `/app/c08/`. **Stage 1 (`684d172`):** all 33 production pages on the Selia material layer (`css/selia_materials.css`, `app_shell.js` rail/topbar/palette/curved dock); legacy C08 studio preview retired. **Stage 2:** Home, Voice Agent, Manager Copilot, Clients and Analytics rebuilt to the C08 compositions (`css/selia_flagship.css`, `js/selia_flagship.js`) on live endpoints only; provenance labels (Observé / Score heuristique / Sortie de modèle), shape-coded HOT/WARM/COLD badges, hidden data tables on every chart; metrics with no endpoint omitted (recent calls). Verified live against the local backend + dev PostgreSQL with a disposable tenant (removed, 0 rows left): Playwright **91/94** at 1440×900, 834×1194, 390×844 — the 3 failures are the browser's console log of the expected `503 /api/v1/mlops/overview` (MLOps bridge not running; the page shows an honest unavailable state). 0 CSP violations, 0 horizontal overflow, reduced-motion/transparency emulated, keyboard focus checked. Node **48/48**, security+unit **808/808**. Evidence: `evidence/commercial/p02-prod-migration/` (30 PNG + run log). **NOT TESTED:** Android WebView, WebView2, Safari/WebKit, screen readers. Remaining module pages (quotes, orders, inventory, …) still use shell-level styling, not the flagship compositions. |
| **C09** | GSAP & Interactive AI Experience (Organic AI Sphere + Curved Mobile Tab Bar) | **PARTIAL (production sphere wired to real events; live mic and several states NOT TESTED in a browser)** | Production renderer `src/frontend/js/sphere_renderer.js` (C08 GLSL; WebGL2 → WebGL1 → Canvas 2D) behind `js/ai_sphere.js`, 11 states (offline, connecting + the 9 approved states). Driven only by real events: `POST /voice/sessions` (connecting), `SESSION_INITIALIZED` (idle with **"Micro indisponible : saisie texte"** when the mic is blocked, listening when granted), `VAD_SPEECH_START`/`STOP` (listening/transcribing), text turn and Copilot command (thinking), Copilot `confirm-action` after MFA (executing), reply audio `playing` (speaking), `BARGE_IN_*` (interrupted), handoff request success (handoff), socket error/close/`ERROR` frame (error); mic level only from an `AnalyserNode` on a granted microphone — no simulated source or timers (test-enforced). Calm states stop the render loop; hidden tab / offscreen pause it; `pagehide` releases the WebGL context (live: 1 created, 1 lost). **Live WebSocket run (PASS):** connecting → idle (mic blocked) → thinking → idle (real `TURN_COMPLETED`, 27.5 s on `qwen3.5:4b`) → offline; Copilot thinking → idle. **NOT TESTED:** live microphone audio (`listening` + VU meter), browser end-to-end `speaking` / `interrupted` / `handoff`. `executing` is unused on the customer page (the stream sends no tool events). |
| **C10** | Cross-Platform Mobile Applications (Capacitor Android/iOS) | **PARTIAL (Rebuilt Android APK `PASS`; Android Runtime `NOT TESTED`; iOS `BLOCKED`)** | Rebuilt **`app-debug.apk`** from current AudioWorklet + MFA/Voice WebSocket source in `38.1 s` (`4,150,710` bytes, SHA-256 `5438049D3A2A138EA7955C746CC96BA760847ABAE75395D09841FC2446200357`, `ma.selia.commercial`, `pcm-worklet.js` verified inside `assets/public/`). `adb devices` = 0 and no AVD installed (runtime `NOT TESTED`). |
| **C11** | Cross-Platform Desktop Applications (Tauri Windows/macOS/Linux) | **PARTIAL (Release `.exe`, NSIS Install/Launch/Uninstall, Credential Manager & Backend Voice WS `PASS`; Interactive WebView2 GUI `PARTIAL`; macOS `BLOCKED`)** | Verified real NSIS silent install -> launch (`%LOCALAPPDATA%\Selia\selia-desktop.exe`, `NSIS_APP_ALIVE=True`) -> clean uninstall (`UNINSTALLED_CLEAN=True`), live Windows Credential Manager (`2/2 PASS`), and exact `4401` backend Voice WebSocket integration (`c11_native_voice_ws_e2e.json`). Added `apps/desktop/Dockerfile.linux-build` and unified 12-module blueprint (`reports/c08-c11-shared-product-architecture.md`). |
| **C12** | Commercial Predictive Intelligence | **PASS (Local Lab)** / real conversion impact **NOT TESTED** | Tenant-governed, RLS-isolated training, gating, promotion and explainable serving on the isolated commercial stack; verified live on a disposable fixture (2026-12-19, commit `41ae59b`). |
| **C13** | External Business Providers (Payments, Email, SMS, WhatsApp, Telephony) | **PASS (Local Wire Lab)** / Meta WABA, SMS aggregator, Stripe/CMI, SPF/DKIM domain **BLOCKED (owner)** | Five adapters (Stripe-shaped payments, WhatsApp Cloud, Twilio-shaped SMS + voice OTP, SMTP, signed n8n) wire-verified on local sockets with dev PostgreSQL; four defects fixed (fake DELIVERED, Bearer/SPF-DKIM email auth, salted dedup hash, in-memory opt-outs); migration 028 (`c13_external_providers_wire_live.json`, 2026-12-19, commit `af42cbc`). Telephony trunk stays under C06. |
| **C14** | Comprehensive Engineering Acceptance (PSRR V1.0) | **PARTIAL (Local Lab)** | Commit `5ec63dd`. Thresholds declared before execution and never changed; re-measured on the final code 2026-12-22. **PASS:** HTTP load (read p95 217 ms vs 250, write p95 109 ms, liveness; 0 errors), LLM 64 tok/s / TTFT p50 417 ms, 20 concurrent AudioSocket calls, 30-min soak (+3.1 MB RSS, 0.081 % errors, 0 stuck leases), isolated encrypted DR into a new container (RTO 5.43 s on the dev DB; RPO not measured = backup interval, no schedule/PITR), 4/4 outage drills (PostgreSQL, Redis, hung model runtime, provider). Read p95 has little headroom: 262 ms (FAIL) on 2026-12-19 and invalid under heavy contention on 2026-12-21. **Spoken SSI-08:** en 11/11 PASS, fr 9/11 PARTIAL, ar/ary 0/11 **FAIL** (no Arabic intent patterns). Suites: 1,184 Python + 51 frontend, 0 failed. Carry-overs fixed: AudioSocket turn deadline + localized fallback, three-phase refund outside the row lock, masked/HMAC DLQ recipient, real spoken-copilot ASR. Defects found and fixed: refused refunds lost on rollback, Redis `localhost` stall, Redis missing from `/ready`, commit-then-refresh under RLS (`reports/c14-engineering-acceptance.md`). The November 19 Step 12 load and DR evidence (`evidence/step-12/load/load_test_report.json`, `reports/step-12-report.md`) is **SUPERSEDED** by C14. Query plans and pgvector HNSW evaluation **NOT TESTED**. |
| **C15** | Local Production Qualification | **PARTIAL (Local Lab)**; public production **NOT APPROVED** | First release `73c5143`. **PASS:** pipeline 21/21 with 1,361 tests, SBOM, local OpenSSL signature, upgrade with backup, rollback v2 → v1 (31.9 s, 19.4 s of downtime). **PARTIAL:** incident response (16 steps worked, 7 did not; no alerting). 82 controls: 48 PASS, 29 PARTIAL, 1 FAIL, 1 NOT VERIFIED, 3 N/A. **Re-graded and signed 2026-12-23** on `4159ca0`: pipeline 21/21 with 1,495 tests; 49 PASS, 29 PARTIAL, 0 FAIL, 1 NOT VERIFIED, 3 N/A; drills not repeated. Report: `reports/final-release-acceptance.md`; details below. |
| **C16** | Final consolidation: access rules, attachment scan, spoken Copilot, all pages, web chat widget, backups and alerts | **PARTIAL (Local Lab)**; public production **NOT APPROVED** | Release `6464c7e`. **PASS:** pipeline 21/21 with 2,541 tests, 161 frontend tests, upgrade 24.5 s, rollback 20.1 s (3.8 s of downtime). **PARTIAL:** incident response (19 steps worked, 2 did not; no alert receiver). 82 controls: 50 PASS, 28 PARTIAL, 1 NOT VERIFIED, 3 N/A. See the C16 section. |

---

## Continuation Record (2026-12-16)

**State reconciliation (verified, not assumed):** local = remote = `c41a398` on `feat/selia-commercial-production`, clean tree at start. Neon had implemented **none** of the newer requirements: no ElevenLabs code, no Sales Intelligence components (SSI-xx), no Glass UI/refined preview, no new native runtime evidence. Running: Selia PostgreSQL/Redis/MinIO, Asterisk, academic MLOps stack (untouched), unrelated `maintidoc-*` stack; Ollama up with no model resident.

| Priority | Item | Status |
|---|---|---|
| A | ElevenLabs adapter, gating, metering, breaker, fallback, barge-in cancel (`tts_providers.py`, 22 tests) | **PASS (hermetic)** |
| A | Live ElevenLabs validation, synthetic text, `eleven_v4_turbo`, `pcm_16000` | **PASS (bounded, ~700 chars)** — `c03_elevenlabs_live_validation.json` |
| A | Telephone end-to-end latency with ElevenLabs; native Darija/French/Arabic review | **NOT TESTED** |
| A | Production activation (`TTS_PROVIDER=elevenlabs`, voice ID, `ELEVENLABS_CUSTOMER_DATA_APPROVED`) | **BLOCKED (owner)** — see `reports/c03-elevenlabs-integration.md` |
| B | SSI-01 methodology library + SSI-05 deterministic qualification engine | **PASS** — wired into `CustomerVoiceAgent`; qualification persisted per call and verified on real PostgreSQL (concurrency, RLS) |
| B | SSI-02 dialogue state + strategy engine, SSI-03 commercial behaviours, SSI-05 wired into `CustomerVoiceAgent`, SSI-06 post-call saga + CRM | **PASS (backend integration 29/29; live qwen subset)** — `reports/ssi-02-03-06-implementation.md` |
| B | SSI behaviour over genuine SIP (Asterisk/PJSIP TCP + RTP + AudioSocket) and Voice WebSocket, spoken input, 10 scenarios each | **PASS** — SIP full run 9/10 then 10/10 with the quotation miss fixed (4/4 repeats); WebSocket 9/10 then 10/10 (harness fix). French only; Manager Copilot over voice **NOT TESTED**; PSTN **BLOCKED** — `reports/ssi-07-08-09-implementation.md` |
| B | SSI-04 persisted, versioned tenant playbooks (migration 025, RBAC, audit, mandatory safeguards) | **PASS** |
| B | SSI-06 post-call reliability: duplicates, restart (persisted pending quote), recovery sweep loop, tenant isolation; optional non-authoritative LLM narrative (off by default) | **PASS (backend + genuine transports)** |
| B | SSI-07 Best Next Action (recommendations only, evidence, synthetic-model disclosure) | **PASS (backend/API)** — no real commercial outcome data: conversion **NOT TESTED** |
| B | SSI-08 Manager Copilot sales questions + evidence-based coaching | **PASS (backend/API, RBAC/MFA)**; spoken Copilot **NOT TESTED** |
| B | SSI-09 benchmark v1.1.0: 205 scenarios (127 dev / 78 held-out) | **PARTIAL** — rules held-out **blind 91.0 %** (dev 99.2 %); hybrid live-qwen run contention-degraded; human evaluation and native Darija review **NOT TESTED** |
| A | ElevenLabs shared Redis quota (cross-worker/restart, fail-closed) + cancellation verification + audition package (no paid run) | **PASS / PREPARED** |
| C | Refined Glass UI previews (5 experiences) | **PASS (preview scope)** — owner approved the previews and the twisted S-ribbon logo (2026-12-17); production migration **PLANNED** |
| 5 | Android runtime / iOS / macOS | **NOT TESTED / BLOCKED** (no AVD, no Apple hardware) |

**Resolved flake:** `test_voice_websocket_full_lifecycle` failed intermittently because a catalogue question with a plural ("disponibles") fell through to the live LLM; the deterministic catalogue intent now covers plurals/English, so the test no longer depends on the model's wording.
**Next executable task:** ~~production migration to the approved C08/C09 design and real voice-event wiring of the sphere~~ done in Prompt 02/08 (see record below); next: backend work resumes (C05 telephony follow-ups, analytics fixes). Carry-over SSI items: clean hybrid (live qwen) benchmark run with pass^k on an uncontended GPU plus a fresh v1.2 held-out set; human/native-Darija review of the evaluation sheet; spoken Manager Copilot acceptance; multilingual SIP calls.
**Owner decisions pending:** ElevenLabs voice selection (audition package ready, paid run needs an explicit character budget), `ELEVENLABS_CUSTOMER_DATA_APPROVED`, C08/C09 visual approval.

---

## Prompt 02/08 Production Migration Record (2026-12-17)

| Item | Status |
|---|---|
| Stage 1 shell checkpoint `684d172` (33 pages, material layer, 3 legacy preview files deleted) | **PASS** — pushed |
| Stage 2 four flagship screens + real-event sphere | **PASS (local live backend)** — Node 48/48, security+unit 808/808, Playwright 91/94 (3 expected `503 /api/v1/mlops/overview` logs) |
| Live microphone audio (`listening` + VU meter) | **NOT TESTED** |
| Browser end-to-end `speaking` / `interrupted` / `handoff` | **NOT TESTED** (unit-level only) |
| Android WebView, WebView2, Safari/WebKit | **NOT TESTED** |
| Full-history gitleaks (pinned v8.30.1) | **PASS** on `6464c7e`: 171 regular and 17 merge commits read, 0 leaks. **Correction:** the pipeline runs from 2026-12-03 to `2139f6e` read 0 commits and still passed. The owner reviewed the old test and demo fixtures in C15; they are listed as exact fingerprints in `.gitleaksignore` |

**Backend data issues found during live UI verification — fixed in the Backend & Telephony sprint (2026-12-17):**
1. `GET /api/v1/analytics/sales` — `conversion_funnel.win_rate_pct` was `won orders / quotes issued` and `overall_conversion_pct` was `won orders / leads`; orders need not come from a quote or a lead, so both could exceed 100 % (observed 1 600 %). **Fixed:** every rate is now a subset over its own set (win rate = accepted / decided quotes; overall = converted leads / leads; Closed Won step = accepted quotes that became a won order / accepted quotes), an empty denominator returns `null`, and the response carries `win_rate_basis`. Documented in `docs/analytics/kpi-definitions.md` §2.3.
2. `GET /api/v1/analytics/forecast` — the horizon started the day after the last day **with sales** (the series was sparse), so early points were past-dated. **Fixed:** a zero-filled 60-day window of complete days ending yesterday, the horizon anchored to today (UTC), exactly `periods_ahead` points all after today, `INSUFFICIENT_HISTORY` (no points) under 7 days with sales, plus `forecast_anchor` / `observation_window` provenance.
   Verification: `tests/analytics/` + `tests/security/test_group_b_regressions.py` **42/42 PASS**, including the bounded funnel on real PostgreSQL as `sales_app_user` under RLS (0 rows left). The Stage 2 UI contract is unchanged (same keys; `win_rate_pct` may now be `null`, which `analytics_dashboard.js` renders as "0 %" — a one-line UI follow-up, not edited).

## C05 Extension — Multi-Tenant DTMF Language IVR (2026-12-18, commit `56a003e`)

Design: AudioSocket-native (Pattern B). Verified live first: Asterisk 24 forwards RFC 4733 key presses to AudioSocket as
`0x03` frames, and `AudioSocketServer` already owned DTMF `0` transfer, playback and the 2 s keepalive, so the IVR is a
pure state machine (`src/backend/voice/language_ivr.py`) driven by the bridge — no second dialplan. Opt-in twice:
`AUDIOSOCKET_LANGUAGE_IVR=true` and `tenant_telephony_configs.ivr_enabled` (migration 026, default `false`, rollback
script tested up → down → up on dev PostgreSQL). Tenant settings come only from the SECURITY DEFINER destination lookup
or the tenant's own row under RLS — never from caller ID or SIP headers. Keys: `1` en-US, `2` fr-FR, `3` ar-MA,
`0` human, `*` replay (max 2); `0`/`*`/`#` can never be language keys (validated in code and by a CHECK constraint).

| Genuine SIP/RTP case (`scripts/c05_language_ivr_sip_acceptance.py`, `evidence/commercial/c05_language_ivr_sip/`) | Result |
|---|---|
| `1` during menu → en-US, ASR `language=en`, English disclosure + reply over RTP | **PASS** — key → lock 103 ms |
| `2` during menu → fr-FR, ASR `language=fr`, French disclosure + reply | **PASS** — 105 ms |
| `3` during menu → ar-MA, ASR `language=ar`, Arabic disclosure + reply | **PASS** — 106 ms; reply took 52.6 s (Qwen fall-through on a host with 0.8 GB free RAM); Piper `ar_JO-kareem` is Jordanian-Arabic, **not native Darija TTS** |
| `9` then `2` → invalid prompt, then fr-FR | **PASS** |
| No key → menu, 5 s, menu, 5 s → tenant default, call kept | **PASS** — `default_timeout` |
| `0` during menu → AMI Redirect → 2000 → PJSIP/1002 answers, caller hears the agent | **PASS** — 105 ms to transfer |
| `0` mid-call after the language lock | **PASS** — 124 ms to transfer, agent heard |
| Transcript redaction on the IVR path (test card number) | **PASS** — `[REDACTED_CREDIT_CARD]` |
| Persistence: `voice_sessions.language` + `metadata_json.language_selection` + `VOICE_LANGUAGE_SELECTED` audit under RLS | **PASS** — 7/7 sessions, 7 audit rows, 0 rows left after cleanup |
| C05/C07 regression (`c05_c07_live_qualification.py`): multi-turn, barge-in, 2-tenant isolation, AMI originate | **PASS** — barge-in 319.6 ms (baseline 300.9 ms; interval includes harness synthesis) |
| Native Darija speaker review of prompts and replies; `voice_switch` (no spoken switch exists on SIP) | **NOT TESTED** / **N/A** |

Defect fixed on the way: bridge playback slept 18 ms per 20 ms frame, drifting ~10 % ahead, so after a long prompt
~1 s of audio was still queued in Asterisk when the caller pressed a key; playback now follows a real-time schedule
with a fixed 60 ms lead. The SIP turn handler now binds the tenant RLS context before writing (it did not before; earlier SIP harnesses ran on SQLite).

---

## C12 — Commercial Predictive Intelligence (2026-12-19, commit `41ae59b`)

Training is off for every tenant until a `tenant_admin` with step-up MFA opts in (migration 027 `tenant_ml_governance`,
FORCE RLS, consent version required, floors that can only be raised). Selia extracts the tenant's own leads / accounts /
orders under RLS (the RLS GUC is verified before each extraction), builds point-in-time features with a temporal split,
and sends only feature rows plus a SHA-256 fingerprint to the commercial API (`:8092`, image
`selia-commercial-mlops-api:1.1.0` layered on the unchanged academic `1.0.0`). Models are registered per tenant in
commercial MLflow (`:5055`) as `selia_tenant_<id>_<family>`; every run, rejection, promotion and rollback is an
append-only `commercial_ml_runs` row plus an audit event. Tenant keys are HMAC-derived server-side, so no static key map.

| Live check (`scripts/c12/live_commercial_ml.py`, `evidence/commercial/c12_commercial_predictive_intelligence_live.json`) | Result |
|---|---|
| Consent gate `403 TRAINING_NOT_AUTHORIZED`; `422 INSUFFICIENT_HISTORY` with observed vs required (3 families) | **PASS** |
| Lead scoring v1 / v2 from PostgreSQL under RLS (temporal split, leaky columns excluded) | **PASS (Local Lab, fixture)** — test ROC-AUC 0.736 / 0.732 vs constant-prior baseline |
| Quality-gate rejection recorded (run + MLflow version) and its promotion refused `409` | **PASS** |
| Promote v2 → predict v2 → rollback → predict v1 → API container restart → champion v1 + history persisted | **PASS** |
| Churn v1 (label windows end before the test snapshot) promoted and served | **PASS (Local Lab, fixture)** — ROC-AUC 0.922, recall@top-20 % 0.52 |
| Forecast walk-forward backtest (8 origins × 7 d) vs naive / seasonal-naive | **Recorded, gate REJECTED** — Holt WAPE 70.9 % vs naive 63.6 % on the fixture; `/analytics/forecast` stays the deterministic smoother, labelled `deterministic` |
| Provenance + exact coefficient explanations on lead / churn / overview / Best Next Action | **PASS** — `tenant_historical` only with a promoted tenant champion, else `heuristic` |
| Cross-tenant: runs, promote, rollback, lead / account scoring, foreign key on the commercial API | **PASS** — 404 / 401 |
| Commercial ↔ academic credentials | **PASS** — 401 both directions |
| Academic `:8090` predictions (41 / 0) + champions before vs after | **PASS** — zero diff |
| Commercial API stopped → `/mlops/overview` and predictions `503` (no substitution) | **PASS** |
| Real customer conversion impact (post-deployment outcome tracking) | **NOT TESTED** — `is_production_conversion_validated: false` everywhere |

Pre-existing, not changed: the legacy bridge `ForecastProxyRequest` / `ChurnProxyRequest` fields do not match the
container's payloads, and the legacy Best Next Action feature dict sends `segment` "b2b"/"b2c", which the legacy
container rejects; the C12 tenant path does not use them.

---

## C13 — External Providers (2026-12-19, commit `af42cbc`)

Full report: `reports/c13-external-providers.md`. Each outbound channel goes through a typed provider (mode
`disabled | simulator | adapter | sandbox | live`, owner activation flag, production fail-closed validator) and returns a
receipt; notifications move `QUEUED → PROCESSING → SENT/FAILED → DELIVERED/READ/BOUNCED` and only signed provider
callbacks set the delivery states. `python -m scripts.c13.live_external_providers_wire`: **14/14 PASS** over real local
HTTP/SMTP sockets and dev PostgreSQL (RLS), 0 rows, 0 Redis keys and 0 listening ports left. Migration 028 up → down → up:
`cycle_ok: true`. Live provider accounts: **BLOCKED (owner)**.

---

## C15 — Local Production Qualification (2026-12-22)

Commits, local only: `4a57544` (preparation), `c5aab69` (filelock CVEs and test gaps), `73c5143` (backup, restore and
upgrade fix). Evidence: `evidence/commercial/c15_local_production_qualification/` and
`evidence/local-pipeline/20261222T163745Z-73c5143/`.

| Check | Result |
|---|---|
| Pipeline run 1 (`4a57544`) | **FAIL**: 30 CVEs in `filelock` 4.2.1; 4 failed and 2 skipped tests |
| Pipeline run 2 (`c5aab69`) | **PASS** 21/21, then superseded: the first rollback drill showed that production backup and upgrade did not work |
| Pipeline run 3 (`73c5143`), the release | **PASS** 21/21; 1,361 tests, 0 skipped; 52/52 staging checks |
| Image scan (Trivy 0.77.0) | **PASS**: no HIGH or CRITICAL finding with a fix; 53 HIGH findings in Debian packages have no fix yet |
| Upgrade and rollback drill on `selia-prod` | **PASS**: upgrade 23.1 s, rollback 31.9 s, same database, image digest verified |
| Incident-response drill on staging | **PARTIAL**: `docs/runbooks/incident-response.md` corrected with the commands that worked |
| Android app dependencies | **FAIL**: `@capacitor/android` 7.1.0, CVE-2026-103922 (CRITICAL), fixed in 7.6.9; not changed in C15 (fixed on 2026-12-23, see below) |

### Re-grading after the merge (2026-12-23, commit `4159ca0`)

Merged: native dependencies (`5ecf153`), web chat sessions (`44bad08`), control 05 permissions (`0f96afa`). Then fixed: the voice
callback list (`4159ca0`). Evidence: `evidence/local-pipeline/20261223T105106Z-4159ca0/` and `evidence/commercial/c15_post_merge_requalification/`.

| Item | Before | Now |
|---|---|---|
| Control 05, authorization | PARTIAL | **PARTIAL**: analytics, alerts, subscription and voice callback routes closed; 0 of 210 login routes accept a login alone. Open: sales reps see all orders of the tenant, refusals are not recorded, no limits per site |
| Control 21, uploads | PARTIAL | **PARTIAL**: every channel stores attachments as unsafe; no antivirus scan |
| Control 34, trusted IDs | PARTIAL | **PASS** |
| Control 37, dependencies | FAIL | **PARTIAL**: 0 findings in 546 mobile and desktop packages; 53 HIGH Debian findings have no fix, Gradle packages are not scanned |
| Public web chat | open to anyone with a tenant ID | **PASS** (server, local): 13 checks through the proxy; no widget shipped |
| C12 forecast by role, live | not checked | **PASS**: admin 200, sales rep 403; 41 checks passed, 2 academic-stack checks **NOT TESTED** |
| Android on a device | NOT TESTED | **NOT TESTED** |
| Apple builds, external providers, PSTN | BLOCKED | **BLOCKED** |
| Spoken Copilot, Arabic and Darija | FAIL (0/11) | **FAIL**, not retested |

---

## C16 — Final Consolidation (2026-12-26, commit `6464c7e`)

Evidence: `evidence/local-pipeline/20261226T183737Z-6464c7e/` and `evidence/commercial/c16_final_qualification/`. Report: `reports/final-release-acceptance.md`.

| Item | Before (`418d675`) | Now |
|---|---|---|
| Control 05, missing server-side authorization | PARTIAL | **PARTIAL** |
| Control 21, insecure file uploads | PARTIAL | **PARTIAL** |
| Control 37, vulnerable or abandoned dependencies | PARTIAL | **PARTIAL** |
| Control 42, missing audit logs | PARTIAL | **PASS** |
| Control 43, no security monitoring or alerts | PARTIAL | **PARTIAL** |
| Control 44, no tested backup / restore plan | PARTIAL | **PARTIAL** |
| Control 57, business-logic abuse | PARTIAL | **PARTIAL** |
| Control 64, missing resource limits | PARTIAL | **PARTIAL** |
| 82 controls (PASS / PARTIAL / NOT VERIFIED / N/A) | 49 / 29 / 1 / 3 | 50 / 28 / 1 / 3 |
| Rollback and incident drills | on `73c5143` | repeated on `6464c7e`, after migration 034 |
| Defects of `2139f6e` found by the audit of 2026-12-26 and the incident drill | not known | 8 fixed and tested; 5 limits left open (below) |
| Spoken Copilot, Arabic and Darija (synthetic voices) | FAIL (0/11 each) | Arabic 11/11, Darija 8/11; real speakers **NOT VERIFIED** |
| Pages in the new design (C08) | 5 done | 13 main and 20 secondary pages done |
| Web chat widget | none | embeddable, exact origins only |
| Voice latency (C04) | 8.65 s | 1.5 s (rules), 4.7 s (language model); target 0.6 s: **FAIL** |
| C06, C13 live accounts, ElevenLabs, Apple | BLOCKED | **BLOCKED** |
| Android on a device | NOT TESTED | **NOT TESTED** |

**Open follow-ups**

Left open on purpose by the fixes above:

1. A product stocked in two warehouses makes an order that names no warehouse fail with 500.
2. Quote numbers still use 6 hex digits, so two quotes can draw the same number. Order numbers now use 10 and are drawn again when taken.
3. Voice turns over REST and telephone still hold a database connection while the model answers. Only the live web stream was fixed.
4. The 25-connection limit counts on one API process. A second one adds up to 20: lower the pool size or raise the alert limit first.
5. With payments disabled, approving a refund answers 502 (refused by the provider). 503 (service unavailable) would be correct.

Also open:

6. The Web Chat API has no route for a visitor to read replies, so an answer from staff never reaches the site.
7. The installed `node_modules` hold Capacitor 7.1.0 while the lockfile asks for 7.6.11. Run `npm ci` and regenerate the Android project before building a new APK.
8. The Windows app must be rebuilt to contain `9d76672` (web voice fixes) and `8a2c160` (sign-in fixes).
9. The backup tasks are not registered, and no alert has a recipient.
10. Speech was tested with synthetic voices and a fake microphone only. Real speakers, and echo from loudspeakers, are not tested.
11. Speed under load: the audit measured about 80 requests per second on one API process of `2139f6e`. The response-time targets were met with 5 users and missed with 25 (orders read in 384 ms at p95, target 250 ms). Not measured again.

---

## Verification Summary (Current Candidate)

- **Academic MLOps Suite (`mlops/.venv/Scripts/python.exe -m pytest tests/ -q`):** **16/16 PASSED** (`184.18 s`).
- **Commercial Security & Frontend Integration Suite (`.venv/Scripts/python.exe -m pytest ...`):** **502 passed, 7 skipped, 0 failed** (`48.82 s`):
  - `tests/security/test_c01_mlops_integration.py` (5/5)
  - `tests/security/test_c02_tenant_api_rate_limit.py` (2/2)
  - `tests/security/test_group_e_regressions.py` (388/388 — 3 `mlops_lab` regressions fixed)
  - `tests/security/test_permission_catalog_coverage.py`
  - `tests/security/test_selia_ui.py`
  - `tests/security/test_auth_and_rbac.py`
  - `tests/security/test_group_c_identity_rs256.py`
  - `tests/security/test_group_c_recording_retention.py`
- **Live Bridge Check:** RS256-authenticated `/api/v1/mlops/overview` and `/api/v1/mlops/predict/lead` returned `200 OK` against live `selia-mlops-api` (`127.0.0.1:8090`).
- **Live Redis (2026-12-17):** `.venv/Scripts/python.exe -m pytest tests/security/test_group_c_rate_limits.py -v` against the running dev Redis (`sales-ai-redis`, 127.0.0.1:6379, not mocked): **14/14 PASS, 0 skipped**, including the 3 real-Redis tests (shared counters across workers, per-tenant call-flood limit, recovery after a Redis restart). Defect fixed: the call-flood test left `voice-calls-active` keys (TTL ~4 h) in the shared dev Redis; it now deletes its own `selia:rl:test-*` keys (0 left).

## Remaining Blockers / Open Items

1. ~~Redis live integration check~~ — **PASS** 2026-12-17 (14/14 against live dev Redis).
2. **Voice latency (~6.9 s median vs 600 ms target)** and **tool-selection recall (`SO-778`)** are targeted in **C03–C04**.
3. **Public Moroccan PSTN/SIP trunk** remains `BLOCKED` pending owner-authorized provider subscription/gateway (C06).
4. ~~Backend analytics follow-ups (Prompt 02/08)~~ — **fixed** 2026-12-17 (bounded funnel, today-anchored forecast); UI nit fixed 2026-12-18: `analytics_dashboard.js` renders a `null` win rate as "—" with a screen-reader explanation, never "0 %". Separately noted, not changed: analytics counts won orders by `CONFIRMED/SHIPPED/DELIVERED/COMPLETED` while the order domain also uses `PAID`.
5. ~~Full-history gitleaks~~ — **resolved in C15** (2026-12-22), see above.
6. **Academic environment protection:** `feat/academic-mlops-devops` (`aa3d4a1`), its Docker volumes, `kind` cluster `selia-mlops-lab`, and unrelated `maintidoc-*` containers were left completely untouched.
7. ~~C04/C14 reliability~~ — **fixed in C14** (2026-12-19): `AUDIOSOCKET_TURN_TIMEOUT_SECONDS` (default 18 s) cancels a hung turn, keeps the call alive and plays a localized "please repeat or press 0" prompt; verified by unit tests and a live hung-model-runtime drill (fallback at 18.01 s, keep-alive gap 0.56 s, next turn answered).
8. **C12 follow-ups (open):** post-deployment outcome tracking to measure real conversion lift; the forecast backtest has no promotable model yet (Holt lost to naive persistence on the fixture); legacy bridge churn / forecast payload mismatch.
9. **C13 follow-ups (open):** owner sandbox accounts (Meta WABA + templates, SMS aggregator + sender id, Stripe test keys / CMI merchant test, SPF/DKIM/DMARC domain) for the sandbox tier; ~~`PAYMENT_PROVIDER_MODE` in the local production stack~~ done in C15; full payment lifecycle (`CREATED → … → SETTLED`) is PARTIAL.
10. **C15 follow-ups (open), most urgent first:** antivirus scan of attachments; rate
    limit on public quote pages; security alerts with a receiver; ending the sessions of one user or
    tenant; scheduled off-site backups. Full list: `security/evidence/final-control-matrix.md`.
