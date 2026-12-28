"""
Control 05 (function-level authorization, P0): the voice callback list and the app-wide login-only guard.

GET /api/v1/voice/callbacks returns callers' names and phone numbers. It used to need only a login, so
any role of the tenant, `customer` included, could read them; POST on the same path could add entries.

The expected roles are listed by hand on purpose, so widening a role later fails here.
"""
import inspect
import re

import pytest
from fastapi.routing import APIRoute

from src.backend.api import voice
from src.backend.core.policy_service import DEFAULT_ROLE_PERMISSIONS
from src.backend.main import app
from src.backend.voice.telephony import VoiceCallbackQueue
from tests.security.test_group_a_p0_regressions import MGR_A, MGR_B, TA, TB, bearer, p0_env

URL = "/api/v1/voice/callbacks"
STAFF = {"super_admin", "tenant_admin", "sales_manager", "sales_representative", "sales_rep", "support_agent"}
REFUSED = set(DEFAULT_ROLE_PERMISSIONS) - STAFF
CALLERS = {TA: ("Amina Tenant-A", "+212611111111"), TB: ("Brahim Tenant-B", "+212622222222")}


@pytest.fixture
def queue(monkeypatch):
    q = VoiceCallbackQueue()
    for tenant, (name, phone) in CALLERS.items():
        q.enqueue_callback(tenant_id=tenant, caller_id=phone, customer_name=name)
    monkeypatch.setattr(voice, "callback_queue", q)
    return q


def _assert_refused(resp, permission):
    assert resp.status_code == 403, resp.text[:200]
    assert resp.json()["detail"]["error"].endswith(f"Missing required permission: {permission}")
    for name, phone in CALLERS.values():
        assert name not in resp.text and phone not in resp.text


def test_customer_is_among_the_refused_roles():
    assert {"customer", "inventory_manager"} <= REFUSED


@pytest.mark.asyncio
@pytest.mark.parametrize("role", sorted(REFUSED) + ["no_such_role"])
async def test_roles_without_conversation_access_get_no_caller_data(role, queue):
    async with p0_env() as (client, _):
        who = bearer(MGR_A, TA, roles=(role,))
        _assert_refused(await client.get(URL, headers=who), "conversations:read")
        _assert_refused(await client.post(URL, headers=who, json={"caller_id": "+212633333333"}), "conversations:write")
        assert len(queue.list_callbacks(TA)) == 1, "a refused request must not be queued"


@pytest.mark.asyncio
@pytest.mark.parametrize("role", sorted(STAFF))
async def test_staff_see_and_add_only_their_own_tenants_callbacks(role, queue):
    async with p0_env() as (client, _):
        for user, own, other in ((MGR_A, TA, TB), (MGR_B, TB, TA)):  # both ways: the hidden entry exists
            who = bearer(user, own, roles=(role,))
            forged = await client.get(URL, headers={**who, "X-Tenant-ID": other})
            assert forged.status_code == 403 and not any(v in forged.text for v in CALLERS[own] + CALLERS[other])
            r = await client.get(URL, headers=who)
            assert r.status_code == 200 and r.json()["tenant_id"] == own, r.text[:200]
            assert [(c["customer_name"], c["caller_id"]) for c in r.json()["callbacks"]] == [CALLERS[own]]
            assert not any(v in r.text for v in CALLERS[other])
        r = await client.post(URL, headers=bearer(MGR_A, TA, roles=(role,)), json={"caller_id": "+212633333333", "tenant_id": TB})
        assert r.status_code == 200 and r.json()["callback"]["tenant_id"] == TA
        assert (len(queue.list_callbacks(TA)), len(queue.list_callbacks(TB))) == (2, 1)


@pytest.mark.asyncio
async def test_no_login_is_refused(queue):
    async with p0_env() as (client, _):
        assert (await client.get(URL)).status_code == 401
        assert (await client.post(URL, json={"caller_id": "+212633333333"})).status_code == 401


# ---------------------------------------------------------------- app-wide guard
# These act only on the caller's own account, session or membership, so a login is enough.
PERMISSION_DEPENDENCIES = {"permission_checker", "_perm_dependency", "require_privileged_mfa"}  # the second is the inbox's own
OWN_ACCOUNT = {"setup_mfa", "logout", "get_current_tenant", "switch_tenant", "get_my_profile", "update_my_profile"}
ROLE_CHECK_IN_BODY = re.compile(r"await _require\w*\(|\b_require\w*\(ctx|not in ctx\.permissions")


def _http_routes(routes):
    for r in routes:
        if isinstance(r, APIRoute):
            yield r
        elif type(r).__name__ == "_IncludedRouter":
            yield from _http_routes(r.original_router.routes)


def _dependency_names(dependant):
    names = set()
    for sub in dependant.dependencies:
        names |= {getattr(sub.call, "__name__", "")} | _dependency_names(sub)
    return names


def _login_only(routes):
    for r in _http_routes(routes):
        names = _dependency_names(r.dependant)
        if "get_security_context" in names and not names & PERMISSION_DEPENDENCIES:
            yield r


def test_every_login_only_route_checks_the_role_or_is_the_callers_own():
    routes = list(_login_only(app.routes))
    assert len(routes) >= 30, "the route walk found too little: it no longer sees the application"
    open_routes = [f"{sorted(r.methods)} {r.path}" for r in routes
                   if r.endpoint.__name__ not in OWN_ACCOUNT and not ROLE_CHECK_IN_BODY.search(inspect.getsource(r.endpoint))]
    assert not open_routes, f"only a login is required: {open_routes}"
