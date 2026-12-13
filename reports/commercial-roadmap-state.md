# Selia — Commercial Production Roadmap State (Living Record)

- **Commercial Integration Branch:** `feat/selia-commercial-production`
- **Preserved Academic Demo Branch (Untouched):** `feat/academic-mlops-devops` (`aa3d4a1`)
- **Historical Commercial Remediation Ancestor:** `fix/group-a-p0-remediation` (`5efb963` — direct linear ancestor of `aa3d4a1`)
- **Last Updated:** 2026-12-12

---

## Phase Progress Matrix

| Phase | Scope | Status | Evidence & Notes |
|---|---|---|---|
| **C01** | Commercial Integration Baseline (RS256 MLOps Bridge + CSP/Auth Frontend Fixes + Live Commercial/Academic Isolation) | **PASS** | Created `feat/selia-commercial-production` from `aa3d4a1` preserving `feat/academic-mlops-devops`. Fixed 3 `mlops_lab` CSP/auth regressions (`test_group_e_regressions.py` 388/388 PASS). Built RS256/RBAC/MFA `/api/v1/mlops/*` bridge (`src/backend/api/mlops_bridge.py`, fixed `target_version` promote/rollback schema mismatch caught live). Verified **full runtime isolation** (`evidence/commercial/c01_commercial_mlops_isolation_live.json`) on `infra/docker-compose.commercial-mlops.yml` (`:5055`/`:8092`): bidirectional cross-key `401`, v1 & v2 trained independently, promote v2 → predict `"2"` → rollback v1 → predict `"1"` → container restart preserved `2` predictions, and frozen academic `:8090` had **zero diff** (`41` → `41` predictions, champion unchanged). |
| **C02** | Resume Existing Remediation Roadmap (Group C F-29 Rate Limits + PostgreSQL RS256 & Recording Retention) | **PASS** | Completed F-29 with `TenantApiRateLimitMiddleware` verified on **real isolated Redis** (**17/17 PASS**, `9.38 s`, live `docker stop`/`start` fail-closed `503` → recovery). Executed all **25/25 PASS (0 skipped)** PostgreSQL Group C tests (`test_group_c_identity_rs256.py` + `test_group_c_recording_retention.py` in `20.70 s`) against live `sales-ai-postgres` (`127.0.0.1:5432`): RS256 rotation/revocation, recording retention, legal holds, RLS tenant isolation, and storage backoff verified. |
| **C03** | Complete Customer Voice Agent & Manager Voice Copilot | **PARTIAL** | **Live `qwen3.5:4b` Verified (`evidence/commercial/c03_live_qwen_tool_eval.json`):** **6/6 (100%) tool-selection accuracy & 6/6 (100%) argument accuracy** across `so778_fr`, `so778_darija`, `so999_unknown_en`, `sob99_cross_tenant`, `panel400_stock_fr`, and `greeting_no_tool`. Caught & fixed two live bugs in `src/ai/agents/base.py`: (1) `orders.get_status` now populates `verified_prices["order_total"]` so grounded order totals (`2 500,00 MAD`) pass `OutputGuard` (`so778_status: SUCCESS`, `16.2 s` vs `81.5 s` failed in Report 16); (2) single-turn fast path now initializes `prompt_tokens`/`completion_tokens` so `AgentExecutionLog` persists cleanly (`2/2` rows). **Remaining:** dedicated native Moroccan Darija TTS (current Piper uses `ar_JO-kareem-medium` / `fr_FR-siwis-medium` marked `pronunciation_approximate`). |
| **C04** | Real-Time Conversational Performance | **PARTIAL** | **Live Streaming LLM-to-TTS Verified (`evidence/commercial/c04_live_streaming_tts_benchmark.json`):** Implemented `StreamingTTSSynthesizer` (`src/backend/voice/streaming_tts.py`) with incremental sentence segmentation, pre-speech `ClaimVerifier` OutputGuard gate, bounded `asyncio.Queue(maxsize=4)`, and instant barge-in cancellation. Live `qwen3.5:4b` + Piper `fr_FR-siwis-medium`: **TTFA dropped from `56,489.2 ms` (non-streaming) to `8,649.9 ms` (streaming) — `6.53×` faster** (`13,309.0 ms` complete 3-sentence audio). Greeting fast path dropped from `16,957 ms` to **`5,483.7 ms`** (`3.1×` faster). Real CPU ASR kept at verified 4-thread baseline (`1,972.6 ms` median vs `4,744.5 ms` regressed on 8 threads). |
| **C05** | Local Telephony Integration (Asterisk 24.0.0 SIP/PJSIP + AudioSocket + Live Inbound/Outbound/Multi-Turn/Barge-In) | **PARTIAL** | **Live Qualified (`evidence/commercial/c05_c07_live_qualification.json` + WAV recordings):** (1) **Multi-turn commercial SIP call** (same SIP dialog to `7000`, `BYE 200 OK`): Turn 1 product discovery (`first_rtp_ms: 1,255.9 ms`, `469` RTP pkts, normalized `"dirhams"` via `src/backend/voice/speech_normalizer.py` — no `"MADD"`), Turn 2 appointment scheduling (`first_rtp_ms: 746.6 ms`, `315` RTP pkts). (2) **Real mid-speech barge-in:** interrupted AI playback at pkt 15 (`300 ms`) → measured stop interval **`300.9 ms`** (`9` in-flight RTP frames drained, then silence via concurrent cancellable playback in `AudioSocketServer`). (3) **Genuine local outbound SIP origination:** registered SIP UAS `1002` (`200 OK`), initiated via authenticated loopback AMI (`127.0.0.1:5038`, `AsteriskAMIClient.originate_local_call`) → `ami_accepted: true`, `received_outbound_invite: true`, `answered_200_ok: true`, `received_ack: true`. (4) **Persisted DB `VoiceSession` rows** (`3` `SIP` sessions). (5) Configured `[selia-transfer]` `2000 -> Dial(PJSIP/1002,15)` and `AsteriskAMIClient.redirect_channel_to_human`. **Remaining for full C05 PASS:** live bridged caller-to-human-1002 RTP audio after DTMF `0` redirect, and controlled Asterisk restart / dependency-outage fault-injection drill. |
| **C06** | Real Professional Telephone Number (Morocco) | **BLOCKED (External)** | Public PSTN/SIP trunk or GSM/LTE gateway requires owner-authorized operator subscription/hardware; local SIP verified in C05/C07. |
| **C07** | Multi-Tenant Commercial Telephony | **PARTIAL** | **Live 2-Tenant Concurrent SIP Isolation Verified (`evidence/commercial/c05_c07_live_qualification.json`, `c07_tenant_a_reply.wav`, `c07_tenant_b_reply.wav`):** Implemented `TenantTelephonyProfile` & `TenantTelephonyRouter` (`src/backend/voice/tenant_telephony.py`: destination-extension routing, business hours, per-tenant concurrent call quotas, <=90-day retention cap). Executed **simultaneous live SIP/RTP calls**: Tenant A (`7000` → `:9092`, `tenant-atlas`, `459` pkts, `1,740.8 ms`) received ONLY `Panneau Solaire 400W` (`1800 dirhams`); Tenant B (`7002` → `:9093`, `tenant-acme`, `519` pkts, `1,442.0 ms`) received ONLY `Serveur Industriel X9` (`9500 dirhams`) — zero cross-tenant leakage. **Remaining for full C07 PASS:** persist tenant telephony profiles in PostgreSQL with RLS and expose authenticated admin CRUD API. |
| **C08** | Selia UI/UX Redesign (Carbon `#0B0B0B` / Lime `#C5F536` / Off-white `#F5F6F2`) | **PLANNED** | Wire remaining 8 static pages, build isolated interactive previews first, preserve all working API integrations and strict CSP. |
| **C09** | GSAP & Interactive AI Experience (Organic AI Sphere + Curved Mobile Tab Bar) | **PLANNED** | Locally bundled version-pinned GSAP, runtime-backed voice sphere states, reduced-motion support. |
| **C10** | Cross-Platform Mobile Applications (Capacitor Android/iOS) | **PLANNED** | Android native build + iOS build/signing documentation (macOS Xcode required for iOS signing). |
| **C11** | Cross-Platform Desktop Applications (Tauri Windows/macOS/Linux) | **PLANNED** | Windows native packaging first; document macOS/Linux toolchain blockers explicitly. |
| **C12** | Commercial Predictive Intelligence | **PLANNED** | Controlled transition from synthetic academic models to authorized tenant historical data when available. |
| **C13** | External Business Providers (Payments, Email, SMS, WhatsApp, Telephony) | **PLANNED** | Distinguish simulated vs adapter vs sandbox vs live; preserve webhook auth and idempotency. |
| **C14** | Comprehensive Engineering Acceptance (PSRR V1.0) | **PLANNED** | Load/stress/soak, query plans, pgvector HNSW evaluation, dependency outage, backup/restore drills. |
| **C15** | Local Production Qualification | **PLANNED** | Full local CI/CD pipeline (`21/21` stages) on combined commercial + academic candidate. |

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
