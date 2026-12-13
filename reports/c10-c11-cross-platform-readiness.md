# Selia — C10 (Android Capacitor 7) & C11 (Windows Tauri v2) Native Runtime Qualification Report

- **Branch:** `feat/selia-commercial-production`
- **Build & Runtime Evidence:** [c10_c11_native_builds.json](file:///c:/Users/omar/Documents/Sales%20agent/evidence/commercial/c10_c11_native_builds.json), [c11_native_voice_ws_e2e.json](file:///c:/Users/omar/Documents/Sales%20agent/evidence/commercial/c11_native_voice_ws_e2e.json)
- **Updated:** 2026-12-13

---

## 1. Independent Native Acceptance Matrix

| Dimension | Status | Exact Verified Evidence / Blocker |
|---|---|---|
| **Android Compilation (`gradlew.bat assembleDebug`)** | **`PASS`** | **`BUILD SUCCESSFUL in 6m 32s`** (`166` tasks, Gradle `8.11.1`, Microsoft OpenJDK `21.0.13.1`, SDK API 35, Capacitor `7.1.0`, `@aparajita/capacitor-secure-storage@7.1.6`). `app-debug.apk`: `4,125,266` bytes, SHA-256 `CA3603410D3F7EAF0C1F74CFD628598BCDC2161E168B2B46A914B495DABABD7D`. |
| **Android Runtime & On-Device Keystore** | **`NOT TESTED / BLOCKED (No Device/AVD)`** | `adb devices` = 0 attached devices; `emulator.exe` not installed; Windows WHPX status query requires elevation. |
| **Windows Release Compilation (`npx tauri build`)** | **`PASS`** | Release `selia-desktop.exe`: **`9,475,584` bytes**, SHA-256 `47791DCCDA9D1510D62E0E922AFA56199A2906FA27F379E7E778D9962997817F` (`Cargo.lock` 443 locked crates, Rust `1.100.1`, MSVC `19.44.35230 x64`). |
| **Windows NSIS Development Installer** | **`PASS (Unsigned Dev Installer)`** | `Selia_0.1.0_x64-setup.exe`: **`2,053,574` bytes**, SHA-256 `0C2E75D3F6FBC66EA55773ED55AAD8D0F9EDFC41980B441F61C787656B18D209` (`TAURI_NSIS_EXIT=0`, explicitly unsigned development build — not commercially signed). |
| **Windows Credential Manager (`keyring` `windows-native`)** | **`PASS`** | Live OS Credential Manager write -> read -> delete -> `None` + disallowed-key rejection verified via `cargo test` (**2/2 PASS in `0.02 s`**). |
| **Native Auth, MFA & Origin Hardening** | **`PASS (Behavioral + Shell)`** | Locked pre-authorized dev profiles (zero arbitrary UI origin injection), added TOTP MFA challenge UI (`mfa_required` never reported as authenticated), startup session restore after backend init, **7/7** Node.js behavioral tests (`571.3 ms`). |
| **Genuine Authenticated Native Voice WebSocket** | **`PASS`** | Verified live RS256 `POST /api/v1/voice/sessions` -> `/api/v1/voice/ws/{session_id}?token=...` -> `SESSION_INITIALIZED` disclosure -> `80,960` PCM16 bytes sent -> real `faster-whisper` ASR (`"Bonjour, quel est le prix du panneau solaire ?"`) -> DB-grounded `1800.00 MAD` -> `341,840` Piper TTS WAV bytes received -> `BARGE_IN_CONFIRMED` -> invalid token `4401` rejected ([test_c11_native_auth_and_voice_ws_e2e.py](file:///c:/Users/omar/Documents/Sales%20agent/tests/voice/test_c11_native_auth_and_voice_ws_e2e.py)). |
| **Windows GUI Runtime** | **`PARTIAL`** | Release `selia-desktop.exe` launches cleanly (`Selia — Commercial & Voice Intelligence`) and exits cleanly; full interactive click-through inside WebView2 pending human/UI automation test. |
| **Linux / iOS / macOS** | **`PLANNED` (Linux); `BLOCKED` (iOS/macOS)** | Linux `sync-secret-service` configured in `Cargo.toml`; Apple builds require macOS + Xcode. |
