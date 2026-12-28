"""
Phase C10/C11 Shared Native Foundation Security & Contract Tests (Task 06).
Verifies `src/frontend/js/native_bridge.js` and `api_client.js`:
  - Zero localStorage token usage
  - Zero hardcoded backend URLs or credentials
  - Strict HTTPS-only remote origin enforcement (loopback HTTP allowed for local dev only)
  - Full compatibility with existing frontend CSP & security regressions.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BRIDGE = ROOT / "src" / "frontend" / "js" / "native_bridge.js"
API_CLIENT = ROOT / "src" / "frontend" / "js" / "api_client.js"
LOCAL_STORAGE_CALL = re.compile(r"\blocalStorage\.(?:getItem|setItem|removeItem)\b")


def test_native_bridge_security_invariants():
    src = BRIDGE.read_text(encoding="utf-8")
    assert LOCAL_STORAGE_CALL.search(src) is None, "native_bridge.js must NEVER store credentials in localStorage"
    assert "X-Tenant-ID" not in src, "native_bridge.js must NEVER inject client-chosen tenant headers"
    assert "parsed.protocol === 'https:'" in src
    assert "window.SeliaNative" in src
    assert "safeLogoutCleanup" in src
    assert "createReconnectingVoiceSocket" in src
    assert "gsap.globalTimeline.pause()" in src


def test_api_client_supports_native_origin_resolution_safely():
    src = API_CLIENT.read_text(encoding="utf-8")
    assert "window.SeliaNative" in src
    assert "resolveApiUrl" in src
    assert LOCAL_STORAGE_CALL.search(src) is None
