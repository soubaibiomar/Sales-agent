"""
C14: dead-lettering never writes a cleartext recipient into the immutable, hash-chained audit_logs
(real dev PostgreSQL, sales_app_user, FORCE RLS, migration 014 chain trigger active).
"""
from __future__ import annotations

import asyncio
import json
import sys
import uuid
import warnings

import psycopg
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

if sys.platform == "win32":
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from src.backend.core.database import bind_tenant_context
from src.backend.core.pii import mask_recipient, recipient_hmac
from src.backend.domains.conversations.outbox import OutboxService, OutboxStatus
from src.backend.integrations.providers.base import ProviderError
from src.backend.models.entities import AuditEvent, OutboxEvent
from tests.pg_target import PG_TARGET

PG_ASYNC = f"postgresql+psycopg://sales_app_user:sales_app_dev_password@{PG_TARGET}"
PG_APP = f"postgresql://sales_app_user:sales_app_dev_password@{PG_TARGET}"
PG_ADMIN = f"postgresql://postgres:postgres_dev_password_change_in_prod@{PG_TARGET}"
RUN = uuid.uuid4().hex[:8]
TENANTS = (f"t_c14pii_a_{RUN}", f"t_c14pii_b_{RUN}")
PHONE, EMAIL = "+212 661-234-567", "Amina.Berrada@client-c14.ma"
PHONE_DIGITS = "212661234567"


@pytest.fixture(scope="module")
def tenants():
    with psycopg.connect(PG_APP) as c:
        for t in TENANTS:
            c.execute("INSERT INTO tenants (id, name, slug, is_active) VALUES (%s, 'C14 PII', %s, true)", (t, f"slug-{t}"))
        c.commit()
    yield TENANTS
    with psycopg.connect(PG_ADMIN) as c:
        for t in TENANTS:
            c.execute("DELETE FROM tenants WHERE id = %s", (t,))
        c.commit()


def test_mask_and_hmac_units():
    assert mask_recipient(PHONE) == "***4567"
    assert mask_recipient(EMAIL) == "A***@client-c14.ma"
    assert mask_recipient("") == ""
    a, b = TENANTS
    # normalisation: formatting / case do not change the digest; the tenant does
    assert recipient_hmac(a, PHONE) == recipient_hmac(a, "+212661234567")
    assert recipient_hmac(a, EMAIL) == recipient_hmac(a, EMAIL.lower())
    assert recipient_hmac(a, PHONE) != recipient_hmac(b, PHONE)
    assert len(recipient_hmac(a, PHONE)) == 64


@pytest.mark.asyncio
async def test_dead_letter_audit_has_no_cleartext_recipient(tenants):
    tenant = tenants[0]
    engine = create_async_engine(PG_ASYNC)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def refusing_dispatcher(event):
        # the provider's refusal text echoes the recipient, as real APIs do
        raise ProviderError(f"recipient {event.recipient_identifier} rejected", status=400, terminal=True)

    try:
        ids = []
        async with factory() as s:
            await bind_tenant_context(s, tenant)
            for channel, recipient in (("SMS", PHONE), ("EMAIL", EMAIL)):
                ev = OutboxEvent(id=str(uuid.uuid4()), tenant_id=tenant, event_type="NOTIFICATION", channel_type=channel,
                                 message_class="TRANSACTIONAL", recipient_identifier=recipient,
                                 payload_json=json.dumps({"content": "Votre facture"}), max_retries=3)
                s.add(ev)
                ids.append(ev.id)
            await s.commit()
        async with factory() as s:
            await OutboxService.dispatch_pending_events(s, refusing_dispatcher, tenant_id=tenant)
        async with factory() as s:
            await bind_tenant_context(s, tenant)
            events = (await s.execute(select(OutboxEvent).where(OutboxEvent.id.in_(ids)))).scalars().all()
            assert {e.status for e in events} == {OutboxStatus.DEAD_LETTER}
            audits = (await s.execute(select(AuditEvent).where(
                AuditEvent.tenant_id == tenant, AuditEvent.event_type == "OUTBOX_DEAD_LETTER"))).scalars().all()
    finally:
        await engine.dispose()
    assert len(audits) == 2
    for a in audits:
        raw = a.payload_json if isinstance(a.payload_json, str) else json.dumps(a.payload_json)
        flat = raw.replace(" ", "").replace("-", "")
        assert PHONE_DIGITS not in flat and "661234567" not in flat
        assert EMAIL.lower() not in raw.lower() and "berrada" not in raw.lower()
        payload = json.loads(raw)
        assert "recipient" not in payload
        assert payload["recipient_masked"] in ("***4567", "A***@client-c14.ma")
        assert len(payload["recipient_hmac"]) == 64
    # the digest still correlates the same recipient within the tenant
    by_channel = {json.loads(a.payload_json if isinstance(a.payload_json, str) else json.dumps(a.payload_json))["channel_type"]:
                  json.loads(a.payload_json if isinstance(a.payload_json, str) else json.dumps(a.payload_json)) for a in audits}
    assert by_channel["SMS"]["recipient_hmac"] == recipient_hmac(tenant, PHONE)
    # Whole-table check over the raw rows (also the hash-chain columns) for this tenant.
    with psycopg.connect(PG_ADMIN) as c:
        rows = c.execute("SELECT row_to_json(a)::text FROM audit_logs a WHERE tenant_id = %s", (tenant,)).fetchall()
    blob = " ".join(r[0] for r in rows)
    assert PHONE_DIGITS not in blob.replace(" ", "").replace("-", "") and EMAIL.lower() not in blob.lower()
