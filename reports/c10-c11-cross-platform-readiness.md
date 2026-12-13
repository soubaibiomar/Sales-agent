# Selia — C10 (Capacitor Mobile) & C11 (Tauri Desktop) Cross-Platform Readiness Assessment

- **Branch:** `feat/selia-commercial-production`
- **Status:** **PLANNED / PREPARED** (No native app packaged yet; awaiting owner approval of the C08/C09 UI direction before wrapping production screens)
- **Assessment Date:** 2026-12-13

---

## 1. Local Build Toolchain Audit (Measured on Owner Machine — Windows 11)

| Toolchain Component | Status | Measured Version / Path | Required For |
|---|---|---|---|
| **Node.js** | `FOUND` | `v24.18.0` (`C:\Program Files\nodejs\node.exe`) | Capacitor CLI, Tauri CLI |
| **npm** | `FOUND` | `11.16.0` | Package & wrapper orchestration |
| **Java (JDK)** | `FOUND` | `OpenJDK 25.0.4.1 LTS` (Zulu 25) — *note: Android Gradle Plugin typically targets JDK 17/21* | Capacitor Android (Gradle) |
| **Android SDK / `adb`** | `MISSING` | `ANDROID_HOME` and `ANDROID_SDK_ROOT` unset; `adb` not in PATH | Capacitor Android APK build & emulator |
| **Rust (`rustc` / `cargo`)** | `MISSING` | Not installed | Tauri v2 Windows `.exe` / `.msi` build |
| **macOS / Xcode** | `BLOCKED (OS)` | Host is Windows | Capacitor iOS `.ipa` & Tauri macOS `.dmg` signing |
| **Linux Build Host / Container** | `PARTIAL` | Docker available locally for Linux AppImage/deb cross-builds | Tauri Linux packaging |

---

## 2. Frontend Architecture Compatibility with Capacitor & Tauri

Selia's existing frontend (`src/frontend/`) is **framework-light static HTML + modular ES5/ES6 JS + CSS + locally bundled GSAP `3.12.7`** with **zero external CDN dependencies** and strict `Content-Security-Policy: script-src 'self'`.

This makes it **exceptionally well-suited** for both Capacitor (`webDir: "src/frontend"`) and Tauri v2 (`frontendDist: "../src/frontend"`):

| Concern | Current Web Implementation | Required Native Adapter (C10 / C11) |
|---|---|---|
| **Backend Connectivity** | Same-origin relative `/api/v1/*` and `/ws/*` via [api_client.js](file:///c:/Users/omar/Documents/Sales%20agent/src/frontend/js/api_client.js) | Add configurable `SELIA_API_BASE_URL` (HTTPS/WSS) in `api_client.js` when `window.location.protocol` is `capacitor:` or `tauri:` while preserving strict CSP `connect-src`. |
| **Authentication & Secure Credential Storage** | RS256 access/refresh tokens in `sessionStorage` (`salesai.session`) — zero `localStorage` | Keep access token in memory; store refresh token in **Android Keystore / iOS Keychain** (`@capacitor-community/secure-storage` or `capacitor-secure-storage-plugin`) on mobile and **Windows Credential Manager / OS Keyring** (`tauri-plugin-stronghold` or `keyring`) on desktop. Never store secrets in plain `localStorage`. |
| **Microphone & Voice WebSocket** | Browser `navigator.mediaDevices.getUserMedia` + `WebSocket` | Android: declare `RECORD_AUDIO`, `MODIFY_AUDIO_SETTINGS`, `INTERNET` in `AndroidManifest.xml` and request runtime permission before opening Voice WebSocket. iOS: add `NSMicrophoneUsageDescription` in `Info.plist`. Tauri Windows: WebView2 natively prompts and supports `getUserMedia` + `wss://`. |
| **Push / Native Notifications** | In-app SSE/polling & backend notification orchestrator | Android/iOS: `@capacitor/local-notifications` (offline/local) + Firebase/APNs only when owner authorizes cloud messaging. Tauri: `tauri-plugin-notification` (native Windows Toast). |
| **App Lifecycle & Backgrounding** | Browser tab `beforeunload` kills GSAP timelines and closes WebSockets | Hook Capacitor `App.addListener('appStateChange')` and Tauri window focus/close events to pause continuous GSAP sphere loops, release microphone streams, and cleanly close/reconnect Voice WebSockets. |

---

## 3. Concrete Platform Blockers & Pre-Packaging Checklist

1. **Owner UI Approval Gate (Prerequisite):** Do not package legacy terracotta/olive production screens into mobile/desktop installers until the owner selects Direction A, B, or C from [c08-c09-design-review-package.md](file:///c:/Users/omar/Documents/Sales%20agent/reports/c08-c09-design-review-package.md).
2. **C10 Android Blocker:** Install Android Studio / Command-Line Tools (Android SDK API 34+, Build-Tools, Platform-Tools/`adb`, JDK 17/21) before running `npx cap add android && npx cap sync android`.
3. **C10 iOS Blocker:** Cannot compile or sign `.ipa` on Windows; generate Capacitor iOS project config and document macOS Xcode signing workflow explicitly.
4. **C11 Windows Blocker:** Install `rustup` (`rustc` + `cargo`) and Visual Studio C++ Build Tools (Desktop development with C++) before running `npm run tauri build` (WebView2 is already standard on Windows 11).

---

## 4. Implementation Sequence (Post-UI Approval)

1. Parameterize `api_client.js` base URL + secure native token bridge (preserving 100% of existing web CSP/security tests).
2. Initialize `apps/mobile/` (Capacitor v6/v7 pointing to built `src/frontend/` assets) -> verify Android debug APK on emulator/device.
3. Initialize `apps/desktop/` (Tauri v2 pointing to `src/frontend/` assets) -> verify Windows `.exe`/`.msi` installer locally.
4. Preserve all backend services, PostgreSQL RLS, RS256/MFA auth, and frozen academic MLOps subsystem untouched.
