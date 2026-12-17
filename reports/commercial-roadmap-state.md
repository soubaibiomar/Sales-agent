# Selia — Commercial Production Roadmap State (Living Record)

- **Commercial Integration Branch:** `feat/selia-commercial-production`
- **Preserved Academic Demo Branch (Untouched):** `feat/academic-mlops-devops` (`aa3d4a1`)
- **Historical Commercial Remediation Ancestor:** `fix/group-a-p0-remediation` (`5efb963` — direct linear ancestor of `aa3d4a1`)
- **Last Updated:** 2026-12-17 (Claude Code — Prompt 02/08 Stage 1 shell `684d172` + Stage 2 flagship screens; previous author: Antigravity/Neon, last checkpoint `c41a398`)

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
| **C12** | Commercial Predictive Intelligence | **PLANNED** | Controlled transition from synthetic academic models to authorized tenant historical data when available. |
| **C13** | External Business Providers (Payments, Email, SMS, WhatsApp, Telephony) | **PLANNED** | Distinguish simulated vs adapter vs sandbox vs live; preserve webhook auth and idempotency. |
| **C14** | Comprehensive Engineering Acceptance (PSRR V1.0) | **PLANNED** | Load/stress/soak, query plans, pgvector HNSW evaluation, dependency outage, backup/restore drills. |
| **C15** | Local Production Qualification | **PLANNED** | Full local CI/CD pipeline (`21/21` stages) on combined commercial + academic candidate. |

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
| Full-history gitleaks (pinned v8.30.1) | **PARTIAL** — exits 1 on 8 pre-existing test/demo fixtures in commits before `8cc8577` (not in `.gitleaksignore`; owner review pending); working tree clean |

**Backend data issues found during live UI verification (open, backend not modified):**
1. `GET /api/v1/analytics/sales` — `conversion_funnel.win_rate_pct` divides all won orders by captured leads, so it exceeds 100 % when orders are not linked to a lead (observed 1 600 %). The UI shows the bounded quote-acceptance ratio instead.
2. `GET /api/v1/analytics/forecast` — the horizon starts the day after the last day **with sales**, not after today, so early points are past-dated (observed 5 of 14). The UI draws only points after today and states "14 jours, dont N à venir".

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
- **Environment Note:** Real-Redis tests in `tests/security/test_group_c_rate_limits.py` (3 tests) require Selia's local dev Redis (`127.0.0.1:6379`) to be running; they are `NOT TESTED` against live Redis in this pass (only the academic Compose stack and MAINTiDOC containers are currently running).

## Remaining Blockers / Open Items

1. **Redis live integration check** for `test_group_c_rate_limits.py` (3 tests) requires starting Selia's dev Redis container when running full local CI/CD.
2. **Voice latency (~6.9 s median vs 600 ms target)** and **tool-selection recall (`SO-778`)** are targeted in **C03–C04**.
3. **Public Moroccan PSTN/SIP trunk** remains `BLOCKED` pending owner-authorized provider subscription/gateway (C06).
4. **Backend analytics follow-ups (Prompt 02/08):** win rate > 100 % (`analytics/sales`) and past-dated forecast points (`analytics/forecast`) — see the Prompt 02/08 record.
5. **Full-history gitleaks:** 8 pre-existing fixture findings need owner review before an ignore entry is added.
6. **Academic environment protection:** `feat/academic-mlops-devops` (`aa3d4a1`), its Docker volumes, `kind` cluster `selia-mlops-lab`, and unrelated `maintidoc-*` containers were left completely untouched.
