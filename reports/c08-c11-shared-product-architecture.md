# Selia — Shared Cross-Platform Commercial Application Architecture (Task 08)

- **Branch:** `feat/selia-commercial-production`
- **Targets:** Web · Android (Capacitor 7) · iOS (Capacitor 7) · Windows (Tauri v2) · macOS (Tauri v2) · Linux (Tauri v2)
- **Principle:** **One authoritative shared frontend (`src/frontend/`)** packaged deterministically across all platforms via `scripts/prepare_native_assets.mjs` — zero duplicated business workflows, zero competing UI rewrites.

---

## 1. Platform Adapter Boundary (Minimal & Justified)

| Layer | Shared Across All 6 Platforms | Platform-Specific Adapter Only |
|---|---|---|
| **UI, Design System & GSAP `3.12.7`** | `src/frontend/` (Carbon `#0B0B0B`, Lime `#C5F536`, Soft Lime `#DFFF9A`, Off-White `#F5F6F2`, Graphite `#292929`, rounded S ribbon, 9-state Organic AI Sphere, curved mobile tab bar) | Responsive viewport & touch/safe-area CSS (`env(safe-area-inset-*)`) |
| **Auth & API Transport** | `src/frontend/js/api_client.js` (RS256 Bearer, single-use refresh rotation, Step-Up MFA, `sessionEpoch` logout-race guard, zero `X-Tenant-ID`) | `native_bridge.js` origin resolver (`https://` allowlist) |
| **Refresh Credential Storage** | Unified `SeliaNative.secureStorage` interface (fail-closed on native) | Web: `sessionStorage` · Android: `@aparajita/capacitor-secure-storage@7.1.6` (Keystore) · iOS: Keychain · Windows: `keyring` `windows-native` · macOS: `apple-native` · Linux: `sync-secret-service` |
| **Live Voice & Audio** | `AudioWorklet` (`pcm-worklet.js`, 16 kHz PCM16) + bounded `createReconnectingVoiceSocket` (`/api/v1/voice/ws/{session_id}`) | Android `RECORD_AUDIO` / iOS `NSMicrophoneUsageDescription` / WebView2 permission prompt |
| **Notifications & Lifecycle** | `SeliaNative.notify()` + background GSAP pause & mic release | `@capacitor/local-notifications` · `tauri-plugin-notification` · Web Notifications API |

---

## 2. All 12 Commercial Modules Mapped to Existing Authoritative APIs

| # | Commercial Module | Authoritative Backend APIs | Proposed C08/C09 Layout Zone |
|---|---|---|---|
| 1 | **Executive Dashboard** | `/api/v1/analytics/overview`, `/api/v1/analytics/sales` | Direction C Shell + Direction A KPI Bento |
| 2 | **CRM (Leads, Accounts, Pipeline)** | `/api/v1/crm/*`, `/api/v1/opportunities/*` | Direction A Pipeline & Table Views |
| 3 | **AI Voice Agents (Customer & Manager)** | `/api/v1/voice/sessions`, `/api/v1/voice/ws/{id}`, `/api/v1/voice/copilot/*` | Direction B Organic AI Sphere Workspace |
| 4 | **Live Telephone Workspace** | `/api/v1/telephony/*`, Asterisk AudioSocket + AMI Handoff | Direction B Live Call & Handoff Controls |
| 5 | **Commercial Transactions (Quotes, Orders, Invoices, Payments)** | `/api/v1/quotations/*`, `/api/v1/orders/*`, `/api/v1/payments/*`, `/api/v1/invoices/*` | Direction A Commercial Editor + Authoritative Totals |
| 6 | **Inventory & Procurement** | `/api/v1/inventory/*`, `/api/v1/procurement/*`, `/api/v1/logistics/*` | Direction A Operational Tables |
| 7 | **Predictive Intelligence (Lead / Forecast / Churn)** | `/api/v1/mlops/*` (RS256 commercial bridge; synthetic disclosure badge) | Direction A Analytics Cards |
| 8 | **AI Agent Management & Approvals** | `/api/v1/ai/*`, `/api/v1/approvals/*` | Direction C Governance + MFA Confirmations |
| 9 | **Telephone Administration (Multi-Tenant)** | `/api/v1/telephony/configs` (PostgreSQL `FORCE RLS` + MFA) | Direction A Admin Table |
| 10 | **MLOps Lab & Drift Monitoring** | `/api/v1/mlops/overview`, `/api/v1/mlops/drift` | Direction A Observability Panel |
| 11 | **Notifications & Workflows** | `/api/v1/notifications/*`, `/api/v1/workflows/*` | Direction C Notification Drawer |
| 12 | **User, Role & Tenant Administration** | `/api/v1/auth/*`, `/api/v1/users/*`, `/api/v1/tenants/*` | Direction C Settings & RBAC Matrix |
