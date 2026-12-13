# Selia — C10 (Capacitor Mobile) & C11 (Tauri Desktop) Cross-Platform Readiness & Foundation Report

- **Branch:** `feat/selia-commercial-production`
- **Status:**
  - **Shared Native Bridge & Native Auth Integration (Tasks 01–02):** **`PASS`** (`5/5` Node.js behavioral tests in `486.9 ms` + `407/407` Python CSP/security tests in `5.11 s`)
  - **Capacitor 7 Mobile Foundation (`apps/mobile/`):** **`PARTIAL (Foundation & CLI 7.1.0 Verified; Native APK Build Pending Android SDK + JDK 21)`**
  - **Tauri v2 Desktop Foundation (`apps/desktop/`):** **`PARTIAL (Foundation, Rust 1.100.1 & CLI 2.4.0 Verified; Windows Linking Blocked Solely on Elevated MSVC Build Tools)`**
  - **iOS & macOS Native Compilation/Signing:** **`BLOCKED (Apple Hardware / macOS + Xcode Required)`**
  - **Linux Packaging:** **`PLANNED (Reproducible via Docker Container Once C08/C09 UI Approved)`**
- **Updated:** 2026-12-13

---

## 1. Corrected Local Toolchain Audit (Per-User vs. Elevated)

Per Task 03, non-admin per-user tools were installed and verified cleanly without UAC elevation and without modifying existing global JDK 25:

| Toolchain Component | Status | Measured Version / Location | Elevation Required? |
|---|---|---|---|
| **Node.js / npm** | `VERIFIED` | `Node v24.18.0`, `npm 11.16.0` | No |
| **Capacitor CLI (`apps/mobile`)** | `VERIFIED` | `@capacitor/cli 7.1.0`, `@capacitor/core 7.1.0`, `@capacitor/android 7.1.0` | No |
| **Tauri CLI (`apps/desktop`)** | `VERIFIED` | `@tauri-apps/cli 2.4.0` | No |
| **Rust & Cargo (Per-User)** | `VERIFIED` | `rustc 1.100.1 (20ddd0171 2026-11-25)`, `cargo 1.100.1` in `%USERPROFILE%\.cargo\bin` | **No** (installed per-user without UAC) |
| **Microsoft Edge WebView2** | `VERIFIED` | `158.0.4370.61` (`C:\Program Files (x86)\Microsoft\EdgeWebView\Application`) | No (pre-installed on Windows 11) |
| **Existing Host JDK** | `PRESERVED` | `OpenJDK 25.0.4.1 LTS` (Zulu 25) — untouched | N/A |
| **JDK 21 + Android SDK (`adb`, API 35)** | `NOT INSTALLED (Per-User Zip Supported)` | Can be extracted per-user to `%LOCALAPPDATA%\selia-toolchains\` (Temurin 21 zip + Android `commandlinetools-win` zip) without UAC and without overriding global `JAVA_HOME` | **No** |
| **MSVC 2022 C++ Build Tools (`link.exe` + Windows SDK)** | **`BLOCKED (Owner Elevation Required)`** | Exact single Windows component requiring Administrator UAC (`IsAdmin=False`); confirmed by Rustup warning `installing msvc toolchain without its prerequisites` | **Yes (Administrator)** |
| **macOS / Xcode** | `BLOCKED (OS)` | Host OS is Windows 11 | Apple hardware required |

**Exact Reproducible Owner Command for the Single Elevated Windows Prerequisite (MSVC Build Tools):**
```powershell
# Run in an Administrator PowerShell window:
winget install -e --id Microsoft.VisualStudio.2022.BuildTools --override "--quiet --wait --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
```

---

## 2. Hardened Shared Native Bridge & Auth Integration (Tasks 01–02 — `PASS`)

Implemented in [native_bridge.js](file:///c:/Users/omar/Documents/Sales%20agent/src/frontend/js/native_bridge.js) and integrated into [api_client.js](file:///c:/Users/omar/Documents/Sales%20agent/src/frontend/js/api_client.js), verified by real behavioral tests in [test_native_bridge_behavior.mjs](file:///c:/Users/omar/Documents/Sales%20agent/tests/frontend/test_native_bridge_behavior.mjs):

1. **Fail-Closed Native Secure Storage:** On `'capacitor'` and `'tauri'`, if the native secure-storage plugin/command is unavailable, calls reject with `NATIVE_SECURE_STORAGE_UNAVAILABLE` and **never** downgrade to `sessionStorage` or `localStorage`.
2. **Canonical Trusted-Origin Allowlist:** `configure({ trustedOrigins, allowLoopbackDev })` rejects untrusted HTTPS domains, embedded credentials (`user:pass@`), unexpected ports, paths, query strings, fragments, and loopback HTTP unless `allowLoopbackDev: true` is explicitly enabled.
3. **Complete WebSocket Lifecycle:** `releaseAllMedia()` and `safeLogoutCleanup()` permanently close managed socket controllers and cancel pending reconnect timers. Auth close codes (`1008`, `4001`, `4003`, `4401`, `4403`) stop retries immediately; rapid short-lived disconnects (`< 5 s`) cannot reset the retry budget; total recovery duration is capped (`30 s`).
4. **Native Auth Flow:** Access tokens live in memory on native runtimes; only refresh tokens persist in native secure storage; `login()`, `verifyMfa()`, `restoreSession()` (refresh rotation), and `logout()` (full media/storage wipe) route strictly through the trusted backend origin.

---

## 3. Native Foundations Created (Tasks 04–05 — Isolated Dev Shell Only)

- **Mobile (`apps/mobile/`):** Version-pinned Capacitor `7.1.0` (`package.json`, `capacitor.config.json` with `androidScheme: "https"` and `cleartext: false`, `android-permissions.xml` with `INTERNET`, `RECORD_AUDIO`, `MODIFY_AUDIO_SETTINGS`, `POST_NOTIFICATIONS`, and isolated Carbon `#0B0B0B` / Lime `#C5F536` dev shell `www/index.html`).
- **Desktop (`apps/desktop/`):** Version-pinned Tauri `2.4.0` (`package.json`, `src-tauri/Cargo.toml`, `src-tauri/tauri.conf.json` with strict CSP, least-privilege `src-tauri/capabilities/default.json` granting **only** `core:default` and `notification:default` — zero broad `fs`/`shell` permissions — and `src-tauri/src/main.rs` implementing allowlisted OS keyring `secure_storage_get/set/remove`).
- **Acceptance Honesty:** Configuration and CLI verification alone do **not** constitute native runtime acceptance (`PASS`). Actual Android debug APK execution (emulator/device) and Windows `.exe` runtime acceptance remain `NOT TESTED` until Android SDK + MSVC Build Tools are installed and C08/C09 visual direction is approved.
