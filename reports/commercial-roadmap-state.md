# Selia — Commercial Production Roadmap State (Living Record)

- **Commercial Integration Branch:** `feat/selia-commercial-production`
- **Preserved Academic Demo Branch (Untouched):** `feat/academic-mlops-devops` (`aa3d4a1`)
- **Historical Commercial Remediation Ancestor:** `fix/group-a-p0-remediation` (`5efb963` — direct linear ancestor of `aa3d4a1`)
- **Last Updated:** 2026-12-12

---

## Phase Progress Matrix

| Phase | Scope | Status | Evidence & Notes |
|---|---|---|---|
| **C01** | Commercial Integration Baseline (RS256 MLOps Bridge + CSP/Auth Frontend Fixes + Commercial/Academic Isolation) | **PASS** | Created `feat/selia-commercial-production` from `aa3d4a1` without touching `feat/academic-mlops-devops`. Fixed 3 `test_group_e_regressions.py` failures in `mlops_lab.html`/`mlops_lab.js`. Added RS256/RBAC/MFA-enforced `/api/v1/mlops/*` bridge (`src/backend/api/mlops_bridge.py`). Added isolated commercial serving stack `infra/docker-compose.commercial-mlops.yml` (`:5055`/`:8092`, dedicated volumes/secrets) and non-dev guard blocking accidental mutations to frozen academic port `:8090` (`6/6` C01 tests PASS). Academic suite: **16/16 PASS** (`184.18 s`). |
| **C02** | Resume Existing Remediation Roadmap (Group C F-29 General Per-Tenant API Rate Limiting + Real Redis Runtime Verification) | **PASS** | Completed the remaining open Group C finding from `21_GROUP_C_FOLLOWUP_RATE_LIMITS.md` with `TenantApiRateLimitMiddleware`. Verified on **real isolated Redis** (`selia-c02-redis`, port `6399`): **17/17 PASS** (`test_group_c_rate_limits.py` + `test_c02_tenant_api_rate_limit.py` in `9.38 s`) covering 2-worker shared quota, 10-way concurrent burst, unauthenticated/invalid-token non-consumption, tenant isolation, 2s TTL window expiry, and live `docker stop`/`start` fail-closed `503` → recovery. Classified all 7 skipped tests in Group C suites as environment-dependent PostgreSQL integration tests (`127.0.0.1:5432/sales_ai_db not reachable`: 2 in `test_group_c_identity_rs256.py`, 5 in `test_group_c_recording_retention.py`). |
| **C03** | Complete Customer Voice Agent & Manager Voice Copilot | **PARTIAL** | **Completed & Verified:** Root-caused `SO-778` recall gap (overly conservative planner prompt + terse `orders.get_status` description caused `qwen3.5:4b` to ask for email before calling `orders.get_status`). Hardened tool descriptions (`src/ai/tool_gateway.py`), multilingual planner prompt (`src/ai/agents/base.py`), argument whitespace/alias normalization (`src/ai/providers/ollama_provider.py`), and `OutputGuard` order-ID payment regex (`src/ai/output_guard.py` — caught and fixed `commande SO-B99 est payée` bypass!). Integrated authenticated predictive ML queries into `ManagerVoiceCopilot` with mandatory `[MODÈLE SYNTHÉTIQUE]` disclosure and fail-closed isolation. Verified **15/15 PASS** (`test_c03_c04_voice_and_tool_eval.py` + `test_group_d_regressions.py`) and **12/12 PASS** (`test_customer_voice_security.py` + `test_multilingual_voice_matrix.py` + `test_voice_websocket_streaming.py`). **Still open for full C03 PASS:** live `qwen3.5:4b` Ollama re-run of `SO-778` (host Ollama `:11434` currently stopped) and dedicated Moroccan Darija TTS (current Piper uses `ar_JO-kareem-medium` / `fr_FR-siwis-medium` marked `pronunciation_approximate`). |
| **C04** | Real-Time Conversational Performance | **PARTIAL** | **Implemented & Measured:** Added persistent pooled `httpx.AsyncClient` + 2s residency cache in `OllamaProvider`, and single-turn fast path in `BaseAgent` eliminating the redundant 2nd LLM call on non-tool turns. Measured real local Piper TTS + faster-whisper ASR across 6 FR/EN/AR utterances: **default 4 threads** → ASR median **1,972.6 ms** (FR ~1.8s, EN ~1.97s, AR ~5.3s), warm Piper TTS **91.3 ms** (FR) / **146.1 ms** (EN) vs cold load 2.8–7.3s. Tested `cpu_threads=8` → regressed ASR median to **4,744.5 ms** due to hybrid P/E-core contention and was immediately reverted. **Still open:** live Ollama streaming LLM-to-TTS end-to-end benchmark once host Ollama is started. |
| **C05** | Local Telephony Integration (Asterisk SIP/PJSIP) | **PLANNED** | Real local SIP/PJSIP PBX + audio bridge to existing voice service + softphone call verification. |
| **C06** | Real Professional Telephone Number (Morocco) | **BLOCKED (External)** | Public PSTN/SIP trunk or GSM/LTE gateway requires owner-authorized operator subscription/hardware; local SIP readiness will be verified in C05 first. |
| **C07** | Multi-Tenant Commercial Telephony | **PLANNED** | Tenant-specific numbers, SIP routing, business hours, escalation destinations, quotas, and anti-spoofing. |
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
