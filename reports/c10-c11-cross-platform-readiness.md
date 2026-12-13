# Selia — C10 (Capacitor Mobile) & C11 (Tauri Desktop) Cross-Platform Qualification Report

- **Branch:** `feat/selia-commercial-production`
- **Updated:** 2026-12-13

---

## 1. Independent Acceptance Status Matrix

| Dimension | Status | Verified Evidence / Exact Blocker |
|---|---|---|
| **Shared Native Foundation (`native_bridge.js` + `api_client.js`)** | **`PASS`** | **7/7** Node.js behavioral tests (`387.9 ms`, [test_native_bridge_behavior.mjs](file:///c:/Users/omar/Documents/Sales%20agent/tests/frontend/test_native_bridge_behavior.mjs)) + **407/407** Python CSP/security tests (`2.78 s`). Covers fail-closed native storage, canonical origin allowlist, origin-switch credential wipe, logout-vs-refresh epoch race immunity, bounded WebSocket reconnect, and mic cleanup. |
| **Native Asset Packaging (`scripts/prepare_native_assets.mjs`)** | **`PASS`** | Deterministically packages `native_bridge.js`, `api_client.js`, `gsap.min.js` + SHA-256 `asset-manifest.json` inside `apps/mobile/www/vendor/`. Verified all 8 files inside generated `apps/mobile/android/app/src/main/assets/public/` with zero references outside `webDir`. |
| **Android Native Project & Plugins (`apps/mobile/`)** | **`PASS (Project & Manifest Generated)`** | `npm run cap:android` generated `apps/mobile/android/` registering `@aparajita/capacitor-secure-storage@7.1.6` (MIT, Android Keystore), `@capacitor/app@7.0.1`, and `@capacitor/local-notifications@7.0.1`. `scripts/sync_android_permissions.mjs` injected and verified `INTERNET`, `RECORD_AUDIO`, `MODIFY_AUDIO_SETTINGS`, and `POST_NOTIFICATIONS` inside `AndroidManifest.xml`. |
| **Android Debug APK Compilation (`gradlew assembleDebug`)** | **`BLOCKED (Network Bandwidth for JDK 21 + SDK 35 Download)`** | Reproducible per-user script [setup_android_per_user.ps1](file:///c:/Users/omar/Documents/Sales%20agent/scripts/setup_android_per_user.ps1) (zero UAC, preserves Zulu JDK 25) hit `~48 KB/s` CDN throttling on the 195.9 MB Temurin JDK 21 zip (~70 min ETA). |
| **Android Runtime Acceptance (Emulator / Device)** | **`NOT TESTED`** | Awaits completed Gradle debug APK + Android emulator or authorized physical device. |
| **Windows Tauri Foundation (`apps/desktop/`)** | **`PARTIAL (CLI 2.4.0, Rust 1.100.1 & Native Keyring Configured)`** | Per-user `rustc 1.100.1` + `cargo 1.100.1` + `tauri-cli 2.4.0` + `WebView2 158.0.4370.61` verified. `Cargo.toml` explicitly pins `keyring = { version = "3.6", default-features = false, features = ["windows-native"] }` (plus `apple-native` on macOS and `sync-secret-service` on Linux) — zero mock credential store fallback. Least-privilege `capabilities/default.json` grants only `core:default` and `notification:default`. |
| **Windows Tauri Compilation (`.exe` / NSIS)** | **`BLOCKED (Owner Admin Elevation for MSVC Build Tools)`** | `vswhere.exe` absent; MSVC 2022 C++ Build Tools (`link.exe` + Windows SDK) requires Administrator UAC (`IsAdmin=False`). |
| **Windows Tauri Runtime Acceptance** | **`NOT TESTED`** | Awaits elevated MSVC Build Tools installation and compiled `.exe`. |
| **Linux Desktop Build (Tauri v2)** | **`PLANNED`** | Target-specific `sync-secret-service` configured in `Cargo.toml`; reproducible via Ubuntu/Debian Docker container (`libwebkit2gtk-4.1-dev`, `libsecret-1-dev`, `cargo`) once C08/C09 UI direction is approved. |
| **iOS & macOS Compilation / Signing** | **`BLOCKED (Apple Hardware)`** | Requires macOS + Xcode + Apple Developer signing certificates. |

---

## 2. Trusted Backend Environment Profiles (Task 04)

Unverified domain assumptions (`https://api.selia.ma`) were removed from `apps/mobile/www/index.html` and replaced with explicit environment templates in [env-profiles.json](file:///c:/Users/omar/Documents/Sales%20agent/apps/mobile/www/env-profiles.json):
- `local-windows`: `http://127.0.0.1:8000` (`allowLoopbackDev: true`, non-production only)
- `android-emulator`: `http://10.0.2.2:8000` (`allowLoopbackDev: true`, non-production only)
- `physical-device-lan`: explicit local HTTPS reverse proxy required (`allowLoopbackDev: false`)
- `commercial-production`: explicit owner-authorized HTTPS domain required (`allowLoopbackDev: false`)

Switching backend origin automatically invokes `SeliaNative.safeLogoutCleanup()` so credentials cannot leak across environments.

---

## 3. Exact Reproducible Owner Commands to Unblock Native Builds

```powershell
# 1. Android per-user JDK 21 + Android SDK 35 (NO admin required; preserves Zulu JDK 25):
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\setup_android_per_user.ps1"

# 2. Windows MSVC 2022 C++ Build Tools (Run in an Administrator PowerShell window):
winget install -e --id Microsoft.VisualStudio.2022.BuildTools --override "--quiet --wait --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
```
