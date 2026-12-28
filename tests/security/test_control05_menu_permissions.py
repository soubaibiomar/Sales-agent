"""
Control 05, frontend side: the menu hides a page when the user lacks the permission that the page's
own API requires. PAGE_PERMISSIONS in app_shell.js is a copy of server rules, so this test asks the
real routes. If a route changes its permission, the menu must follow.
"""
import asyncio
import re
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from src.backend.core.auth_middleware import SecurityContext, get_security_context
from src.backend.core.policy_service import DEFAULT_ROLE_PERMISSIONS
from src.backend.main import app

SHELL = (Path(__file__).resolve().parents[2] / "src/frontend/js/app_shell.js").read_text(encoding="utf-8")
BLOCK = SHELL[SHELL.index("const PAGE_PERMISSIONS = {"):]
MENU = dict(re.findall(r"'([a-z_]+\.html)': '([a-z_]+:[a-z_]+)'", BLOCK[:BLOCK.index("};")]))

# The API call without which each page has nothing to show.
PAGE_API = {
    "analytics_dashboard.html": ("GET", "/analytics/sales"),
    "ai_operations_dashboard.html": ("GET", "/observability/ai-metrics"),
    "voice_observability.html": ("GET", "/observability/voice-metrics"),
    "workflow_reliability_dashboard.html": ("GET", "/observability/alerts"),
    "release_console.html": ("GET", "/observability/health"),
    "saas_admin_dashboard.html": ("GET", "/saas/subscription"),
    "approvals.html": ("GET", "/approvals/pending"),
    "procurement.html": ("GET", "/procurement/purchase-orders"),
    "workflows.html": ("GET", "/workflows/executions"),
    "notifications.html": ("GET", "/notifications/history"),
    "integrations.html": ("GET", "/integrations/status"),
    "voice_copilot.html": ("POST", "/voice/copilot/command"),
}


def test_every_gated_page_is_checked_here():
    assert set(MENU) == set(PAGE_API)


@pytest.mark.parametrize("page", sorted(PAGE_API))
def test_the_menu_asks_for_the_permission_that_the_page_api_requires(page):
    method, path = PAGE_API[page]

    async def call():
        # A signed-in user without a role or permission: the refusal names what is missing.
        app.dependency_overrides[get_security_context] = lambda: SecurityContext(
            user_id="u", tenant_id="t", email="u@example.test", roles=[], permissions=[], mfa_verified=True, jti="j", correlation_id="c")
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
                return await c.request(method, f"/api/v1{path}")
        finally:
            app.dependency_overrides.pop(get_security_context, None)

    r = asyncio.run(call(), loop_factory=asyncio.SelectorEventLoop)
    assert r.status_code == 403, r.text
    assert f"Missing required permission: {MENU[page]}" in r.text


@pytest.mark.parametrize("role", ["sales_rep", "sales_representative"])
def test_a_sales_rep_has_none_of_the_gated_permissions(role):
    assert not set(MENU.values()) & set(DEFAULT_ROLE_PERMISSIONS[role])


def test_a_tenant_admin_can_open_every_gated_page():
    assert set(MENU.values()) <= set(DEFAULT_ROLE_PERMISSIONS["tenant_admin"])
