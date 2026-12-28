# Selia — C10 (Android Capacitor 7) & C11 (Windows Tauri v2) Native Runtime Qualification Report

- **Branch:** `feat/selia-commercial-production`
- **Build & Runtime Evidence:** [c10_c11_native_builds.json](file:///c:/Users/omar/Documents/Sales%20agent/evidence/commercial/c10_c11_native_builds.json), [c11_native_voice_ws_e2e.json](file:///c:/Users/omar/Documents/Sales%20agent/evidence/commercial/c11_native_voice_ws_e2e.json)
- **Updated:** 2026-12-13

---

## 1. Independent Native Acceptance Matrix

| Dimension | Status | Exact Verified Evidence / Blocker |
|---|---|---|
| **Android Compilation (`gradlew.bat assembleDebug`)** | **`PASS` (Rebuilt from Current Source)** | **`BUILD SUCCESSFUL in 37s`** (`38.1 s` incremental rebuild including `pcm-worklet.js` + MFA/Voice WebSocket shell, Gradle `8.11.1`, Microsoft OpenJDK `21.0.13.1`, SDK API 35, Capacitor `7.1.0`, `@aparajita/capacitor-secure-storage@7.1.6`). Rebuilt `app-debug.apk`: **`4,150,710` bytes**, SHA-256 `5438049D3A2A138EA7955C746CC96BA760847ABAE75395D09841FC2446200357`. |
| **Android Runtime & On-Device Keystore** | **`NOT TESTED / BLOCKED (No Device/AVD)`** | `adb devices` = 0 attached devices; `emulator.exe` not installed; Windows WHPX status query requires elevation. |
| **Windows Release Compilation (`npx tauri build`)** | **`PASS`** | Release `selia-desktop.exe`: **`9,475,584` bytes**, SHA-256 `47791DCCDA9D1510D62E0E922AFA56199A2906FA27F379E7E778D9962997817F` (`Cargo.lock` 443 locked crates, Rust `1.100.1`, MSVC `19.44.35230 x64`). |
| **Windows NSIS Development Installer** | **`PASS` (Unsigned Dev Installer — Install/Launch/Uninstall Verified)** | `Selia_0.1.0_x64-setup.exe`: **`2,053,574` bytes**, SHA-256 `0C2E75D3F6FBC66EA55773ED55AAD8D0F9EDFC41980B441F61C787656B18D209`. Verified silent per-user install (`%LOCALAPPDATA%\Selia\selia-desktop.exe`), live window launch (`NSIS_APP_ALIVE=True`, `Selia — Commercial & Voice Intelligence`), clean shutdown, and clean silent uninstall (`UNINSTALLED_CLEAN=True`). Explicitly unsigned development build. |
| **Windows Credential Manager (`keyring` `windows-native`)** | **`PASS`** | Live OS Credential Manager write -> read -> delete -> `None` + disallowed-key rejection verified via `cargo test` (**2/2 PASS in `0.02 s`**). |
| **Native Auth, MFA & AudioWorklet Hardening** | **`PASS` (Behavioral + Shell)** | Locked pre-authorized dev profiles, added TOTP MFA challenge UI (`mfa_required` never reported as authenticated), upgraded mic capture to `AudioWorklet` ([pcm-worklet.js](file:///c:/Users/omar/Documents/Sales%20agent/apps/mobile/www/pcm-worklet.js)) gated strictly on `SESSION_INITIALIZED`, surfaced playback errors, added `playbackGeneration` stale-audio guard & `64 KB` WS backpressure drop. |
| **Backend Voice WebSocket Integration** | **`PASS` (Backend Integration Only)** | Verified RS256 `POST /api/v1/voice/sessions` -> `/api/v1/voice/ws/{session_id}` -> exact **`4401`** close code on invalid token -> `SESSION_INITIALIZED` -> `80,960` PCM16 bytes -> `faster-whisper` ASR -> DB-grounded `1800.00 MAD` -> `341,840` Piper TTS WAV bytes -> `BARGE_IN_CONFIRMED` ([c11_native_voice_ws_e2e.json](file:///c:/Users/omar/Documents/Sales%20agent/evidence/commercial/c11_native_voice_ws_e2e.json)). Explicitly classified as backend integration, not native WebView2/Android GUI runtime. |
| **Windows GUI Runtime** | **`PARTIAL`** | Release & NSIS-installed `selia-desktop.exe` launch and exit cleanly; full interactive WebView2 GUI click-through & live mic session pending. |
| **Linux / iOS / macOS** | **`PLANNED` (Linux Dockerfile Ready); `BLOCKED` (iOS/macOS)** | Added isolated [Dockerfile.linux-build](file:///c:/Users/omar/Documents/Sales%20agent/apps/desktop/Dockerfile.linux-build) (`rust:1.86-bookworm`, `libwebkit2gtk-4.1-dev`, `libsecret-1-dev`); Apple builds require macOS + Xcode. |
