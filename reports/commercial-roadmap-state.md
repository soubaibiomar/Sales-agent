# Selia — Commercial Production Roadmap State (Living Record)

- **Commercial Integration Branch:** `feat/selia-commercial-production`
- **Preserved Academic Demo Branch (Untouched):** `feat/academic-mlops-devops` (`aa3d4a1`)
- **Historical Commercial Remediation Ancestor:** `fix/group-a-p0-remediation` (`5efb963` — direct linear ancestor of `aa3d4a1`)
- **Last Updated:** 2026-12-16 (Claude Code continuation; previous author: Antigravity/Neon, last checkpoint `c41a398`)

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
| **C08** | Selia UI/UX Redesign (Carbon `#0B0B0B` / Lime `#C5F536` / Off-white `#F5F6F2`) | **PARTIAL (Preview Ready for Owner Approval)** | Created isolated, strictly CSP-compliant 3-direction interactive preview (`src/frontend/preview_c08_selia_studio.html`, `css/pages/preview_c08_selia_studio.css`, `js/pages/preview_c08_selia_studio.js`) featuring the rounded S ribbon logo, Carbon/Lime executive KPI cards, live `/api/v1/telephony/configs` & `/api/v1/analytics/overview` wiring, curved Carbon/Lime mobile bottom nav, and **5 real Chrome CDP screenshots** across 4 viewports (`1440×900`, `1280×800`, `834×1194`, `390×844`, `0` horizontal overflow) in `evidence/commercial/screenshots/c08/`. Formal Owner Design Review Package published in `reports/c08-c09-design-review-package.md`. Verified **408/408 PASS** (`3.34 s`). Zero production pages replaced pending owner approval. |
| **C09** | GSAP & Interactive AI Experience (Organic AI Sphere + Curved Mobile Tab Bar) | **PARTIAL (Preview Ready for Owner Approval)** | Locally bundled version-pinned **GSAP `3.12.7`** (`src/frontend/js/vendor/gsap.min.js`, zero external CDN, strict CSP `script-src 'self'`). Implemented 9-state organic AI voice sphere (`idle`, `listening`, `transcribing`, `thinking`, `executing`, `speaking`, `interrupted`, `handoff`, `error`), staggered `.js-reveal` card entrances, `prefers-reduced-motion` fallback, and `beforeunload` timeline cleanup. Verified live in Chrome CDP (`gsapLoaded: true`, `gsapVersion: "3.12.7"`). |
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
| B | SSI-01 methodology library + SSI-04 in-code playbooks (5) + SSI-05 deterministic qualification engine (`src/backend/sales_intel/`, 8 tests) | **PASS (unit)** — not yet wired into the voice agent; no DB persistence |
| B | SSI-02 dialogue state + strategy engine, SSI-03 commercial behaviours, SSI-05 wired into `CustomerVoiceAgent`, SSI-06 post-call saga + CRM | **PASS (backend integration 29/29; live qwen subset)** — `reports/ssi-02-03-06-implementation.md` |
| B | SSI behaviour over genuine SIP / Voice WebSocket | **NOT TESTED** |
| B | SSI-07/08/09, persisted tenant playbooks (SSI-04 DB) | **PLANNED** |
| A | ElevenLabs shared Redis quota (cross-worker/restart, fail-closed) + cancellation verification + audition package (no paid run) | **PASS / PREPARED** |
| C | Refined Glass UI previews (5 experiences) | **PLANNED** — C08/C09 preview remains pending owner approval |
| 5 | Android runtime / iOS / macOS | **NOT TESTED / BLOCKED** (no AVD, no Apple hardware) |

**Known flake:** `tests/voice/test_voice_websocket_streaming.py::test_voice_websocket_full_lifecycle` depends on live Ollama; failed once when Ollama was unreachable under host contention, passes 3/3 on rerun.
**Next executable task:** genuine SIP + Voice WebSocket runs of the SSI scenarios; fix LLM fall-through quality (role confusion, Darija replies in French, empty OutputGuard fallback); then SSI-07 Best Next Action over the existing MLOps lead/churn models.
**Owner decisions pending:** ElevenLabs voice selection (audition package ready, paid run needs an explicit character budget), `ELEVENLABS_CUSTOMER_DATA_APPROVED`, C08/C09 visual approval.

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
4. **Academic environment protection:** `feat/academic-mlops-devops` (`aa3d4a1`), its Docker volumes, `kind` cluster `selia-mlops-lab`, and unrelated `maintidoc-*` containers were left completely untouched.
