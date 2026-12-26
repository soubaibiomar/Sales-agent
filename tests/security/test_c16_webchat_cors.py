"""
Cross-origin rule of the web chat widget (C16, controls 16, 28, 34): `POST /webchat/session` and `/send` only.

Same bench as test_webchat_sessions.py: the real application on real PostgreSQL as the unprivileged role
(FORCE RLS) and real Redis.
"""
import pytest

import src.backend.core.database as db_mod
from src.backend.api import webchat_cors
from src.backend.core.config import settings
from src.backend.core.operations import AUTHZ_REFUSALS
from src.backend.core.rate_limit import (
    FAIL_CLOSED, WEBCHAT_MESSAGES_PER_SESSION, WEBCHAT_WINDOW_S, RateLimiter, reset_rate_limiter_for_tests,
)
from src.backend.core.webchat_tokens import TOKEN_HEADER
from src.backend.main import app
from tests.security.test_webchat_sessions import SEND, SESSION, SITE_A, SITE_B, run, visitor, world  # noqa: F401

ACAO = "access-control-allow-origin"
APP_ORIGIN = settings.cors_origins_list[0]


def at(url, widget):
    return f"{url}?widget_id={widget}"


async def preflight(client, url, origin=SITE_A, method="POST", headers="content-type,x-webchat-session-token"):
    sent = {"Origin": origin, "Access-Control-Request-Method": method, "Access-Control-Request-Headers": headers}
    return await client.options(url, headers={k: v for k, v in sent.items() if v is not None})


def cors(response):
    return {k: v for k, v in response.headers.items() if k.startswith("access-control-")}


def test_the_registered_origin_can_open_a_session_and_write(world):  # noqa: F811
    async def body(lab):
        async with lab.client() as c:
            for url in (SESSION, SEND):
                r = await preflight(c, at(url, world.widget_a))
                assert r.status_code == 204 and r.content == b""
                assert cors(r) == {ACAO: SITE_A, "access-control-allow-methods": "POST", "access-control-max-age": "600",
                                   "access-control-allow-headers": f"Content-Type, {TOKEN_HEADER}",
                                   "access-control-expose-headers": "Retry-After"}
                assert r.headers["vary"] == "Origin"
            opened = await c.post(at(SESSION, world.widget_a), json={"widget_id": world.widget_a}, headers={"Origin": SITE_A})
            sent = await c.post(at(SEND, world.widget_a), json={"message": "hi"},
                                headers=visitor(opened.json()["session_token"]))
            for r in (opened, sent):
                assert r.status_code == 200, r.text
                assert cors(r) == {ACAO: SITE_A, "access-control-expose-headers": "Retry-After"}
                assert "Origin" in r.headers["vary"]
        assert world.rows("conversation_messages", world.a) == 1
        assert db_mod.current_tenant_id_ctx.get() is None
    run(body)


def test_a_refused_preflight_is_counted_like_every_other_403(world):  # noqa: F811
    async def body(lab):
        before = AUTHZ_REFUSALS.labels("unattributed")._value.get()
        async with lab.client() as c:
            r = await preflight(c, at(SESSION, world.widget_a), SITE_B)
            assert r.status_code == 403 and r.headers["x-content-type-options"] == "nosniff" and SITE_B not in r.text
            assert (await preflight(c, at(SESSION, world.widget_a))).status_code == 204
        assert AUTHZ_REFUSALS.labels("unattributed")._value.get() == before + 1
    run(body)


def test_every_other_origin_or_widget_gets_no_cors_header(world):  # noqa: F811
    refused = [(world.widget_a, o) for o in (SITE_B, "null", "*", "http://shop-a.example", SITE_A + ".evil.example", SITE_A + ":8443")]
    refused += [(w, SITE_A) for w in (world.widget_b, world.widget_inactive, world.widget_no_list, world.widget_off,
                                      "wgt_unknown", world.a, "", "x" * 256, "a%00b", f"{world.widget_a}&widget_id={world.widget_a}")]

    async def body(lab):
        async with lab.client() as c:
            for widget, origin in refused:
                r = await preflight(c, at(SESSION, widget), origin)
                assert r.status_code == 403 and not cors(r) and r.headers["vary"] == "Origin", (widget, origin, r.headers)
                r = await c.post(at(SESSION, widget), json={"widget_id": widget or "none"}, headers={"Origin": origin})
                assert r.status_code in (403, 422) and not cors(r), (widget, origin, r.status_code, r.headers)
            assert not cors(await preflight(c, SESSION)), "no widget named in the URL"
            r = await c.post(SESSION, json={"widget_id": world.widget_a}, headers={"Origin": SITE_A})
            assert r.status_code == 200 and not cors(r), "the route still works without CORS for a non-browser caller"
        assert world.nothing_written()
    run(body)


def test_disabling_a_widget_or_its_tenant_removes_the_header_at_once(world):  # noqa: F811
    async def body(lab):
        async with lab.client() as c:
            token = (await lab.open(c, world.widget_a))["session_token"]
            for off, on, key in (
                    ("UPDATE tenant_channel_integrations SET is_active=false WHERE provider_asset_id=%s",
                     "UPDATE tenant_channel_integrations SET is_active=true WHERE provider_asset_id=%s", world.widget_a),
                    ("UPDATE tenants SET is_active=false WHERE id=%s", "UPDATE tenants SET is_active=true WHERE id=%s", world.a)):
                assert cors(await preflight(c, at(SEND, world.widget_a)))[ACAO] == SITE_A
                world.su.execute(off, (key,))
                assert not cors(await preflight(c, at(SEND, world.widget_a)))
                r = await c.post(at(SEND, world.widget_a), json={"message": "x"}, headers=visitor(token))
                assert r.status_code == 403 and not cors(r)
                world.su.execute(on, (key,))
        assert world.nothing_written()
    run(body)


def test_a_preflight_for_anything_but_the_widget_call_is_refused(world):  # noqa: F811
    async def body(lab):
        async with lab.client() as c:
            url = at(SEND, world.widget_a)
            for options in ({"method": "DELETE"}, {"method": "GET"}, {"method": None}, {"headers": "authorization"},
                            {"headers": "content-type, x-tenant-id"}, {"origin": None}):
                r = await preflight(c, url, **options)
                assert r.status_code == 403 and not cors(r), options
            r = await c.get(url, headers={"Origin": SITE_A})
            assert r.status_code == 405 and not cors(r)
    run(body)


def test_the_rest_of_the_api_keeps_its_own_cors_list(world):  # noqa: F811
    async def body(lab):
        async with lab.client() as c:
            for url in ("/api/v1/crm/accounts", "/api/v1/auth/login", "/health", SESSION + "/", SESSION + "x",
                        "/api/v1/channels/webhooks/whatsapp"):
                r = await preflight(c, at(url, world.widget_a))
                assert ACAO not in r.headers, url
                r = await c.get(at(url, world.widget_a), headers={"Origin": SITE_A})
                assert ACAO not in r.headers, url
            # the application's own origin: unchanged elsewhere, and no credentials on the widget routes
            r = await preflight(c, "/api/v1/crm/accounts", APP_ORIGIN, "GET", "authorization")
            assert (r.headers[ACAO], r.headers["access-control-allow-credentials"]) == (APP_ORIGIN, "true")
            r = await c.post(at(SESSION, world.widget_a), json={"widget_id": world.widget_a}, headers={"Origin": APP_ORIGIN})
            assert r.status_code == 403 and not cors(r)
    run(body)


def test_errors_the_widget_must_explain_stay_readable(world):  # noqa: F811
    class Down:
        async def eval(self, *a, **k):
            raise ConnectionError("redis down")

    async def body(lab):
        async with lab.client() as c:
            token = (await lab.open(c, world.widget_a))["session_token"]
            url = at(SEND, world.widget_a)
            answers = [await c.post(url, json={"message": "x"}, headers=visitor("expired")),
                       await c.post(url, content=b" " * (64 * 1024 + 1), headers=visitor(token)),
                       await c.post(url, json={"message": ""}, headers=visitor(token))]
            for _ in range(WEBCHAT_MESSAGES_PER_SESSION):
                last = await c.post(url, json={"message": "x"}, headers=visitor(token))
            reset_rate_limiter_for_tests(RateLimiter(client=Down(), policy=FAIL_CLOSED))
            answers += [last, await c.post(url, json={"message": "x"}, headers=visitor(token))]
            assert [r.status_code for r in answers] == [401, 413, 422, 429, 503]
            assert all(r.headers[ACAO] == SITE_A for r in answers)
            assert answers[3].headers["retry-after"] == str(WEBCHAT_WINDOW_S) and answers[4].headers["retry-after"] == "30"
    run(body)


@pytest.mark.parametrize("outage", [False, True])
def test_origin_lookups_are_bounded(world, monkeypatch, outage):  # noqa: F811
    monkeypatch.setattr(webchat_cors, "CORS_LOOKUPS_PER_IP", 3)
    monkeypatch.setattr(webchat_cors, "CORS_LOOKUPS_WITHOUT_REDIS", 3)

    class Down:
        async def eval(self, *a, **k):
            raise ConnectionError("redis down")

    async def body(lab):
        lookups, real = [], db_mod.resolve_channel_tenant

        async def counted(*args):
            lookups.append(args)
            return await real(*args)
        monkeypatch.setattr(db_mod, "resolve_channel_tenant", counted)
        if outage:
            reset_rate_limiter_for_tests(RateLimiter(client=Down(), policy=FAIL_CLOSED))
        app.middleware_stack = None  # a fresh middleware instance: its outage counter starts at zero
        async with lab.client() as c:
            codes = [(await preflight(c, at(SESSION, world.widget_a))).status_code for _ in range(5)]
        assert codes == [204, 204, 204, 403, 403] and len(lookups) == 3
    run(body)


def test_a_database_failure_refuses_instead_of_allowing(world, monkeypatch):  # noqa: F811
    async def broken(*_):
        raise OSError("database down")

    async def body(lab):
        monkeypatch.setattr(db_mod, "resolve_channel_tenant", broken)
        async with lab.client() as c:
            r = await preflight(c, at(SESSION, world.widget_a))
            assert r.status_code == 403 and not cors(r)
    run(body)
