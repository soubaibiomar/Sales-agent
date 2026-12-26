"""
Public web chat: signed visitor sessions, rate limits, strict body (controls 16, 21, 28, 34).

Before this, `POST /channels/webchat/send` took `tenant_id` from the body: anyone who knew a tenant
ID could write into that tenant's inbox, without a limit, and attachments were stored as safe.
The real routes run against real PostgreSQL as the unprivileged role (FORCE RLS) and real Redis.
"""
import asyncio
import dataclasses
import json
import os
import time
import uuid
from contextlib import asynccontextmanager

import psycopg
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

import src.backend.core.database as db_mod
from src.backend.api.channels import WEBCHAT_BODY_LIMIT
from src.backend.core.config import settings
from src.backend.core.rate_limit import (
    FAIL_CLOSED, WEBCHAT_MESSAGES_PER_IP, WEBCHAT_MESSAGES_PER_SESSION, WEBCHAT_SESSIONS_PER_IP, WEBCHAT_WINDOW_S,
    RateLimiter, reset_rate_limiter_for_tests,
)
from src.backend.core.webchat_tokens import (
    MAX_SESSION_AGE_S, TOKEN_HEADER, WebChatClaims, sign_webchat_token, verify_webchat_token,
)
from src.backend.main import app
from tests.pg_target import PG_TARGET
from tests.security.test_group_a_p0_regressions import _dev_pg_url

SESSION, SEND = "/api/v1/channels/webchat/session", "/api/v1/channels/webchat/send"
SITE_A, SITE_B = "https://shop-a.example", "https://shop-b.example"


class World:
    """Two tenants with one widget each, plus widgets that must never work."""

    def __init__(self, su):
        self.su, x = su, uuid.uuid4().hex[:8]
        self.a, self.b, self.off = f"t_wc_a_{x}", f"t_wc_b_{x}", f"t_wc_off_{x}"
        self.widget_a, self.widget_b = f"wgt_a_{x}", f"wgt_b_{x}"
        self.widget_inactive, self.widget_no_list, self.widget_off = f"wgt_i_{x}", f"wgt_n_{x}", f"wgt_o_{x}"
        for t in (self.a, self.b, self.off):
            su.execute("INSERT INTO tenants(id,name,slug,is_active) VALUES (%s,%s,%s,%s)", (t, t, t, t != self.off))
        allow_a = json.dumps({"allowed_origins": [SITE_A + "/", "https://www.shop-a.example"]})
        for tenant, widget, active, config in (
                (self.a, self.widget_a, True, allow_a), (self.a, self.widget_inactive, False, allow_a),
                (self.a, self.widget_no_list, True, "{}"), (self.off, self.widget_off, True, allow_a),
                (self.b, self.widget_b, True, json.dumps({"allowed_origins": [SITE_B]}))):
            su.execute("INSERT INTO tenant_channel_integrations(id,tenant_id,channel_type,provider_asset_id,is_active,config_json) "
                       "VALUES (%s,%s,'WEB_CHAT',%s,%s,%s)", (str(uuid.uuid4()), tenant, widget, active, config))

    def rows(self, table, tenant):
        return self.su.execute(f"SELECT count(*) FROM {table} WHERE tenant_id=%s", (tenant,)).fetchone()[0]

    def nothing_written(self):
        return all(self.rows(table, t) == 0 for t in (self.a, self.b, self.off)
                   for table in ("inbound_raw_events", "conversation_messages", "contacts"))


@pytest.fixture
def world():
    try:
        su = psycopg.connect(_dev_pg_url("su").replace("+psycopg", ""), connect_timeout=15, autocommit=True)
    except psycopg.OperationalError:
        pytest.skip(f"PostgreSQL at {PG_TARGET} not reachable")
    w = World(su)
    yield w
    for t in (w.a, w.b, w.off):
        su.execute("DELETE FROM inbound_raw_events WHERE tenant_id=%s", (t,))
        su.execute("DELETE FROM tenants WHERE id=%s", (t,))
    su.close()


class Lab:
    """Application under test, with one or more API workers sharing the TEST Redis."""

    def __init__(self, factory, redis):
        self.factory, self.redis, self.env = factory, redis, f"wc-{uuid.uuid4().hex[:8]}"
        self.next_worker()

    def next_worker(self):
        self.limiter = RateLimiter(environment=self.env, client=self.redis, policy=FAIL_CLOSED)
        reset_rate_limiter_for_tests(self.limiter)

    def client(self, address="203.0.113.10"):
        return AsyncClient(transport=ASGITransport(app=app, client=(address, 40000)), base_url="http://test")

    async def open(self, client, widget, origin=SITE_A, token=None):
        headers = {"Origin": origin, **({TOKEN_HEADER: token} if token else {})}
        r = await client.post(SESSION, json={"widget_id": widget}, headers=headers)
        assert r.status_code == 200, r.text
        return r.json()


def run(body):
    async def _main():
        import redis.asyncio as aioredis
        engine = create_async_engine(_dev_pg_url("app"), poolclass=NullPool)
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)
        redis = aioredis.Redis.from_url(
            f"redis://127.0.0.1:{os.environ.get('SELIA_TEST_REDIS_PORT', '6379')}/0", socket_timeout=5,
            password=os.environ.get("SELIA_TEST_REDIS_PASSWORD") or "redis_dev_password")
        original, db_mod.AsyncSessionLocal = db_mod.AsyncSessionLocal, factory
        lab = Lab(factory, redis)
        try:
            await body(lab)
        finally:
            db_mod.AsyncSessionLocal = original
            keys = [k async for k in redis.scan_iter(match=f"selia:rl:{lab.env}:*")]
            if keys:
                await redis.delete(*keys)
            await redis.aclose()
            await engine.dispose()
    # psycopg async needs a selector event loop on Windows
    asyncio.run(_main(), loop_factory=asyncio.SelectorEventLoop)


def visitor(token, origin=SITE_A):
    return {TOKEN_HEADER: token, "Origin": origin}


# ------------------------------------------------------------------------------ legitimate chat
def test_valid_messages_reach_the_right_inbox_in_one_conversation(world):
    async def body(lab):
        async with lab.client() as c:
            opened = await c.post(SESSION, json={"widget_id": world.widget_a}, headers={"Origin": SITE_A})
            assert opened.status_code == 200 and opened.headers["cache-control"] == "no-store"
            assert settings.webchat_shared_token not in opened.text
            s = opened.json()
            first = await c.post(SEND, headers=visitor(s["session_token"]), json={
                "message": "  Do you deliver to Tangier?  ", "customer_name": "Web Prospect",
                "attachments": [{"file_name": "plan.pdf", "mime_type": "application/pdf", "file_size": 2048,
                                 "url": "https://files.example/plan.pdf"}]})
            second = await c.post(SEND, headers=visitor(s["session_token"]), json={"message": "وشكرا 🙏"})
            assert (first.status_code, second.status_code) == (200, 200), first.text + second.text
            assert first.json()["conversation_id"] == second.json()["conversation_id"]
            assert (first.json()["version"], second.json()["version"]) == (1, 2)
        su = world.su
        assert su.execute("SELECT tenant_id, channel_type, channel_identifier FROM conversations WHERE id=%s",
                          (first.json()["conversation_id"],)).fetchone() == (world.a, "WEB_CHAT", s["session_id"])
        assert su.execute("SELECT content FROM conversation_messages WHERE tenant_id=%s ORDER BY conversation_version",
                          (world.a,)).fetchall() == [("Do you deliver to Tangier?",), ("وشكرا 🙏",)]
        assert su.execute("SELECT display_name FROM contacts WHERE tenant_id=%s", (world.a,)).fetchall() == [("Web Prospect",)]
        # nobody fetched or scanned the file, so neither copy of the attachment may claim it is safe
        assert su.execute("SELECT file_name, is_safe FROM message_attachments WHERE tenant_id=%s",
                          (world.a,)).fetchall() == [("plan.pdf", False)]
        stored = su.execute("SELECT attachments_json FROM conversation_messages WHERE id=%s", (first.json()["message_id"],)).fetchone()
        assert [att["is_safe"] for att in json.loads(stored[0])] == [False]
        assert world.rows("conversation_messages", world.b) == 0
    run(body)


def test_a_repeated_message_id_is_ignored_only_within_its_own_session(world):
    async def body(lab):
        async with lab.client() as c:
            one, two = await lab.open(c, world.widget_a), await lab.open(c, world.widget_a)
            answers = [(await c.post(SEND, headers=visitor(s["session_token"]), json={"message": "hi", "message_id": "1"})).json()["status"]
                       for s in (one, one, two)]
        assert answers == ["success", "duplicate_ignored", "success"]
        assert world.rows("conversation_messages", world.a) == 2
    run(body)


def test_renewal_keeps_the_session_but_never_beyond_its_maximum_age(world):
    async def body(lab):
        async with lab.client() as c:
            s = await lab.open(c, world.widget_a)
            claims = verify_webchat_token(s["session_token"])
            assert claims.expires_at - claims.started_at == settings.webchat_session_ttl_seconds
            assert (await lab.open(c, world.widget_a, token=s["session_token"]))["session_id"] == s["session_id"]

            now = int(time.time())
            old = dataclasses.replace(claims, started_at=now - MAX_SESSION_AGE_S + 120, expires_at=now + 60)
            renewed = await lab.open(c, world.widget_a, token=sign_webchat_token(old))
            assert renewed["session_id"] == s["session_id"]
            assert renewed["expires_at"] == old.started_at + MAX_SESSION_AGE_S     # not now + the full lifetime

            expired = sign_webchat_token(dataclasses.replace(claims, expires_at=now - 1))
            assert (await lab.open(c, world.widget_a, token=expired))["session_id"] != s["session_id"]
            other_site = await lab.open(c, world.widget_b, origin=SITE_B, token=s["session_token"])
            assert other_site["session_id"] != s["session_id"]
            assert verify_webchat_token(other_site["session_token"]).tenant_id == world.b
    run(body)


# ------------------------------------------------------------------------------ credential
def test_no_credential_is_refused_and_writes_nothing(world):
    async def body(lab):
        async with lab.client() as c:
            old_style = {"tenant_id": world.a, "session_id": "visitor", "message": "spam"}
            for headers in ({}, {"X-Tenant-ID": world.a}, {TOKEN_HEADER: ""}, {TOKEN_HEADER: "garbage"},
                            {TOKEN_HEADER: "webchat-v1.x.y"}, {TOKEN_HEADER: "webchat-v1.é.é".encode()},
                            {"X-WebChat-Token": settings.webchat_shared_token}, {TOKEN_HEADER: settings.webchat_shared_token}):
                r = await c.post(SEND, json=old_style, headers={"Origin": SITE_A, **headers})
                assert r.status_code == 401, (headers, r.text)
        assert world.nothing_written()
    run(body)


def test_wrong_tenant_is_refused(world):
    async def body(lab):
        async with lab.client() as c:
            s = await lab.open(c, world.widget_a)
            claims = verify_webchat_token(s["session_token"])
            # 1. a tenant in the body is an unknown field, not a silently ignored one
            r = await c.post(SEND, headers=visitor(s["session_token"]), json={"message": "x", "tenant_id": world.b})
            assert r.status_code == 422 and r.json()["detail"][0]["loc"] == ["body", "tenant_id"]
            # 2. the tenant swapped inside a token: the signature no longer matches
            forged = sign_webchat_token(dataclasses.replace(claims, tenant_id=world.b), secret="attacker-secret-" * 3)
            assert (await c.post(SEND, headers=visitor(forged), json={"message": "x"})).status_code == 401
            spliced = s["session_token"].split(".")
            spliced[1] = forged.split(".")[1]
            assert (await c.post(SEND, headers=visitor(".".join(spliced)), json={"message": "x"})).status_code == 401
            # 3. even a correctly signed token fails when the widget does not belong to its tenant (RLS re-check)
            mixed = sign_webchat_token(dataclasses.replace(claims, tenant_id=world.b))
            assert (await c.post(SEND, headers=visitor(mixed), json={"message": "x"})).status_code == 403
            assert world.nothing_written()
            # 4. a tenant header changes nothing: the message goes to the token's tenant
            r = await c.post(SEND, headers={**visitor(s["session_token"]), "X-Tenant-ID": world.b}, json={"message": "x"})
            assert r.status_code == 200
        assert (world.rows("conversation_messages", world.a), world.rows("conversation_messages", world.b)) == (1, 0)
    run(body)


def test_expired_credential_is_refused(world):
    async def body(lab):
        async with lab.client() as c:
            s = await lab.open(c, world.widget_a)
            expired = dataclasses.replace(verify_webchat_token(s["session_token"]), expires_at=int(time.time()))
            r = await c.post(SEND, headers=visitor(sign_webchat_token(expired)), json={"message": "late"})
            assert r.status_code == 401 and "expired" in r.json()["detail"]
        assert world.nothing_written()
    run(body)


def test_sessions_are_issued_only_to_a_registered_origin_with_one_generic_answer(world):
    async def body(lab):
        async with lab.client() as c:
            attempts = [(world.widget_a, o) for o in (None, "null", "*", SITE_B, "http://shop-a.example", SITE_A + ".evil.example",
                                                      SITE_A + ":8443", "https://shop-a.example/")]
            attempts += [(w, SITE_A) for w in ("wgt_unknown", world.a, world.widget_inactive, world.widget_no_list,
                                               world.widget_off, world.widget_b)]
            answers = set()
            for widget, origin in attempts:
                r = await c.post(SESSION, json={"widget_id": widget}, headers={"Origin": origin} if origin else {})
                assert r.status_code == 403, (widget, origin, r.text)
                answers.add(r.text)
            assert len(answers) == 1 and world.a not in answers.pop()
            await lab.open(c, world.widget_a, origin="https://www.shop-a.example")
    run(body)


def test_a_token_stops_working_on_another_site_or_when_the_widget_changes(world):
    async def body(lab):
        async with lab.client() as c:
            token = (await lab.open(c, world.widget_a))["session_token"]

            async def send(headers):
                return (await c.post(SEND, headers=headers, json={"message": "x"})).status_code
            assert await send(visitor(token, SITE_B)) == 403
            assert await send({TOKEN_HEADER: token}) == 403                 # no Origin at all
            row = (world.widget_a,)
            world.su.execute("UPDATE tenant_channel_integrations SET is_active=false WHERE provider_asset_id=%s", row)
            assert await send(visitor(token)) == 403
            world.su.execute("UPDATE tenant_channel_integrations SET is_active=true, config_json='{\"allowed_origins\":[]}' "
                             "WHERE provider_asset_id=%s", row)
            assert await send(visitor(token)) == 403
        assert world.nothing_written()
    run(body)


# ------------------------------------------------------------------------------ rate limits
def test_session_and_address_limits_hold_across_workers(world):
    async def body(lab):
        async with lab.client() as c, lab.client("203.0.113.99") as elsewhere:
            s, other = await lab.open(c, world.widget_a), await lab.open(c, world.widget_a)

            async def send(client, token):
                return await client.post(SEND, headers=visitor(token), json={"message": "x"})
            for i in range(WEBCHAT_MESSAGES_PER_SESSION):
                if i == WEBCHAT_MESSAGES_PER_SESSION // 2:
                    lab.next_worker()                                       # counters live in Redis, not in a process
                assert (await send(c, s["session_token"])).status_code == 200
            r = await send(c, s["session_token"])
            assert r.status_code == 429 and r.headers["retry-after"] == str(WEBCHAT_WINDOW_S)
            assert (await send(elsewhere, s["session_token"])).status_code == 429   # changing address does not reset it
            assert (await send(c, other["session_token"])).status_code == 200       # another visitor is unaffected
            assert world.rows("conversation_messages", world.a) == WEBCHAT_MESSAGES_PER_SESSION + 1

            # the address limit also counts refused credentials, and answers before looking at them
            for _ in range(WEBCHAT_MESSAGES_PER_IP - WEBCHAT_MESSAGES_PER_SESSION - 2):
                assert (await c.post(SEND, json={})).status_code == 401
            assert (await c.post(SEND, json={})).status_code == 429
            assert (await send(c, other["session_token"])).status_code == 429
            assert (await elsewhere.post(SEND, json={})).status_code == 401
        keys = [k.decode() async for k in lab.redis.scan_iter(match=f"selia:rl:{lab.env}:*")]
        assert keys and not any("203.0.113" in k or s["session_id"] in k for k in keys)
        assert all([0 < await lab.redis.ttl(k) <= WEBCHAT_WINDOW_S for k in keys])
    run(body)


def test_opening_sessions_is_limited_per_address(world):
    async def body(lab):
        async with lab.client() as c:
            for _ in range(WEBCHAT_SESSIONS_PER_IP):
                await lab.open(c, world.widget_a)
            r = await c.post(SESSION, json={"widget_id": world.widget_a}, headers={"Origin": SITE_A})
            assert r.status_code == 429 and r.headers["retry-after"] == str(WEBCHAT_WINDOW_S)
    run(body)


def test_web_chat_fails_closed_when_redis_is_down(world):
    class Down:
        async def eval(self, *a, **k):
            raise ConnectionError("redis down")

    async def body(lab):
        async with lab.client() as c:
            token = (await lab.open(c, world.widget_a))["session_token"]
            reset_rate_limiter_for_tests(RateLimiter(client=Down(), policy=FAIL_CLOSED))
            for url, payload in ((SESSION, {"widget_id": world.widget_a}), (SEND, {"message": "x"})):
                r = await c.post(url, json=payload, headers=visitor(token))
                assert r.status_code == 503 and r.headers["retry-after"] == "30"
        assert world.nothing_written()
    run(body)


# ------------------------------------------------------------------------------ body
def test_oversized_body_is_cut_off_without_reading_it_all(world):
    async def body(lab):
        async with lab.client() as c:
            token = (await lab.open(c, world.widget_a))["session_token"]
            for url in (SESSION, SEND):
                sent = 0

                async def endless():                                        # chunked: no Content-Length to trust
                    nonlocal sent
                    for _ in range(1000):
                        sent += 1
                        yield b" " * 8192
                r = await c.post(url, content=endless(), headers=visitor(token))
                assert r.status_code == 413
                assert sent * 8192 <= WEBCHAT_BODY_LIMIT + 2 * 8192
            r = await c.post(SEND, headers=visitor(token), json={"message": "x" * 4001})
            assert r.status_code == 422 and "xxxx" not in r.text            # the visitor's input is not echoed
            assert world.nothing_written()
            # the longest message still fits, even when every character is escaped in JSON
            r = await c.post(SEND, headers=visitor(token), content=json.dumps({"message": "🙏" * 4000}))
            assert r.status_code == 200, r.text
    run(body)


def test_free_form_bodies_are_refused(world):
    pdf = {"file_name": "a.pdf", "mime_type": "application/pdf", "file_size": 10, "url": "https://files.example/a.pdf"}
    bodies = [
        b"", b"[]", b"null", b"{not json", b'{"message": "\\ud800"}', {}, {"message": ""}, {"message": "   "}, {"message": 5},
        {"message": "a\x00b"}, {"message": "x", "session_id": "s"}, {"message": "x", "is_admin": True},
        {"message": "x", "message_id": "a b"}, {"message": "x", "message_id": "i" * 101}, {"message": "x", "customer_name": "n" * 201},
        {"message": "x", "attachments": [pdf] * 6}, {"message": "x", "attachments": ["file"]},
        *({"message": "x", "attachments": [{**pdf, **bad}]} for bad in (
            {"is_safe": True}, {"mime_type": "application/x-msdownload"}, {"file_size": 0}, {"file_size": 15 * 1024 * 1024 + 1},
            {"url": "http://files.example/a.pdf"}, {"url": "javascript:alert(1)"}, {"url": "https://f.example/" + "a" * 500})),
    ]

    async def body(lab):
        async with lab.client() as c:
            tokens = []
            for i, payload in enumerate(bodies):
                if i % WEBCHAT_MESSAGES_PER_SESSION == 0:
                    tokens.append((await lab.open(c, world.widget_a))["session_token"])
                raw = payload if isinstance(payload, bytes) else json.dumps(payload)
                r = await c.post(SEND, content=raw, headers=visitor(tokens[-1]))
                assert r.status_code == 422, (payload, r.status_code, r.text)
            r = await c.post(SESSION, json={"widget_id": world.widget_a, "tenant_id": world.a}, headers={"Origin": SITE_A})
            assert r.status_code == 422
        assert world.nothing_written()
    run(body)


# ------------------------------------------------------------------------------ attachment safety
def test_an_attachment_is_not_safe_because_the_adapter_says_so(world):
    """The conversation service used to store is_safe=true for any plausible declared metadata,
    even when the channel adapter had flagged the file (for example a WhatsApp URL failing the SSRF check).
    Later it trusted an adapter that said "safe"; now only a scan of the real bytes counts (control 21)."""
    from src.backend.core.database import bind_tenant_context
    from src.backend.domains.conversations.service import ConversationService
    from src.backend.integrations.base import NormalizedInboundEvent

    async def body(lab):
        pdf = {"mime_type": "application/pdf", "file_size": 10}
        event = NormalizedInboundEvent(
            tenant_id=world.a, channel_type="WHATSAPP", provider_event_id="e1", sender_identifier="+212600000001", content="files",
            attachments=[{**pdf, "file_name": "checked.pdf", "is_safe": True}, {**pdf, "file_name": "flagged.pdf", "is_safe": False},
                         {**pdf, "file_name": "unknown.pdf"},
                         {**pdf, "file_name": "bad-type.exe", "mime_type": "application/x-msdownload", "is_safe": True}])
        async with lab.factory() as session:
            await bind_tenant_context(session, world.a)
            await ConversationService.process_normalized_event(session=session, event=event)
            await session.commit()
        assert dict(world.su.execute("SELECT file_name, is_safe FROM message_attachments WHERE tenant_id=%s", (world.a,)).fetchall()) == {
            "checked.pdf": False, "flagged.pdf": False, "unknown.pdf": False, "bad-type.exe": False}
    run(body)


def test_the_adapter_accepts_a_signed_token_and_never_the_signing_secret():
    from src.backend.integrations.webchat import WebChatAdapter
    now, secret = int(time.time()), "s" * 40
    token = sign_webchat_token(WebChatClaims("t", "w", "s", SITE_A, now, now + 60), secret=secret)
    verify = WebChatAdapter().verify_webhook_signature
    assert verify({"x-webchat-session-token": token}, b"", secret) is True
    assert verify({TOKEN_HEADER: token}, b"", "o" * 40) is False
    assert not any(verify(h, b"", secret) for h in ({}, {TOKEN_HEADER: secret}, {"X-WebChat-Token": secret}))
