"""
Control 05 (function-level authorization, P0): analytics, observability and subscription routes.

These routes used to need only a login, so any role of a tenant (a customer included) could read
company revenue and forecasts, trigger aggregation, and acknowledge or resolve alerts.

  1. Role matrix: for every route, each role gets 200 or 403, and a refused call changes nothing.
  2. Tenant isolation: the same routes on real PostgreSQL as `sales_app_user` under FORCE RLS.
  3. Guard: a new route in these modules fails here until it asks for a permission.

ROUTES lists the expected roles by hand on purpose. Deriving them from DEFAULT_ROLE_PERMISSIONS
would make the matrix agree with any future widening of a role.
"""
import asyncio
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, FrozenSet, List, Optional

import psycopg
import pytest
from fastapi import APIRouter, Depends
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import src.backend.core.auth_middleware as auth_middleware
import src.backend.core.database as database
from src.ai.model_observability import ModelObservabilityTracker
from src.ai.voice.voice_observability import VoiceObservabilityHarness
from src.backend.api import analytics, observability, saas_admin
from src.backend.core.auth_middleware import SecurityContext, get_security_context, require_permission
from src.backend.core.observability import MetricsCollector
from src.backend.core.policy_service import DEFAULT_ROLE_PERMISSIONS, PolicyService
from src.backend.core.security import SecurityService
from src.backend.main import app
from tests.pg_target import PG_TARGET
from tests.security.test_group_a_p0_regressions import _dev_pg_url

GUARDED_MODULES = (analytics, observability, saas_admin)
ALL_ROLES = sorted(DEFAULT_ROLE_PERMISSIONS)
ADMINS = frozenset({"super_admin", "tenant_admin"})
MANAGERS = ADMINS | {"sales_manager"}


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    permission: str
    roles: FrozenSet[str]
    body: Optional[Dict[str, Any]] = None

    @property
    def id(self) -> str:
        return f"{self.method} {self.path}"


ROUTES: List[Route] = [
    Route("GET", "/analytics/overview", "analytics:read", MANAGERS),
    Route("GET", "/analytics/sales", "analytics:read", MANAGERS),
    Route("GET", "/analytics/pipeline", "analytics:read", MANAGERS),
    Route("GET", "/analytics/commerce", "analytics:read", MANAGERS),
    Route("GET", "/analytics/forecast", "analytics:read", MANAGERS),
    Route("POST", "/analytics/aggregate", "analytics:manage", ADMINS),
    Route("GET", "/observability/health", "observability:read", ADMINS),
    Route("GET", "/observability/ai-metrics", "observability:read", ADMINS),
    Route("GET", "/observability/voice-metrics", "observability:read", ADMINS),
    Route("GET", "/observability/traces", "observability:read", ADMINS),
    Route("GET", "/observability/alerts", "observability:read", ADMINS),
    Route("POST", "/observability/alerts/{alert_id}/acknowledge", "observability:manage", ADMINS),
    Route("POST", "/observability/alerts/{alert_id}/resolve", "observability:manage", ADMINS),
    Route("GET", "/saas/subscription", "tenant:read", ADMINS),
    Route("GET", "/saas/usage", "tenant:read", ADMINS),
    Route("GET", "/saas/quotas", "tenant:read", ADMINS),
    Route("POST", "/saas/quotas/adjust", "saas:manage", ADMINS, {"max_seats": 7}),
]
BY_ID = {r.id: r for r in ROUTES}


# ---------------------------------------------------------------- guard
def _permissions(route: APIRoute) -> set:
    """Permission codes enforced by require_permission anywhere in the route's dependencies."""
    found, stack = set(), list(route.dependant.dependencies)
    while stack:
        dep = stack.pop()
        if getattr(dep.call, "__qualname__", "").startswith("require_permission.") and dep.call.__closure__:
            found.update(c.cell_contents for c in dep.call.__closure__ if isinstance(c.cell_contents, str))
        stack.extend(dep.dependencies)
    return found


def _violations(router: APIRouter) -> List[str]:
    problems = []
    for route in router.routes:
        if not isinstance(route, APIRoute):
            problems.append(f"{getattr(route, 'path', route)}: not an HTTP route, needs its own review")
            continue
        perms, changes = _permissions(route), bool(route.methods - {"GET", "HEAD", "OPTIONS"})
        if not perms:
            problems.append(f"{sorted(route.methods)} {route.path}: only a login (or nothing) is required")
        elif changes and all(p.endswith(":read") for p in perms):
            problems.append(f"{sorted(route.methods)} {route.path}: changes state with only {sorted(perms)}")
    return problems


@pytest.mark.parametrize("module", GUARDED_MODULES, ids=lambda m: m.__name__.rsplit(".", 1)[-1])
def test_guard_no_route_accepts_a_login_alone(module):
    assert not _violations(module.router), "Use Depends(require_permission(...)) on these routes"


def test_guard_catches_login_only_and_read_only_mutations():
    """The guard itself must fail for the mistakes it exists to catch."""
    router = APIRouter(prefix="/x")

    @router.get("/login-only")
    async def _login_only(ctx: SecurityContext = Depends(get_security_context)): ...

    @router.get("/public")
    async def _public(): ...

    @router.post("/weak-change")
    async def _weak(ctx: SecurityContext = Depends(require_permission("analytics:read"))): ...

    @router.get("/good")
    async def _good(ctx: SecurityContext = Depends(require_permission("analytics:read"))): ...

    problems = " | ".join(_violations(router))
    assert "/x/login-only" in problems and "/x/public" in problems and "/x/weak-change" in problems
    assert "/x/good" not in problems


def test_matrix_lists_every_route_with_its_permission():
    """A new or re-gated route must also be added to ROUTES, so it gets a role test."""
    actual = {f"{m} {r.path}": _permissions(r) for mod in GUARDED_MODULES for r in mod.router.routes for m in r.methods}
    assert actual == {r.id: {r.permission} for r in ROUTES}


def test_low_privilege_roles_hold_none_of_these_permissions():
    codes = {r.permission for r in ROUTES}
    for role in set(ALL_ROLES) - MANAGERS:
        assert not codes & set(DEFAULT_ROLE_PERMISSIONS[role]), role


# ---------------------------------------------------------------- real PostgreSQL
class World:
    """Two tenants whose figures are distinctive enough to be recognised in a response body."""
    FIGURES = {"a": dict(order=1234500, deal=2222200, tokens=111222, seats=25, sale_days=1),
               "b": dict(order=8765400, deal=9999900, tokens=998877, seats=77, sale_days=9)}

    def __init__(self):
        try:
            self.su = psycopg.connect(_dev_pg_url("su").replace("postgresql+psycopg://", "postgresql://"),
                                      autocommit=True, connect_timeout=3)
        except psycopg.OperationalError:
            pytest.skip(f"PostgreSQL at {PG_TARGET} not reachable")
        self.run = uuid.uuid4().hex[:8]
        self.tenant = {k: f"t_c05_{k}_{self.run}" for k in "ab"}
        self.user = {k: f"u_c05_{k}_{self.run}" for k in "ab"}
        self.alert = {k: f"al_c05_{k}_{self.run}" for k in "ab"}
        for k in "ab":
            self._seed(k, **self.FIGURES[k])

    def _seed(self, k, *, order, deal, tokens, seats, sale_days):
        t, u, now = self.tenant[k], self.user[k], datetime.now(timezone.utc)
        run = self.su.execute
        run("INSERT INTO tenants(id,name,slug) VALUES (%s,%s,%s)", (t, t, t))
        run("INSERT INTO users(id,tenant_id,email,hashed_password,full_name) VALUES (%s,%s,%s,'x',%s)",
            (u, t, f"{u}@selia.test", f"Rep {u}"))
        for d in range(sale_days):
            run("INSERT INTO sales_orders(id,tenant_id,order_number,status,payment_status,currency,grand_total_cents,terms_hash,"
                "created_by_user_id,created_at) VALUES (%s,%s,%s,'CONFIRMED','PAID','MAD',%s,'h',%s,%s)",
                (uuid.uuid4().hex, t, f"O-{k}-{d}", order, u, now - timedelta(days=d + 1)))
        run("INSERT INTO opportunities(id,tenant_id,title,stage,amount_cents,currency) VALUES (%s,%s,'deal','PROPOSAL',%s,'MAD')",
            (uuid.uuid4().hex, t, deal))
        run("INSERT INTO system_alert_events(id,tenant_id,alert_id,source,title,description) VALUES (%s,%s,'RULE','API',%s,'d')",
            (self.alert[k], t, f"title-{self.alert[k]}"))
        run("INSERT INTO tenant_subscriptions(id,tenant_id,plan_id,current_period_start,current_period_end,max_seats) "
            "VALUES (%s,%s,'enterprise',%s,%s,%s)", (uuid.uuid4().hex, t, now, now + timedelta(days=30), seats))
        run("INSERT INTO tenant_usage_meters(id,tenant_id,period_month,total_tokens) VALUES (%s,%s,%s,%s)",
            (uuid.uuid4().hex, t, now.strftime("%Y-%m"), tokens))

    def state(self, k) -> Dict[str, Any]:
        """Everything the four state-changing routes can modify for one tenant."""
        one = lambda q, *a: self.su.execute(q, a).fetchone()
        t = self.tenant[k]
        return {"aggregated_days": one("SELECT count(*) FROM analytics_daily_sales WHERE tenant_id=%s", t)[0],
                "alert": one("SELECT status, acknowledged_by FROM system_alert_events WHERE id=%s", self.alert[k]),
                "max_seats": one("SELECT max_seats FROM tenant_subscriptions WHERE tenant_id=%s", t)[0]}

    def headers(self, k, role, mfa=True) -> Dict[str, str]:
        token = SecurityService.create_access_token(user_id=self.user[k], tenant_id=self.tenant[k], roles=[role], permissions=[],
                                                    email=f"{self.user[k]}@selia.test", mfa_verified=mfa)[0]
        return {"Authorization": f"Bearer {token}"}

    def close(self):
        self.su.execute("DELETE FROM tenants WHERE id = ANY(%s)", (list(self.tenant.values()),))
        self.su.close()


@pytest.fixture
def world(monkeypatch):
    # Authorization is under test here, not speech synthesis: the real harness runs Piper for seconds.
    monkeypatch.setattr(VoiceObservabilityHarness, "run_benchmark_suite", lambda *_a, **_k: {"stub": "voice-benchmark"})
    w = World()
    yield w
    w.close()


@asynccontextmanager
async def _client(monkeypatch):
    """The real app on the TEST database, connected as the least-privileged, RLS-bound role."""
    engine = create_async_engine(_dev_pg_url("app"))
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(database, "AsyncSessionLocal", factory)
    monkeypatch.setattr(auth_middleware, "AsyncSessionLocal", factory)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t", timeout=60) as client:
            yield client
    finally:
        await engine.dispose()


def _run(coro):
    asyncio.run(coro, loop_factory=asyncio.SelectorEventLoop)  # psycopg async refuses the Windows proactor loop


async def _call(client, world, route: Route, k="a", role="tenant_admin", mfa=True, alert_of=None):
    path = "/api/v1" + route.path.format(alert_id=world.alert[alert_of or k])
    return await client.request(route.method, path, json=route.body, headers=world.headers(k, role, mfa))


@pytest.mark.parametrize("route", ROUTES, ids=lambda r: r.id)
def test_role_matrix(route, world, monkeypatch):
    async def body():
        async with _client(monkeypatch) as client:
            before = world.state("a")
            url = "/api/v1" + route.path.format(alert_id=world.alert["a"])
            assert (await client.request(route.method, url, json=route.body)).status_code == 401
            for role in ALL_ROLES:
                if role not in route.roles:
                    r = await _call(client, world, route, role=role)
                    assert r.status_code == 403, f"{role}: {r.status_code} {r.text[:200]}"
                    # refused for the missing permission, not for an unrelated reason
                    assert r.json()["detail"]["error"].endswith(f"Missing required permission: {route.permission}"), role
            assert world.state("a") == before, "a refused call must not change anything"
            for role in sorted(route.roles):
                r = await _call(client, world, route, role=role)
                assert r.status_code == 200, f"{role}: {r.status_code} {r.text[:200]}"
            assert (world.state("a") != before) == (route.method == "POST")
    _run(body())


def test_unknown_or_missing_role_is_refused_everywhere(world, monkeypatch):
    async def body():
        async with _client(monkeypatch) as client:
            for route in ROUTES:
                assert (await _call(client, world, route, role="no_such_role")).status_code == 403, route.id
    _run(body())


def test_quota_changes_still_need_step_up_mfa(world, monkeypatch):
    async def body():
        async with _client(monkeypatch) as client:
            r = await _call(client, world, BY_ID["POST /saas/quotas/adjust"], mfa=False)
            assert r.status_code == 403 and r.json()["detail"]["mfa_required"] is True
            assert world.state("a")["max_seats"] == World.FIGURES["a"]["seats"]
    _run(body())


# What identifies each tenant in the body of every read route that returns tenant data.
MARKERS = {
    "GET /analytics/overview": lambda w, k: f'"gross_revenue_cents":{w.FIGURES[k]["order"] * w.FIGURES[k]["sale_days"]}',
    "GET /analytics/sales": lambda w, k: f'"rep_id":"{w.user[k]}"',
    "GET /analytics/pipeline": lambda w, k: f'"total_value_cents":{w.FIGURES[k]["deal"]}',
    "GET /analytics/commerce": lambda w, k: f'"total_value_cents":{w.FIGURES[k]["order"] * w.FIGURES[k]["sale_days"]}',
    "GET /analytics/forecast": lambda w, k: f'"sample_size_days":{w.FIGURES[k]["sale_days"] if k == "a" else 60}',
    "GET /observability/ai-metrics": lambda w, k: f"turn-{w.tenant[k]}",
    "GET /observability/traces": lambda w, k: f"span-{w.tenant[k]}",
    "GET /observability/alerts": lambda w, k: f"title-{w.alert[k]}",
    "GET /saas/subscription": lambda w, k: f'"max_seats":{w.FIGURES[k]["seats"]}',
    "GET /saas/usage": lambda w, k: f'"total_tokens":{w.FIGURES[k]["tokens"]}',
    "GET /saas/quotas": lambda w, k: f'"used":{w.FIGURES[k]["tokens"]}',
}
NO_TENANT_DATA = {"GET /observability/health", "GET /observability/voice-metrics"}


def test_every_read_route_has_an_isolation_check():
    assert set(MARKERS) | NO_TENANT_DATA == {r.id for r in ROUTES if r.method == "GET"}


@pytest.mark.parametrize("route_id", sorted(MARKERS))
def test_reads_show_only_the_callers_tenant(route_id, world, monkeypatch):
    tracker, collector = ModelObservabilityTracker(), MetricsCollector()
    monkeypatch.setattr(tracker, "_profiles", [])
    monkeypatch.setattr(collector, "_recent_traces", [
        {"tenant_id": t, "operation": f"span-{t}", "component": "test"} for t in world.tenant.values()])
    for t in world.tenant.values():
        tracker.record_turn_execution(f"turn-{t}", t, "role", "m", "T1", 1, 1, 1.0, 1.0, 1.0)

    async def body():
        async with _client(monkeypatch) as client:
            for own, other in ("ab", "ba"):  # both ways: proves the hidden data exists and its owner sees it
                r = await _call(client, world, BY_ID[route_id], k=own)
                assert r.status_code == 200, r.text[:200]
                assert MARKERS[route_id](world, own) in r.text, r.text[:600]
                assert MARKERS[route_id](world, other) not in r.text
                assert world.tenant[other] not in r.text and world.user[other] not in r.text
    _run(body())


def test_changes_never_reach_another_tenant(world, monkeypatch):
    async def body():
        async with _client(monkeypatch) as client:
            before = world.state("b")
            for route in (r for r in ROUTES if r.method == "POST"):
                r = await _call(client, world, route, k="a", alert_of="b")
                assert r.status_code == 200, f"{route.id}: {r.text[:200]}"
                if "{alert_id}" in route.path:
                    assert r.json()["new_status"] == "NOT_FOUND"
            assert world.state("b") == before
            assert world.state("a")["aggregated_days"] > 0 and world.state("a")["max_seats"] == 7
    _run(body())


# ---------------------------------------------------------------- permission catalog in the migrated database
def test_migrated_catalog_has_every_permission(world):
    codes = {c for (c,) in world.su.execute("SELECT code FROM permissions")}
    assert {r.permission for r in ROUTES} <= codes


def test_new_permissions_do_not_drop_the_admins_other_permissions(world, monkeypatch):
    """A role with any role_permissions row stops receiving its code defaults, so migration 029 must not
    grant there. A real tenant_admin keeps the full default set, including the new codes."""
    world.su.execute("INSERT INTO user_roles(user_id,role_id,tenant_id) SELECT %s, id, %s FROM roles WHERE name='tenant_admin'",
                     (world.user["a"], world.tenant["a"]))

    async def body():
        async with _client(monkeypatch):
            async with database.tenant_session(world.tenant["a"], database.AsyncSessionLocal) as session:
                codes = await PolicyService.get_user_permissions_from_db(session, world.user["a"], world.tenant["a"])
        assert set(codes) == set(DEFAULT_ROLE_PERMISSIONS["tenant_admin"])
        assert {"analytics:manage", "observability:manage", "crm:read"} <= set(codes)
    _run(body())
