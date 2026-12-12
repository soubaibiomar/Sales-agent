# Selia — Commercial Production Roadmap State (Living Record)

- **Commercial Integration Branch:** `feat/selia-commercial-production`
- **Preserved Academic Demo Branch (Untouched):** `feat/academic-mlops-devops` (`aa3d4a1`)
- **Historical Commercial Remediation Ancestor:** `fix/group-a-p0-remediation` (`5efb963` — direct linear ancestor of `aa3d4a1`)
- **Last Updated:** 2026-12-12

---

## Phase Progress Matrix

| Phase | Scope | Status | Evidence & Notes |
|---|---|---|---|
| **C01** | Commercial Integration Baseline (RS256 MLOps Bridge + CSP/Auth Frontend Fixes) | **PASS** | Created `feat/selia-commercial-production` from `aa3d4a1` without touching `feat/academic-mlops-devops`. Fixed 3 `test_group_e_regressions.py` failures in `mlops_lab.html`/`mlops_lab.js` (loaded `api_client.js` & `data_views.js` first, removed `href="http://..."` third-party URLs and client `X-Tenant-ID`). Added RS256/RBAC/MFA-enforced `/api/v1/mlops/*` bridge (`src/backend/api/mlops_bridge.py`). Verified live against running `selia-mlops-api` (`127.0.0.1:8090` → `200 OK` on `/overview` & `/predict/lead`). Academic suite: **16/16 PASS** (`184.18 s`). |
| **C02** | Resume Existing Remediation Roadmap (Group C F-29 General Per-Tenant API Rate Limiting) | **PASS** | Completed the remaining open Group C finding from `21_GROUP_C_FOLLOWUP_RATE_LIMITS.md` ("no general per-tenant API quota"): added `TenantApiRateLimitMiddleware` (`src/backend/core/rate_limit.py`, mounted inside `SecurityHeadersMiddleware` in `src/backend/main.py`). Keyed strictly by cryptographically verified RS256 `tenant_id` (client `X-Tenant-ID` cannot evade or consume another tenant's quota), emits `X-RateLimit-Limit`/`X-RateLimit-Remaining`, returns `429` + `Retry-After` on burst, and fails closed (`503`) under `fail_closed` Redis outage. Combined commercial security suite: **502 passed, 7 skipped, 0 failed** (`48.82 s`). |
| **C03** | Complete Customer Voice Agent & Manager Voice Copilot | **PLANNED** | Next immediate phase. Real faster-whisper/Piper engines and Group D tool calling exist; remaining gaps: improve tool-selection recall (e.g. `SO-778` case from report 16), per-role held-out evaluation sets, end-to-end microphone capture check, and full customer + manager voice journey verification. |
| **C04** | Real-Time Conversational Performance | **PLANNED** | Current measured baseline (report 16): median **6,859 ms** total turn (ASR 1,591 ms, LLM 4,879 ms, TTS 194 ms). Target: streaming LLM-to-TTS, bounded buffers, cancellation propagation, and cold/warm profiling. |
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
