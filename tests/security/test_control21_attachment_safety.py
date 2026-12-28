"""
Control 21: no inbound channel may record a file as safe unless it was really scanned. The channels
receive no file bytes, so every attachment of WhatsApp, email and web chat must be stored with
is_safe = false. The scanner itself is tested in test_control21_attachment_scanner.py.
Before this, email always claimed "safe", and WhatsApp did so for media without a URL and for any
public URL. The signed webhooks run here against real PostgreSQL as the unprivileged role.
"""
import hashlib
import hmac
import json
import time
import uuid

import pytest

from src.backend.integrations.email import EmailAdapter
from src.backend.integrations.providers.webhook_auth import sign_relay
from src.backend.integrations.webchat import WebChatAdapter
from src.backend.integrations.whatsapp import WhatsAppAdapter
from src.backend.models.entities import MessageAttachment
from tests.security.test_webchat_sessions import SEND, SESSION, SITE_A, run, visitor, world  # noqa: F401 (fixture)

SECRET = "c21-webhook-secret-" + "x" * 24
PDF = {"mime_type": "application/pdf", "file_size": 2048}


def whatsapp_payload(asset, message_id, kind="document", **media):
    return {"object": "whatsapp_business_account", "entry": [{"id": "acc", "changes": [{"value": {
        "metadata": {"phone_number_id": asset}, "contacts": [{"profile": {"name": "Sara"}, "wa_id": "212600000001"}],
        "messages": [{"from": "212600000001", "id": message_id, "type": kind, kind: media}]}}]}]}


def whatsapp(**media):
    event, = WhatsAppAdapter().parse_inbound_event({}, whatsapp_payload("pn", "m1", **media), "t")
    return event.attachments[0]


# ------------------------------------------------------------------------------ adapters
@pytest.mark.parametrize("media", [
    {"id": "media-1"},                                                    # Meta's normal shape: an ID, no URL
    {"id": "media-1", "url": ""}, {"id": "media-1", "url": None},
    {"id": "media-1", "url": "https://93.184.215.14/a.pdf"},              # public address, passes the SSRF check
    {"id": "media-1", "is_safe": True, "scan_status": "clean"},           # the sender's own claim
], ids=["no-url", "empty-url", "null-url", "public-url", "claims-safe"])
def test_whatsapp_media_is_never_safe(media):
    assert whatsapp(mime_type="application/pdf", filename="a.pdf", **media)["is_safe"] is False


@pytest.mark.parametrize("url", ["http://169.254.169.254/latest/meta-data/", "http://127.0.0.1:9000/x", "file:///etc/passwd"])
def test_a_refused_whatsapp_url_is_not_kept_for_a_later_download(url):
    att = whatsapp(id="media-1", mime_type="application/pdf", url=url)
    assert (att["url"], att["is_safe"]) == (None, False)


@pytest.mark.parametrize("att", [
    {"filename": "a.pdf", "content_type": "application/pdf", "size": 10},
    {"filename": "a.pdf", "content_type": "application/pdf", "size": 10, "url": "https://files.example/a.pdf"},
    {"filename": "a.pdf", "content_type": "application/pdf", "size": 10, "is_safe": True},
], ids=["no-url", "url", "claims-safe"])
def test_email_attachments_are_never_safe(att):
    event, = EmailAdapter().parse_inbound_event({}, {"message_id": "m", "from": "a@b.ma", "attachments": [att]}, "t")
    assert [a["is_safe"] for a in event.attachments] == [False]


def test_web_chat_attachments_are_never_safe():
    event, = WebChatAdapter().parse_inbound_event({}, {"message": "x", "session_id": "s", "message_id": "m", "attachments": [
        {"file_name": "a.pdf", "url": "https://files.example/a.pdf", "is_safe": True, **PDF}]}, "t")
    assert [a["is_safe"] for a in event.attachments] == [False]


# ------------------------------------------------------------------------------ signed routes -> PostgreSQL
def stored(world, conversation_channel):  # noqa: F811
    """(file name, column value, value in the message JSON) of every attachment on that channel."""
    rows = world.su.execute(
        "SELECT a.file_name, a.is_safe, m.attachments_json FROM message_attachments a "
        "JOIN conversation_messages m ON m.id = a.message_id JOIN conversations c ON c.id = m.conversation_id "
        "WHERE a.tenant_id = %s AND c.channel_type = %s ORDER BY a.file_name", (world.a, conversation_channel)).fetchall()
    return [(name, column, {x["file_name"]: x["is_safe"] for x in json.loads(raw)}[name]) for name, column, raw in rows]


def test_every_inbound_channel_stores_attachments_as_unsafe(world):  # noqa: F811
    phone, mailbox = f"pn_{uuid.uuid4().hex[:8]}", f"sales-{uuid.uuid4().hex[:8]}@shop.example"
    for channel, asset in (("WHATSAPP", phone), ("EMAIL", mailbox)):
        world.su.execute("INSERT INTO tenant_channel_integrations(id,tenant_id,channel_type,provider_asset_id,webhook_secret,is_active) "
                         "VALUES (%s,%s,%s,%s,%s,true)", (str(uuid.uuid4()), world.a, channel, asset, SECRET))

    async def body(lab):
        async with lab.client() as c:
            for i, media in enumerate(({"id": "x"}, {"id": "y", "url": "https://93.184.215.14/b.pdf"})):
                raw = json.dumps(whatsapp_payload(phone, f"wamid.{uuid.uuid4().hex}", mime_type="application/pdf",
                                                  filename=f"wa{i}.pdf", **media)).encode()
                sig = "sha256=" + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
                r = await c.post(f"/api/v1/channels/webhooks/whatsapp/{world.a}", content=raw, headers={"X-Hub-Signature-256": sig})
                assert r.status_code == 200, r.text
            raw = json.dumps({"message_id": f"<{uuid.uuid4().hex}@x>", "from": "Client <client@corp.example>", "to": mailbox,
                              "subject": "PO", "text": "attached", "spf": "pass", "dkim": "pass", "attachments": [
                                  {"filename": "mail.pdf", "content_type": "application/pdf", "size": 2048, "is_safe": True}]}).encode()
            ts = int(time.time())
            r = await c.post(f"/api/v1/channels/webhooks/email/{world.a}", content=raw,
                             headers={"X-Selia-Timestamp": str(ts), "X-Selia-Signature": sign_relay(SECRET, raw, ts)})
            assert r.status_code == 200, r.text
            opened = (await c.post(SESSION, json={"widget_id": world.widget_a}, headers={"Origin": SITE_A})).json()
            r = await c.post(SEND, headers=visitor(opened["session_token"]), json={
                "message": "hi", "attachments": [{"file_name": "chat.pdf", "url": "https://files.example/c.pdf", **PDF}]})
            assert r.status_code == 200, r.text
    run(body)
    assert stored(world, "WHATSAPP") == [("wa0.pdf", False, False), ("wa1.pdf", False, False)]
    assert stored(world, "EMAIL") == [("mail.pdf", False, False)]
    assert stored(world, "WEB_CHAT") == [("chat.pdf", False, False)]


def test_a_row_written_without_the_flag_is_unsafe(world):  # noqa: F811
    assert MessageAttachment.__table__.c.is_safe.default.arg is False
    default = world.su.execute("SELECT column_default FROM information_schema.columns "
                               "WHERE table_name = 'message_attachments' AND column_name = 'is_safe'").fetchone()[0]
    assert default == "false"
