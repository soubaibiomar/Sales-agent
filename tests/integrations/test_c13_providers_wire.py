"""
C13 external providers - wire-level verification (local wire lab, real sockets, real PostgreSQL).

Every adapter here opens real TCP connections to real local servers (tests/integrations/c13_wire.py):
a threaded HTTP server speaking the Stripe / Meta Graph / Twilio / n8n request shapes and a stdlib
ESMTP sink. Webhooks go through the real FastAPI routes (ASGI) against the dev PostgreSQL under the
unprivileged sales_app_user role with FORCE ROW LEVEL SECURITY. No external network is used; live
Meta / Twilio / Stripe / CMI / SMTP accounts are NOT exercised (BLOCKED (owner)).

Set C13_EVIDENCE_PATH to have the suite write its machine-readable observations.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
import urllib.parse
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from email import message_from_bytes
from pathlib import Path

import psycopg
import pytest
import warnings

if sys.platform == "win32":  # psycopg async needs a selector loop (same as the other real-PostgreSQL suites)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.backend.core.config import Settings, provider_configuration_problems
from src.backend.core.database import bind_tenant_context
import src.backend.core.database as db_mod
import src.backend.core.auth_middleware as mw_mod
from src.backend.domains.conversations.outbox import OutboxService, OutboxStatus
from src.backend.integrations.n8n import N8NIntegrationGateway, N8NSecurityViolationError
from src.backend.integrations.providers.base import (
    EndpointPolicyError, HttpPolicy, ProviderError, validate_provider_endpoint,
)
from src.backend.integrations.providers.registry import (
    OutboxChannelDispatcher, ProviderRegistry, register_configured_otp_delivery, set_provider_registry,
)
from src.backend.integrations.providers.webhook_auth import body_digest, sign_relay, twilio_signature
from src.backend.models.entities import (
    AuditEvent, NotificationLog, NotificationOptOut, OutboxEvent, PaymentIntent, RefundRequest, SalesOrder,
)
from src.backend.notifications.orchestrator import NotificationOrchestrator
from src.backend.voice.otp_delivery import OtpDeliveryUnavailableError, register_otp_delivery_adapter
from src.backend.worker import PlatformWorker
from tests.integrations.c13_wire import ProviderStubs, SmtpSink, WireStub
from tests.pg_target import PG_TARGET

ROOT = Path(__file__).resolve().parents[2]
PG_ASYNC = f"postgresql+psycopg://sales_app_user:sales_app_dev_password@{PG_TARGET}"
PG_APP = f"postgresql://sales_app_user:sales_app_dev_password@{PG_TARGET}"
PG_ADMIN = f"postgresql://postgres:postgres_dev_password_change_in_prod@{PG_TARGET}"

RUN = uuid.uuid4().hex[:8]
TENANT = f"t_c13_{RUN}"
PNID = f"pn_c13_{RUN}"
SMS_FROM = "+1555" + str(int(RUN, 16) % 10_000_000).zfill(7)
EMAIL_ASSET = f"notify-{RUN}@selia-wire.test"
TWILIO_SID = f"AC{RUN}wire"
TWILIO_TOKEN = f"twilio_wire_token_{RUN}"
WA_SECRET = f"wa_app_secret_{RUN}"
EMAIL_SECRET = f"email_relay_secret_{RUN}"
PAY_SECRET = f"whsec_wire_{RUN}"
N8N_SECRET = f"n8n_wire_secret_{RUN}"
USER_A, USER_B = f"u_c13a_{RUN}", f"u_c13b_{RUN}"

EVIDENCE: dict = {"tenant": TENANT, "observations": {}}


def observe(key: str, value) -> None:
    EVIDENCE["observations"][key] = value


# --------------------------------------------------------------------------- wire lab
@pytest.fixture(scope="module")
def wire():
    stub = WireStub().start()
    stubs = ProviderStubs(stub, twilio_sid=TWILIO_SID, twilio_token=TWILIO_TOKEN, phone_number_id=PNID,
                          n8n_secret=N8N_SECRET)
    sink = SmtpSink().start()
    EVIDENCE["wire_ports"] = {"http": stub.port, "smtp": sink.port}
    yield {"stub": stub, "p": stubs, "sink": sink}
    stub.stop()
    sink.stop()


def cfg_for(wire, **over) -> Settings:
    base = dict(
        environment="development",
        payment_provider_mode="adapter", payment_api_base_url=wire["stub"].base_url, payment_api_key="sk_test_wire_lab",
        whatsapp_provider_mode="adapter", whatsapp_api_base_url=wire["stub"].base_url, whatsapp_api_token="wa_wire_token",
        whatsapp_phone_number_id=PNID,
        sms_provider_mode="adapter", sms_api_base_url=wire["stub"].base_url, twilio_account_sid=TWILIO_SID,
        twilio_auth_token=TWILIO_TOKEN, sms_from_number=SMS_FROM,
        email_provider_mode="adapter", smtp_host="127.0.0.1", smtp_port=wire["sink"].port, smtp_security="none",
        smtp_from_address=EMAIL_ASSET,
        n8n_provider_mode="adapter", n8n_webhook_url=f"{wire['stub'].base_url}/webhook/selia",
        provider_read_timeout_seconds=2.0, provider_connect_timeout_seconds=1.0, provider_max_retries=1,
        provider_breaker_threshold=3, provider_breaker_cooldown_seconds=30.0,
    )
    base.update(over)
    return Settings(_env_file=None, **base)


# --------------------------------------------------------------------------- PostgreSQL tenant
@pytest.fixture(scope="module")
def pg_tenant():
    with psycopg.connect(PG_APP) as c:
        with c.cursor() as cur:
            cur.execute("INSERT INTO tenants (id, name, slug, is_active) VALUES (%s, %s, %s, true)",
                        (TENANT, "C13 Wire Lab", f"slug-{TENANT}"))
            cur.execute("SELECT set_config('app.current_tenant_id', %s, true)", (TENANT,))
            for uid in (USER_A, USER_B):
                cur.execute("INSERT INTO users (id, tenant_id, email, hashed_password, full_name, is_active, mfa_enabled) "
                            "VALUES (%s, %s, %s, 'x', %s, true, true)", (uid, TENANT, f"{uid}@wire.test", uid))
            for ch, asset, secret in (("WHATSAPP", PNID, WA_SECRET), ("SMS", SMS_FROM, TWILIO_TOKEN),
                                      ("EMAIL", EMAIL_ASSET, EMAIL_SECRET), ("PAYMENT_STRIPE", f"stripe_{RUN}", PAY_SECRET)):
                cur.execute("INSERT INTO tenant_channel_integrations (id, tenant_id, channel_type, provider_asset_id, "
                            "webhook_secret, is_active) VALUES (%s, %s, %s, %s, %s, true)",
                            (f"tci_{uuid.uuid4().hex[:10]}", TENANT, ch, asset, secret))
        c.commit()
    yield TENANT
    with psycopg.connect(PG_ADMIN) as c:
        c.execute("DELETE FROM inbound_raw_events WHERE tenant_id = %s", (TENANT,))
        c.execute("DELETE FROM tenants WHERE id = %s", (TENANT,))
        c.commit()
        leftovers = {}
        for table in ("notification_logs", "notification_opt_outs", "outbox_events", "inbound_raw_events",
                      "payment_intents", "payment_transactions", "refund_requests", "sales_orders",
                      "tenant_channel_integrations", "users", "voice_sessions", "audit_logs", "tenants"):
            col = "id" if table == "tenants" else "tenant_id"
            leftovers[table] = c.execute(f"SELECT count(*) FROM {table} WHERE {col} = %s", (TENANT,)).fetchone()[0]
        EVIDENCE["cleanup_leftover_rows"] = leftovers
    _write_evidence()


@asynccontextmanager
async def pg_app():
    """App routes + an async engine on the dev PostgreSQL under sales_app_user (RLS enforced)."""
    from src.backend.main import app
    engine = create_async_engine(PG_ASYNC, pool_size=5, max_overflow=5)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)
    orig_db, orig_mw = db_mod.AsyncSessionLocal, mw_mod.AsyncSessionLocal
    # The real get_db_session dependency (commit on success, rollback on error) runs on this factory.
    db_mod.AsyncSessionLocal = mw_mod.AsyncSessionLocal = factory
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield factory, client
    finally:
        db_mod.AsyncSessionLocal, mw_mod.AsyncSessionLocal = orig_db, orig_mw
        await engine.dispose()


async def enqueue(factory, channel: str, recipient: str, message_class: str = "TRANSACTIONAL",
                  content: str = "Votre commande est confirmee.", subject: str = None) -> NotificationLog:
    async with factory() as s:
        await bind_tenant_context(s, TENANT)
        log = await NotificationOrchestrator(s).dispatch_notification(
            tenant_id=TENANT, recipient_identifier=recipient, channel_type=channel,
            message_class=message_class, content=content, subject=subject,
            now=datetime(2026, 12, 16, 11, 0, tzinfo=timezone.utc))  # Wednesday 12:00 Casablanca
        await s.commit()
        return log


async def fetch_log(factory, log_id: str) -> NotificationLog:
    async with factory() as s:
        await bind_tenant_context(s, TENANT)
        return (await s.execute(select(NotificationLog).where(NotificationLog.id == log_id))).scalar_one()


async def fetch_event(factory, event_id: str) -> OutboxEvent:
    async with factory() as s:
        await bind_tenant_context(s, TENANT)
        return (await s.execute(select(OutboxEvent).where(OutboxEvent.id == event_id))).scalar_one()


def wa_status_body(wamid: str, status: str, ts: int) -> bytes:
    value = {"messaging_product": "whatsapp", "metadata": {"phone_number_id": PNID},
             "statuses": [{"id": wamid, "status": status, "timestamp": str(ts), "recipient_id": "212600000001"}]}
    return json.dumps({"object": "whatsapp_business_account",
                       "entry": [{"id": "waba", "changes": [{"field": "messages", "value": value}]}]}).encode()


def wa_headers(body: bytes, secret: str = WA_SECRET) -> dict:
    return {"Content-Type": "application/json",
            "X-Hub-Signature-256": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()}


def relay_headers(body: bytes, secret: str = EMAIL_SECRET, ts: int = None) -> dict:
    ts = int(time.time()) if ts is None else ts
    return {"Content-Type": "application/json", "X-Selia-Timestamp": str(ts), "X-Selia-Signature": sign_relay(secret, body, ts)}


# =========================================================================== pure / wire-only
def test_production_validator_fails_closed():
    base = {f.upper(): "x" * 40 for f in ("postgres_password", "redis_password", "jwt_secret_key", "mfa_encryption_key",
                                          "s3_access_key", "s3_secret_key", "whatsapp_webhook_secret", "whatsapp_verify_token",
                                          "email_webhook_secret", "voice_telephony_secret", "webchat_shared_token",
                                          "payment_webhook_secret", "voice_session_secret", "n8n_webhook_secret",
                                          "quote_link_secret", "integration_secret_key", "carrier_webhook_secret")}
    prod = dict(environment="production", database_url="postgresql+psycopg://u:p@h/db", metrics_token="m" * 32,
                **{k.lower(): v for k, v in base.items()})
    # 1. all channels disabled -> starts
    ok = Settings(_env_file=None, **{**prod, "payment_provider_mode": "disabled"})
    assert provider_configuration_problems(ok) == []
    cases = {
        "simulator": {"payment_provider_mode": "simulator"},
        "adapter": {"payment_provider_mode": "disabled", "sms_provider_mode": "adapter"},
        "no_activation": {"payment_provider_mode": "disabled", "whatsapp_provider_mode": "live",
                          "whatsapp_api_token": "EAAG" + "a" * 40, "whatsapp_phone_number_id": "1234567890"},
        "placeholder": {"payment_provider_mode": "disabled", "sms_provider_mode": "live", "sms_owner_activated": True,
                        "twilio_account_sid": "dev_placeholder_twilio_sid", "twilio_auth_token": "t" * 32,
                        "sms_from_number": "+212500000000"},
        "http_endpoint": {"payment_provider_mode": "sandbox", "payment_owner_activated": True,
                          "payment_api_key": "sk_test_" + "k" * 24, "payment_api_base_url": "http://api.stripe.com"},
        "plain_smtp": {"payment_provider_mode": "disabled", "email_provider_mode": "live", "email_owner_activated": True,
                       "smtp_host": "smtp.example.ma", "smtp_username": "u", "smtp_password": "p" * 20,
                       "smtp_from_address": "no-reply@example.ma", "smtp_security": "none"},
    }
    rejected = {}
    for name, over in cases.items():
        with pytest.raises(ValueError) as exc:
            Settings(_env_file=None, **{**prod, **over})
        msg = str(exc.value)
        assert "sk_test_" not in msg and "t" * 32 not in msg  # field names only, never values
        rejected[name] = msg.split("configuration for ", 1)[-1][:160]
    with pytest.raises(ValueError, match="Unknown provider mode") as unknown:
        Settings(_env_file=None, environment="development", sms_provider_mode="yolo",
                 twilio_auth_token="ECHO_CANARY_VALUE_123")
    assert "ECHO_CANARY" not in str(unknown.value)
    with pytest.raises(ValueError) as short:
        Settings(_env_file=None, environment="development", jwt_secret_key="short_canary")
    assert "short_canary" not in str(short.value)
    assert "input_value" not in str(unknown.value)  # hide_input_in_errors: no raw settings in startup logs
    good_live = Settings(_env_file=None, **{**prod, "payment_provider_mode": "disabled", "whatsapp_provider_mode": "live",
                                            "whatsapp_owner_activated": True, "whatsapp_api_token": "EAAG" + "a" * 40,
                                            "whatsapp_phone_number_id": "1234567890"})
    assert good_live.whatsapp_provider_mode == "live"
    observe("production_validator", {"accepted": ["all_disabled", "whatsapp_live_activated"], "rejected": rejected})


def test_outbound_endpoint_policy_ssrf():
    assert validate_provider_endpoint("http://127.0.0.1:9/x", "adapter", development=True)
    refused = []
    for url, mode, dev in (("http://127.0.0.1:9/x", "live", False), ("http://127.0.0.1:9/x", "adapter", False),
                           ("https://10.0.0.5/x", "live", False), ("https://169.254.169.254/latest", "sandbox", False),
                           ("http://api.stripe.com", "live", False), ("https://user:pw@api.stripe.com", "live", False),
                           ("file:///etc/passwd", "live", False)):
        with pytest.raises(EndpointPolicyError):
            validate_provider_endpoint(url, mode, development=dev)
        refused.append(url.split("@")[-1])
    assert validate_provider_endpoint("https://graph.facebook.com", "live", development=False)
    observe("endpoint_policy_refused", refused)


def test_defect3_dedup_key_is_stable_across_processes():
    body = wa_status_body("wamid.dedup", "delivered", 1734600000)
    here = body_digest(body)
    runs = []
    for seed in ("1", "2"):
        out = subprocess.run([sys.executable, "-m", "tests.integrations.c13_subprocess", "digest", body.hex()],
                             cwd=ROOT, capture_output=True, text=True, timeout=60,
                             env={**os.environ, "PYTHONHASHSEED": seed})
        assert out.returncode == 0, out.stderr
        runs.append(json.loads(out.stdout))
    assert runs[0]["sha256"] == runs[1]["sha256"] == here == hashlib.sha256(body).hexdigest()
    # The pre-C13 key (Python's salted hash) differs between processes: duplicates slipped through.
    assert runs[0]["python_hash"] != runs[1]["python_hash"]
    observe("defect3_dedup", {"sha256_equal_across_processes": True,
                              "python_hash_equal_across_processes": runs[0]["python_hash"] == runs[1]["python_hash"]})


@pytest.mark.asyncio
async def test_whatsapp_adapter_wire_send_media_ssrf_and_inline_retry_after(wire):
    reg = ProviderRegistry(cfg_for(wire))
    wa = reg.provider_for("WHATSAPP")
    receipt = await wa.send(recipient="+212600000001", content="Bonjour", idempotency_key=f"k-{uuid.uuid4()}")
    assert receipt.provider_message_id.startswith("wamid.") and not receipt.simulated
    req = wire["stub"].matching("POST", f"/v21.0/{PNID}/messages")[-1]
    sent = json.loads(req["body"])
    assert sent["to"] == "212600000001" and sent["type"] == "text" and req["headers"]["Idempotency-Key"]
    # SSRF: a media URL pointing at a private/loopback host never leaves Selia
    before = len(wire["stub"].requests)
    with pytest.raises(ProviderError) as exc:
        await wa.send(recipient="+212600000001", content="doc", idempotency_key="k-ssrf",
                      metadata={"media_url": "http://127.0.0.1:8000/internal/invoice.pdf"})
    assert exc.value.terminal and len(wire["stub"].requests) == before
    # 429 with a short Retry-After is honoured inline: one wait, then success, same idempotency key
    wire["p"].script["graph"].append((429, {"Retry-After": "1"}))
    started = time.perf_counter()
    r2 = await wa.send(recipient="+212600000001", content="retry", idempotency_key="k-429-inline")
    waited = time.perf_counter() - started
    assert r2.attempts == 2 and waited >= 1.0
    keys = [r["headers"].get("Idempotency-Key") for r in wire["stub"].matching("POST", f"/v21.0/{PNID}/messages")[-2:]]
    assert keys == ["k-429-inline", "k-429-inline"]
    observe("whatsapp_adapter", {"wamid_prefix": receipt.provider_message_id[:6], "latency_ms": receipt.latency_ms,
                                 "media_ssrf_blocked_before_network": True, "inline_retry_after_s": round(waited, 2),
                                 "attempts": r2.attempts})


@pytest.mark.asyncio
async def test_circuit_breaker_opens_on_sustained_503_and_half_opens(wire):
    reg = ProviderRegistry(cfg_for(wire, provider_breaker_threshold=2, provider_breaker_cooldown_seconds=1.0))
    wa = reg.provider_for("WHATSAPP")
    wire["p"].script["graph"].extend([(503, {})] * 4)
    for _ in range(2):
        with pytest.raises(ProviderError) as exc:
            await wa.send(recipient="+212600000002", content="x", idempotency_key=f"k-{uuid.uuid4()}")
        assert exc.value.retryable and exc.value.status == 503
    assert wa.http.breaker.state == "open"
    n = len(wire["stub"].requests)
    with pytest.raises(ProviderError, match="circuit open"):
        await wa.send(recipient="+212600000002", content="x", idempotency_key="k-open")
    assert len(wire["stub"].requests) == n  # open breaker: no request leaves
    await asyncio.sleep(1.1)
    assert wa.http.breaker.state == "half_open"
    ok = await wa.send(recipient="+212600000002", content="probe", idempotency_key="k-probe")
    assert ok.provider_message_id and wa.http.breaker.state == "closed"
    observe("circuit_breaker", {"opened_after_failed_requests": 2, "requests_while_open": 0,
                                "half_open_probe_closed": True})


@pytest.mark.asyncio
async def test_n8n_signed_post_and_denylist_before_network(wire):
    cfg = cfg_for(wire)
    res = await N8NIntegrationGateway.dispatch_event_to_n8n(
        webhook_url=None, secret_key=N8N_SECRET, event_type="order.paid",
        payload={"order_number": "ORD-1", "total_minor": 12000, "currency": "MAD"}, idempotency_key="n8n-1", cfg=cfg)
    assert res["dispatched"] and res["status_code"] == 200
    assert wire["p"].n8n_signature_valid[-1] is True
    assert "payload" not in res and "headers" not in res  # no signature/payload echo
    n = len(wire["stub"].matching("POST", "/webhook/selia"))
    blocked = []
    for event_type, payload in (("inventory:adjust", {}), ("prices:modify", {}), ("order.updated", {"requested_action": "refunds:approve"}),
                                ("orders:mark_paid", {}), ("quotes:approve", {}), ("po:approve", {})):
        with pytest.raises(N8NSecurityViolationError):
            await N8NIntegrationGateway.dispatch_event_to_n8n(
                webhook_url=None, secret_key=N8N_SECRET, event_type=event_type, payload=payload,
                idempotency_key="n8n-x", cfg=cfg)
        blocked.append(event_type if not payload else payload["requested_action"])
    assert len(wire["stub"].matching("POST", "/webhook/selia")) == n  # nothing left Selia
    with pytest.raises(ProviderError):  # caller-chosen destination refused (SSRF)
        await N8NIntegrationGateway.dispatch_event_to_n8n(
            webhook_url="http://127.0.0.1:1/evil", secret_key=N8N_SECRET, event_type="order.paid", payload={},
            idempotency_key="n8n-2", cfg=cfg)
    observe("n8n", {"signed_post_verified_by_receiver": True, "denylist_blocked_before_network": blocked,
                    "caller_destination_refused": True})


# =========================================================================== PostgreSQL + routes
@pytest.mark.asyncio
async def test_defect1_whatsapp_truthful_lifecycle_and_signed_status_callbacks(wire, pg_tenant):
    reg = ProviderRegistry(cfg_for(wire))
    async with pg_app() as (factory, client):
        log = await enqueue(factory, "WHATSAPP", "+212600000010")
        assert log.status == "QUEUED" and log.sent_at is None and log.provider_message_id is None
        worker = PlatformWorker(session_factory=factory, dispatcher=OutboxChannelDispatcher(reg))
        assert await worker._relay_outbox(TENANT) >= 1
        sent = await fetch_log(factory, log.id)
        assert sent.status == "SENT" and sent.provider_message_id.startswith("wamid.") and sent.delivered_at is None
        wamid = sent.provider_message_id
        ts = int(time.time())
        url = f"/api/v1/channels/webhooks/whatsapp/{TENANT}"
        # forged signature -> 401, nothing changes
        body = wa_status_body(wamid, "delivered", ts)
        forged = await client.post(url, content=body, headers=wa_headers(body, "not-the-secret"))
        assert forged.status_code == 401
        assert (await fetch_log(factory, log.id)).status == "SENT"
        r1 = await client.post(url, content=body, headers=wa_headers(body))
        assert r1.status_code == 200 and r1.json()["status_updates"]["applied"] == 1
        assert (await fetch_log(factory, log.id)).status == "DELIVERED"
        replay = await client.post(url, content=body, headers=wa_headers(body))
        assert replay.json()["status"] == "duplicate_ignored"
        body_read = wa_status_body(wamid, "read", ts + 5)
        assert (await client.post(url, content=body_read, headers=wa_headers(body_read))).status_code == 200
        # late / out-of-order "sent" must not downgrade READ
        late = wa_status_body(wamid, "sent", ts - 30)
        r_late = await client.post(url, content=late, headers=wa_headers(late))
        assert r_late.json()["status_updates"] == {"applied": 0, "ignored": 1, "unknown_message": 0}
        final = await fetch_log(factory, log.id)
        assert final.status == "READ" and final.delivered_at and final.read_at
        # the dedup key of a status-only callback is the SHA-256 of the body
        async with factory() as s:
            await bind_tenant_context(s, TENANT)
            from src.backend.models.entities import InboundRawEvent
            key = f"wa_body_{body_digest(body)}"
            assert (await s.execute(select(func.count()).select_from(InboundRawEvent).where(
                InboundRawEvent.provider_event_id == key))).scalar() == 1
    observe("defect1_lifecycle", {"at_enqueue": "QUEUED", "after_worker": "SENT", "forged_callback": 401,
                                  "after_delivered_callback": "DELIVERED", "replay": "duplicate_ignored",
                                  "after_read": "READ", "late_sent_applied": 0, "final": "READ"})


@pytest.mark.asyncio
async def test_defect2_email_inbound_hmac_and_spf_dkim_fail_closed(pg_tenant):
    url = f"/api/v1/channels/webhooks/email/{TENANT}"
    base = {"to": EMAIL_ASSET, "from": "Sara <sara@client.ma>", "subject": "Devis", "text": "Bonjour"}

    def body(**over):
        return json.dumps({**base, "message_id": f"<m{uuid.uuid4().hex}@client.ma>", **over}).encode()
    results = {}
    async with pg_app() as (_, client):
        b = body(spf="pass", dkim="pass")
        results["legacy_bearer"] = (await client.post(url, content=b, headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {EMAIL_SECRET}"})).status_code
        results["bad_hmac"] = (await client.post(url, content=b, headers=relay_headers(b, "wrong"))).status_code
        results["expired_ts"] = (await client.post(url, content=b, headers=relay_headers(b, ts=int(time.time()) - 3600))).status_code
        b2 = body(dkim="pass")
        results["missing_spf"] = (await client.post(url, content=b2, headers=relay_headers(b2))).status_code
        b3 = body(spf="pass", dkim="fail")
        results["failed_dkim"] = (await client.post(url, content=b3, headers=relay_headers(b3))).status_code
        b4 = body(spf="softfail", dkim="pass")
        results["softfail_spf"] = (await client.post(url, content=b4, headers=relay_headers(b4))).status_code
        b5 = body(spf="pass", dkim="pass")
        ok = await client.post(url, content=b5, headers=relay_headers(b5))
        results["valid"] = ok.status_code
        assert ok.json()["processed_count"] == 1
    assert results == {"legacy_bearer": 401, "bad_hmac": 401, "expired_ts": 401, "missing_spf": 403,
                       "failed_dkim": 403, "softfail_spf": 403, "valid": 200}
    observe("defect2_email_inbound", results)


@pytest.mark.asyncio
async def test_defect4_multiprocess_opt_out_blocks_marketing_not_security(wire, pg_tenant):
    reg = ProviderRegistry(cfg_for(wire))
    recipient = "+212600000044"
    out = subprocess.run([sys.executable, "-m", "tests.integrations.c13_subprocess", "optout", PG_ASYNC, TENANT,
                          "WHATSAPP", recipient, "baraka safi"], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    assert json.loads(out.stdout.strip().splitlines()[-1]) == {"recorded": True}
    async with pg_app() as (factory, _):
        # A fresh orchestrator in THIS process sees the opt-out written by the other process.
        mkt = await enqueue(factory, "WHATSAPP", recipient, message_class="MARKETING", content="Promo -20%")
        assert mkt.status == "CANCELLED" and "Opted out" in mkt.error_reason
        sec = await enqueue(factory, "WHATSAPP", recipient, message_class="SECURITY", content="Alerte de securite")
        assert sec.status == "QUEUED"
        worker = PlatformWorker(session_factory=factory, dispatcher=OutboxChannelDispatcher(reg))
        await worker._relay_outbox(TENANT)
        assert (await fetch_log(factory, sec.id)).status == "SENT"
        async with factory() as s:
            await bind_tenant_context(s, TENANT)
            rows = (await s.execute(select(NotificationOptOut).where(
                NotificationOptOut.recipient_identifier == recipient))).scalars().all()
            assert len(rows) == 1 and rows[0].scope == "MARKETING" and rows[0].keyword in ("baraka", "safi")
    # Send-time re-check: an opt-out recorded AFTER enqueue still cancels the queued marketing event.
    async with pg_app() as (factory, _):
        late = "+212600000045"
        queued = await enqueue(factory, "WHATSAPP", late, message_class="MARKETING", content="Promo")
        assert queued.status == "QUEUED"
        out2 = subprocess.run([sys.executable, "-m", "tests.integrations.c13_subprocess", "optout", PG_ASYNC, TENANT,
                               "WHATSAPP", late, "STOP"], cwd=ROOT, capture_output=True, text=True, timeout=120)
        assert out2.returncode == 0, out2.stderr[-2000:]
        sent_before = wire["p"].side_effects["graph"]
        await PlatformWorker(session_factory=factory, dispatcher=OutboxChannelDispatcher(reg))._relay_outbox(TENANT)
        assert (await fetch_log(factory, queued.id)).status == "CANCELLED"
        assert wire["p"].side_effects["graph"] == sent_before
    observe("defect4_opt_out", {"writer": "separate OS process", "marketing_after_stop": "CANCELLED",
                                "security_after_stop": "SENT", "send_time_recheck": "CANCELLED, no provider call"})


@pytest.mark.asyncio
async def test_sms_wire_send_signed_status_callback_and_voice_otp(wire, pg_tenant):
    reg = ProviderRegistry(cfg_for(wire))
    async with pg_app() as (factory, client):
        log = await enqueue(factory, "SMS", "+212600000020", content="Votre colis arrive demain.")
        await PlatformWorker(session_factory=factory, dispatcher=OutboxChannelDispatcher(reg))._relay_outbox(TENANT)
        sent = await fetch_log(factory, log.id)
        assert sent.status == "SENT" and sent.provider_message_id.startswith("SM")
        req = wire["stub"].matching("POST", f"/2010-04-01/Accounts/{TWILIO_SID}/Messages.json")[-1]
        form = dict(urllib.parse.parse_qsl(req["body"].decode()))
        assert form["From"] == SMS_FROM and form["To"] == "+212600000020"
        url = f"http://test/api/v1/channels/webhooks/sms/{TENANT}"

        def cb(status: str, token: str = TWILIO_TOKEN):
            params = {"MessageSid": sent.provider_message_id, "MessageStatus": status, "From": SMS_FROM,
                      "To": "+212600000020", "AccountSid": TWILIO_SID}
            return params, {"X-Twilio-Signature": twilio_signature(token, url, params)}
        p, h = cb("delivered", token="forged-token")
        assert (await client.post(url, data=p, headers=h)).status_code == 401
        p, h = cb("sent")
        assert (await client.post(url, data=p, headers=h)).status_code == 200
        p, h = cb("delivered")
        r = await client.post(url, data=p, headers=h)
        assert r.json()["status_updates"]["applied"] == 1
        assert (await client.post(url, data=p, headers=h)).json()["status"] == "duplicate_ignored"
        assert (await fetch_log(factory, log.id)).status == "DELIVERED"

        # Voice OTP end to end: VoiceSessionService -> registered SmsOtpDeliveryAdapter -> wire -> verify
        from src.backend.voice.service import VoiceSessionService
        set_provider_registry(reg)
        try:
            assert register_configured_otp_delivery() is True
            async with factory() as s:
                await bind_tenant_context(s, TENANT)
                svc = VoiceSessionService(s)
                vs = await svc.create_session(TENANT, caller_identifier="+212600000021", recording_consent=True)
                await svc.issue_caller_otp(TENANT, vs.session_id)
                otp_req = wire["stub"].matching("POST", f"/2010-04-01/Accounts/{TWILIO_SID}/Messages.json")[-1]
                otp_form = dict(urllib.parse.parse_qsl(otp_req["body"].decode()))
                code = "".join(ch for ch in otp_form["Body"] if ch.isdigit())[:6]
                assert otp_form["To"] == "+212600000021" and len(code) == 6
                assert (await svc.verify_caller_identity(TENANT, vs.session_id, "000000"))["verified"] is False \
                    or code == "000000"
                assert (await svc.verify_caller_identity(TENANT, vs.session_id, code))["verified"] is True
                await s.commit()
            # fail closed when SMS is disabled
            set_provider_registry(ProviderRegistry(cfg_for(wire, sms_provider_mode="disabled")))
            assert register_configured_otp_delivery() is False
            async with factory() as s:
                await bind_tenant_context(s, TENANT)
                svc = VoiceSessionService(s)
                vs2 = await svc.create_session(TENANT, caller_identifier="+212600000022")
                with pytest.raises(OtpDeliveryUnavailableError):
                    await svc.issue_caller_otp(TENANT, vs2.session_id)
                await s.rollback()
        finally:
            set_provider_registry(None)
            register_otp_delivery_adapter(None)
    observe("sms_and_otp", {"sid_prefix": "SM", "forged_callback": 401, "after_callbacks": "DELIVERED",
                            "replay": "duplicate_ignored", "voice_otp_delivered_and_verified": True,
                            "otp_unconfigured": "OtpDeliveryUnavailableError (fail closed)"})


@pytest.mark.asyncio
async def test_email_smtp_wire_send_and_signed_bounce(wire, pg_tenant):
    reg = ProviderRegistry(cfg_for(wire))
    async with pg_app() as (factory, client):
        log = await enqueue(factory, "EMAIL", "client@client.ma", content="Votre facture est disponible.",
                            subject="Facture FAC-1")
        await PlatformWorker(session_factory=factory, dispatcher=OutboxChannelDispatcher(reg))._relay_outbox(TENANT)
        sent = await fetch_log(factory, log.id)
        assert sent.status == "SENT" and sent.provider_message_id.startswith("<")
        raw = wire["sink"].messages[-1]
        mime = message_from_bytes(raw["raw"])
        assert raw["rcpts"] == ["client@client.ma"] and mime["Message-ID"] == sent.provider_message_id
        assert mime["Subject"] == "Facture FAC-1" and mime["From"] == EMAIL_ASSET and mime["Date"]
        url = f"/api/v1/channels/webhooks/email-events/{TENANT}"
        ev = json.dumps({"sender": EMAIL_ASSET, "events": [{"event": "bounced", "bounce_type": "hard",
                         "message_id": sent.provider_message_id, "recipient": "client@client.ma",
                         "reason": "550 5.1.1 user unknown"}]}).encode()
        assert (await client.post(url, content=ev, headers=relay_headers(ev, "bad"))).status_code == 401
        r = await client.post(url, content=ev, headers=relay_headers(ev))
        assert r.status_code == 200 and r.json()["status_updates"]["applied"] == 1 and r.json()["suppressed"] == 1
        bounced = await fetch_log(factory, log.id)
        assert bounced.status == "BOUNCED" and bounced.failed_at and "hard" in bounced.error_reason
        assert (await client.post(url, content=ev, headers=relay_headers(ev))).json()["status"] == "duplicate_ignored"
        mkt = await enqueue(factory, "EMAIL", "client@client.ma", message_class="MARKETING", content="Promo")
        assert mkt.status == "CANCELLED"
        tx = await enqueue(factory, "EMAIL", "client@client.ma", message_class="TRANSACTIONAL", content="Recu")
        assert tx.status == "QUEUED"
    observe("email_smtp", {"message_id_matches_sink": True, "forged_event": 401, "after_hard_bounce": "BOUNCED",
                           "marketing_suppressed_after_bounce": True, "transactional_still_queued": True})


@pytest.mark.asyncio
async def test_outbox_429_retry_after_then_success(wire, pg_tenant):
    reg = ProviderRegistry(cfg_for(wire))
    async with pg_app() as (factory, _):
        log = await enqueue(factory, "WHATSAPP", "+212600000030")
        wire["p"].script["graph"].append((429, {"Retry-After": "5"}))
        t0 = datetime.now(timezone.utc)
        async with factory() as s:
            await OutboxService.dispatch_pending_events(s, OutboxChannelDispatcher(reg), tenant_id=TENANT, now=t0)
        ev = await fetch_event(factory, log.outbox_event_id)
        assert ev.status == OutboxStatus.FAILED and ev.retry_count == 1 and "http_429" in ev.last_error
        delay = (ev.next_retry_at - t0).total_seconds()
        assert 5.0 <= delay <= 6.1
        assert (await fetch_log(factory, log.id)).status == "QUEUED"
        async with factory() as s:  # before Retry-After: not eligible
            assert await OutboxService.dispatch_pending_events(s, OutboxChannelDispatcher(reg), tenant_id=TENANT,
                                                                now=t0 + timedelta(seconds=2)) == []
        async with factory() as s:
            await OutboxService.dispatch_pending_events(s, OutboxChannelDispatcher(reg), tenant_id=TENANT,
                                                        now=t0 + timedelta(seconds=7))
        assert (await fetch_event(factory, log.outbox_event_id)).status == OutboxStatus.DELIVERED
        assert (await fetch_log(factory, log.id)).status == "SENT"
    observe("outbox_429", {"retry_after_header_s": 5, "scheduled_delay_s": round(delay, 2),
                           "early_dispatch_skipped": True, "after_retry": "SENT"})


@pytest.mark.asyncio
async def test_outbox_outage_breaker_dlq_and_redrive_without_duplicates(wire, pg_tenant):
    reg = ProviderRegistry(cfg_for(wire, provider_breaker_threshold=2, provider_breaker_cooldown_seconds=1.5))
    dispatcher = OutboxChannelDispatcher(reg)
    async with pg_app() as (factory, _):
        log = await enqueue(factory, "WHATSAPP", "+212600000031")
        key = f"outbox-{log.outbox_event_id}"
        wire["p"].script["graph"].extend([(503, {})] * 10)
        http_before = len(wire["stub"].matching("POST", f"/v21.0/{PNID}/messages"))
        t0 = datetime.now(timezone.utc)
        for i, offset in enumerate((0, 60, 180)):
            async with factory() as s:
                await OutboxService.dispatch_pending_events(s, dispatcher, tenant_id=TENANT,
                                                            now=t0 + timedelta(seconds=offset))
        http_calls = len(wire["stub"].matching("POST", f"/v21.0/{PNID}/messages")) - http_before
        ev = await fetch_event(factory, log.outbox_event_id)
        assert ev.status == OutboxStatus.DEAD_LETTER and ev.retry_count == 3 and "circuit open" in ev.last_error
        assert http_calls == 4  # 2 rounds x (1 + 1 retry); the 3rd round was stopped by the open breaker
        dead = await fetch_log(factory, log.id)
        assert dead.status == "FAILED" and dead.failed_at
        async with factory() as s:
            await bind_tenant_context(s, TENANT)
            audits = (await s.execute(select(func.count()).select_from(AuditEvent).where(
                AuditEvent.resource_id == ev.id, AuditEvent.event_type == "OUTBOX_DEAD_LETTER"))).scalar()
            assert audits == 1
        # provider recovers; breaker half-opens after cooldown; operator redrives the dead letter
        wire["p"].script["graph"].clear()
        await asyncio.sleep(1.6)
        async with factory() as s:
            await bind_tenant_context(s, TENANT)
            await OutboxService.redrive_dead_letter_event(s, TENANT, ev.id)
            await s.commit()
        assert (await fetch_log(factory, log.id)).status == "QUEUED"
        async with factory() as s:
            await OutboxService.dispatch_pending_events(s, dispatcher, tenant_id=TENANT)
        assert (await fetch_event(factory, ev.id)).status == OutboxStatus.DELIVERED
        assert (await fetch_log(factory, log.id)).status == "SENT"
        accepted = [r for r in wire["stub"].matching("POST", f"/v21.0/{PNID}/messages")
                    if r["headers"].get("Idempotency-Key") == key]
        assert len(accepted) == 5  # 4 refused + 1 accepted, all with the same idempotency key
        async with factory() as s:  # redriving a relayed event is refused: no duplicate send
            await bind_tenant_context(s, TENANT)
            with pytest.raises(ValueError, match="not DEAD_LETTER"):
                await OutboxService.redrive_dead_letter_event(s, TENANT, ev.id)
    observe("outbox_outage", {"http_calls_before_dlq": http_calls, "dlq_after_retries": 3, "dlq_audit_events": 1,
                              "log_on_dlq": "FAILED", "after_redrive": "SENT", "same_idempotency_key_all_attempts": True,
                              "second_redrive_refused": True})


@pytest.mark.asyncio
async def test_c15_messaging_402_is_rescheduled_by_the_outbox_not_dead_lettered(wire, pg_tenant):
    """Billing hiccup of our own messaging account: retried later, unlike a payment decline (terminal)."""
    reg = ProviderRegistry(cfg_for(wire, provider_breaker_cooldown_seconds=0.1))  # fatal opens for 10x = 1 s
    dispatcher = OutboxChannelDispatcher(reg)
    async with pg_app() as (factory, _):
        log = await enqueue(factory, "WHATSAPP", "+212600000402")
        wire["p"].script["graph"].append((402, {}))
        t0 = datetime.now(timezone.utc)
        async with factory() as s:
            await OutboxService.dispatch_pending_events(s, dispatcher, tenant_id=TENANT, now=t0)
        ev = await fetch_event(factory, log.outbox_event_id)
        assert ev.status == OutboxStatus.FAILED and ev.retry_count == 1 and ev.next_retry_at  # scheduled, not dead
        assert reg.messaging["WHATSAPP"].http.breaker.state == "open"
        await asyncio.sleep(1.1)
        async with factory() as s:
            await OutboxService.dispatch_pending_events(s, dispatcher, tenant_id=TENANT, now=t0 + timedelta(seconds=120))
        assert (await fetch_event(factory, ev.id)).status == OutboxStatus.DELIVERED
        assert (await fetch_log(factory, log.id)).status == "SENT"


@pytest.mark.asyncio
async def test_payments_wire_intent_reconcile_webhooks_and_refund_controls(wire, pg_tenant):
    from src.backend.domains.payments.service import (
        PaymentService, RefundExceedsPaidAmountError, UnauthorizedRefundError,
    )
    reg = ProviderRegistry(cfg_for(wire, provider_read_timeout_seconds=1.0))
    order_id = str(uuid.uuid4())
    async with pg_app() as (factory, client):
        async with factory() as s:
            await bind_tenant_context(s, TENANT)
            s.add(SalesOrder(id=order_id, tenant_id=TENANT, order_number=f"ORD-C13-{RUN}", status="PENDING_PAYMENT",
                             payment_status="UNPAID", version=1, currency="MAD", subtotal_cents=10000,
                             discount_total_cents=0, tax_total_cents=2000, grand_total_cents=12000, terms_hash="c" * 64))
            await s.commit()
        # 1. create the intent; the provider processes it but the answer is late (ambiguous timeout)
        wire["p"].slow["stripe_create"].append(1.6)
        before = wire["p"].side_effects["stripe_intent"]
        async with factory() as s:
            await bind_tenant_context(s, TENANT)
            intent = await PaymentService(s, gateway=reg.payment).create_payment_intent(
                TENANT, order_id, provider="STRIPE", idempotency_key=f"chk-{RUN}")
            await s.commit()
        assert wire["p"].side_effects["stripe_intent"] - before == 1  # reconciled, never created twice
        assert intent.provider_intent_id in wire["p"].intents and intent.status == "REQUIRES_PAYMENT_METHOD"
        assert json.loads(intent.metadata_json)["provider"]["reconciled"] is True
        searches = wire["stub"].matching("GET", "/v1/payment_intents/search")
        assert searches and intent.id in searches[-1]["query"]["query"]
        # 2. direct confirmation is refused with a real provider
        async with factory() as s:
            await bind_tenant_context(s, TENANT)
            with pytest.raises(Exception, match="provider webhook confirms"):
                await PaymentService(s, gateway=reg.payment).confirm_payment_intent(TENANT, intent.id)

        def stripe_event(etype: str, obj: dict, ts: int = None):
            b = json.dumps({"id": f"evt_{uuid.uuid4().hex[:16]}", "type": etype, "data": {"object": obj}}).encode()
            t = int(time.time()) if ts is None else ts
            sig = hmac.new(PAY_SECRET.encode(), f"{t}.".encode() + b, hashlib.sha256).hexdigest()
            return b, {"Content-Type": "application/json", "Stripe-Signature": f"t={t},v1={sig}"}
        url = f"/api/v1/payments/webhook?tenant_id={TENANT}&provider=STRIPE"
        ok_obj = {"id": intent.provider_intent_id, "amount": 12000, "currency": "mad", "status": "succeeded"}
        b, h = stripe_event("payment_intent.succeeded", ok_obj)
        forged = dict(h, **{"Stripe-Signature": h["Stripe-Signature"][:-4] + "0000"})
        codes = {"forged": (await client.post(url, content=b, headers=forged)).status_code}
        bx, hx = stripe_event("payment_intent.succeeded", ok_obj, ts=int(time.time()) - 3600)
        codes["expired"] = (await client.post(url, content=bx, headers=hx)).status_code
        bm, hm = stripe_event("payment_intent.succeeded", dict(ok_obj, amount=1200))
        codes["amount_mismatch"] = (await client.post(url, content=bm, headers=hm)).status_code
        async with factory() as s:
            await bind_tenant_context(s, TENANT)
            assert (await s.get(SalesOrder, order_id)).payment_status == "UNPAID"
        r_ok = await client.post(url, content=b, headers=h)
        codes["valid"] = r_ok.status_code
        codes["replay"] = (await client.post(url, content=b, headers=h)).json()["status"]
        assert codes == {"forged": 403, "expired": 403, "amount_mismatch": 400, "valid": 200, "replay": "duplicate_ignored"}
        async with factory() as s:
            await bind_tenant_context(s, TENANT)
            assert (await s.get(SalesOrder, order_id)).payment_status == "PAID"
        # 3. refund: four-eyes + step-up MFA + ceiling; provider refund pending -> webhook completes
        wire["p"].refund_status = "pending"
        async with factory() as s:
            await bind_tenant_context(s, TENANT)
            svc = PaymentService(s, gateway=reg.payment)
            rr = await svc.create_refund_request(TENANT, order_id, 12000, "Retour client", requested_by_user_id=USER_A,
                                                 idempotency_key=f"rf-{RUN}")
            await s.commit()
        async with factory() as s:
            await bind_tenant_context(s, TENANT)
            svc = PaymentService(s, gateway=reg.payment)
            with pytest.raises(UnauthorizedRefundError):
                await svc.approve_and_process_refund(TENANT, rr.id, USER_B, step_up_mfa_verified=False)
            with pytest.raises(UnauthorizedRefundError):
                await svc.approve_and_process_refund(TENANT, rr.id, USER_A, step_up_mfa_verified=True)
            assert wire["p"].side_effects["stripe_refund"] == 0
            done = await svc.approve_and_process_refund(TENANT, rr.id, USER_B, step_up_mfa_verified=True)
            await s.commit()
        assert done.status == "PROCESSING" and done.provider_refund_id in wire["p"].refunds
        refund_req = wire["stub"].matching("POST", "/v1/refunds")[-1]
        assert refund_req["headers"]["Idempotency-Key"] == f"refund-{rr.id}"
        async with factory() as s:
            await bind_tenant_context(s, TENANT)
            with pytest.raises(RefundExceedsPaidAmountError):  # PROCESSING counts against the ceiling
                await PaymentService(s, gateway=reg.payment).create_refund_request(
                    TENANT, order_id, 1, "Second", requested_by_user_id=USER_A)
        cr = {"id": f"ch_{RUN}", "payment_intent": intent.provider_intent_id,
              "refunds": {"data": [{"id": done.provider_refund_id, "status": "succeeded", "amount": 12000}]}}
        b_r, h_r = stripe_event("charge.refunded", cr)
        assert (await client.post(url, content=b_r, headers=h_r)).status_code == 200
        async with factory() as s:
            await bind_tenant_context(s, TENANT)
            final = await s.get(RefundRequest, rr.id)
            order = await s.get(SalesOrder, order_id)
            assert final.status == "COMPLETED" and order.payment_status == "REFUNDED"
        assert wire["p"].side_effects["stripe_refund"] == 1
    observe("payments", {"intent_created_once_after_ambiguous_timeout": True, "reconciled_via_search": True,
                         "direct_confirm_refused": True, "webhook_codes": codes,
                         "refund": {"without_mfa": "refused", "self_approval": "refused", "provider_status": "pending",
                                    "after_approval": "PROCESSING", "ceiling_counts_processing": True,
                                    "after_charge_refunded_webhook": "COMPLETED", "order": "REFUNDED",
                                    "provider_refund_calls": 1}})


# --------------------------------------------------------------------------- evidence
def _write_evidence() -> None:
    path = os.environ.get("C13_EVIDENCE_PATH")
    if path:
        Path(path).write_text(json.dumps(EVIDENCE, indent=2, default=str), encoding="utf-8")
