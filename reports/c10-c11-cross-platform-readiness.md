# Selia — C10 (Android Capacitor 7) & C11 (Windows Tauri v2) Native Execution & Qualification Report

- **Branch:** `feat/selia-commercial-production`
- **Build Evidence JSON:** [c10_c11_native_builds.json](file:///c:/Users/omar/Documents/Sales%20agent/evidence/commercial/c10_c11_native_builds.json)
- **Updated:** 2026-12-13

---

## 1. Independent Native Acceptance Matrix

| Dimension | Status | Verified Build / Runtime Evidence |
|---|---|---|
| **Shared Native Foundation (`native_bridge.js`, `api_client.js`)** | **`PASS`** | **7/7** Node.js behavioral tests (`387.9 ms`) + **407/407** Python CSP/security tests (`2.78 s`). Verified `@aparajita/capacitor-secure-storage@7.1.6` exact `@PluginMethod` signatures (`internalSetItem`, `internalGetItem`, `internalRemoveItem`). |
| **Android Toolchain (Per-User, Zero UAC)** | **`PASS`** | Installed **Microsoft Build of OpenJDK `21.0.13.1` LTS** (`SHA-256: 206e1fff36e6651cf3317901f185b66e755b4a4cbac916260b3595444deb5452`, host Zulu JDK 25 preserved), **Android SDK API 35**, Build-Tools `35.0.0` & `34.0.0`, and **`adb 1.0.41` (`37.0.3-16887417`)** via [setup_android_per_user.ps1](file:///c:/Users/omar/Documents/Sales%20agent/scripts/setup_android_per_user.ps1). |
| **Android APK Compilation (`gradlew.bat assembleDebug`)** | **`PASS`** | **`BUILD SUCCESSFUL in 6m 32s`** (`166` tasks executed, Gradle `8.11.1`, Capacitor `7.1.0`, Package `ma.selia.commercial`). Output: `apps/mobile/android/app/build/outputs/apk/debug/app-debug.apk` (**`4,125,266` bytes**, SHA-256: `CA3603410D3F7EAF0C1F74CFD628598BCDC2161E168B2B46A914B495DABABD7D`). |
| **Android Runtime Acceptance (Emulator / Device)** | **`NOT TESTED`** | `adb devices` reported 0 attached devices/emulators; ready to install & run `app-debug.apk` once an AVD or authorized physical device is connected. |
| **Windows Toolchain (MSVC 2022 + Rust + WebView2)** | **`PASS`** | Confirmed `C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools` (`cl.exe 19.44.35230 x64`, `link.exe 14.44.35207`), per-user `rustc 1.100.1` / `cargo 1.100.1`, `WebView2 158.0.4370.61`, and `tauri-cli 2.4.0`. Previous MSVC blocker **removed**. |
| **Windows Executable Compilation (`cargo build`)** | **`PASS`** | Locked `443` crates in [Cargo.lock](file:///c:/Users/omar/Documents/Sales%20agent/apps/desktop/src-tauri/Cargo.lock), generated Selia Carbon/Lime icons, compiled & linked `apps/desktop/src-tauri/target/debug/selia-desktop.exe` (**`13,907,968` bytes**, SHA-256: `E3178F0C4AD534E4835B89FA76C8BFB3172BA80D4ED0FDECD5D38FB4A638832E`). |
| **Windows Credential Manager (`keyring` `windows-native`)** | **`PASS`** | `cargo test` **2/2 PASS in `0.02 s`** (`test_disallowed_key_rejected` + `test_windows_credential_manager_persistence_and_deletion` against live OS Credential Manager). |
| **Windows Runtime Acceptance** | **`PARTIAL`** | Verified live native WebView2 launch (`ALIVE_AFTER_3S=True`, `PID=17284`, `WINDOW_TITLE=Selia — Commercial & Voice Intelligence`, `CLEAN_EXIT=True`). Full interactive login + voice WebSocket walkthrough pending live backend session test. |
| **Linux Desktop Compilation** | **`PLANNED`** | `Cargo.toml` configured with `sync-secret-service`; reproducible via Docker container (`libwebkit2gtk-4.1-dev`, `libsecret-1-dev`, `cargo`). |
| **iOS & macOS Compilation / Signing** | **`BLOCKED (Apple Hardware)`** | Requires macOS + Xcode + Apple Developer certificates. |

---

## 2. Visual Approval Gate Preserved
- Zero production frontend pages (`src/frontend/*.html`) were replaced; both `app-debug.apk` and `selia-desktop.exe` package only the isolated Carbon `#0B0B0B` / Lime `#C5F536` native qualification shell (`apps/mobile/www/`) with environment selector, RS256 login/logout controls, and microphone probe.
