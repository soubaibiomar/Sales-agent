"""
C13 outbound messaging adapters: WhatsApp Cloud API, Twilio-shaped SMS, SMTP email, and a
clearly-labelled simulator.

Every adapter returns a ProviderReceipt carrying the provider's own message id (wamid, SMS SID,
RFC 5322 Message-ID). A receipt means "accepted by the provider", never "delivered": delivery
and read states arrive later through signed status callbacks (notifications/lifecycle.py).

Logging: channel, provider, status/exception class and latency only. Recipients, bodies, OTP
codes, tokens and passwords are never logged or put into error messages.
"""
from __future__ import annotations

import asyncio
import logging
import smtplib
import socket
import ssl
import time
import uuid
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Any, Dict, Optional

from src.backend.core.media_security import validate_media_url
from src.backend.integrations.providers.base import (
    CircuitOpenError, HttpPolicy, ProviderError, ProviderMode, ProviderReceipt,
    ResilientHttpClient, validate_provider_endpoint,
)
from src.backend.voice.tts_providers import CircuitBreaker

logger = logging.getLogger("providers.messaging")


class MessageProvider:
    channel = ""
    name = ""
    mode = ProviderMode.DISABLED

    async def send(self, *, recipient: str, content: str, subject: Optional[str] = None,
                   idempotency_key: str, metadata: Optional[Dict[str, Any]] = None) -> ProviderReceipt:
        raise NotImplementedError


class SimulatorMessageProvider(MessageProvider):
    """Development-only stand-in: nothing leaves the process and the result says so."""
    mode = ProviderMode.SIMULATOR

    def __init__(self, channel: str):
        self.channel, self.name = channel, "simulator"

    async def send(self, *, recipient, content, subject=None, idempotency_key, metadata=None) -> ProviderReceipt:
        return ProviderReceipt(provider="simulator", channel=self.channel, mode=self.mode,
                               provider_message_id=f"sim_{uuid.uuid4().hex}", provider_status="simulated",
                               simulated=True)


def _e164_digits(recipient: str) -> str:
    cleaned = recipient.replace(" ", "").replace("-", "")
    digits = cleaned[1:] if cleaned.startswith("+") else cleaned
    if not digits.isdigit() or not 8 <= len(digits) <= 15:
        raise ProviderError("recipient is not an E.164 phone number", terminal=True)
    return digits


class WhatsAppCloudProvider(MessageProvider):
    """POST {base}/{version}/{phone_number_id}/messages (Meta Graph API shape)."""
    channel, name = "WHATSAPP", "meta_whatsapp_cloud"

    def __init__(self, *, base_url: str, api_version: str, phone_number_id: str, token: str, mode: str,
                 policy: HttpPolicy, development: bool, transport=None, sleep=None):
        self.mode = mode
        self.base_url = validate_provider_endpoint(base_url, mode, development=development).rstrip("/")
        self.api_version, self.phone_number_id, self._token = api_version, phone_number_id, token
        kw = {"transport": transport}
        if sleep is not None:
            kw["sleep"] = sleep
        self.http = ResilientHttpClient("whatsapp", policy, **kw)

    def build_payload(self, recipient: str, content: str, metadata: Dict[str, Any]) -> Dict[str, Any]:
        to = _e164_digits(recipient)
        template = metadata.get("whatsapp_template")
        media_url = metadata.get("media_url")
        if template:
            # Outside the 24 h customer-care window Meta only accepts approved templates.
            return {"messaging_product": "whatsapp", "to": to, "type": "template",
                    "template": {"name": str(template["name"]),
                                 "language": {"code": str(template.get("language", "fr"))},
                                 "components": template.get("components", [])}}
        if media_url:
            try:
                validate_media_url(str(media_url))  # SSRF: user-influenced URL, resolved and checked
            except Exception as exc:  # noqa: BLE001
                raise ProviderError(f"whatsapp: media url refused ({type(exc).__name__})", terminal=True) from None
            kind = str(metadata.get("media_type", "document"))
            return {"messaging_product": "whatsapp", "to": to, "type": kind,
                    kind: {"link": str(media_url), "caption": content[:1024]}}
        return {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to,
                "type": "text", "text": {"preview_url": False, "body": content[:4096]}}

    async def send(self, *, recipient, content, subject=None, idempotency_key, metadata=None) -> ProviderReceipt:
        if not self._token or not self.phone_number_id:
            raise ProviderError("whatsapp: credentials not configured")
        payload = self.build_payload(recipient, content, metadata or {})
        url = f"{self.base_url}/{self.api_version}/{self.phone_number_id}/messages"
        resp, attempts, latency = await self.http.request(
            "POST", url, json=payload, headers={"Authorization": f"Bearer {self._token}"},
            idempotency_key=idempotency_key)
        body = resp.json()
        messages = body.get("messages") or []
        if not messages or not messages[0].get("id"):
            raise ProviderError("whatsapp: accepted response without message id", retryable=True, ambiguous=True)
        return ProviderReceipt(provider=self.name, channel=self.channel, mode=self.mode,
                               provider_message_id=str(messages[0]["id"]),
                               provider_status=str(messages[0].get("message_status", "accepted")),
                               external_request_id=resp.headers.get("x-fb-trace-id"),
                               latency_ms=round(latency, 2), attempts=attempts)


class TwilioSmsProvider(MessageProvider):
    """POST {base}/2010-04-01/Accounts/{sid}/Messages.json (Twilio REST shape, HTTP Basic auth)."""
    channel, name = "SMS", "twilio"

    def __init__(self, *, base_url: str, account_sid: str, auth_token: str, from_number: str,
                 status_callback_base: str, mode: str, policy: HttpPolicy, development: bool,
                 transport=None, sleep=None):
        self.mode = mode
        self.base_url = validate_provider_endpoint(base_url, mode, development=development).rstrip("/")
        self.account_sid, self._auth_token, self.from_number = account_sid, auth_token, from_number
        self.status_callback_base = status_callback_base.rstrip("/")
        kw = {"transport": transport}
        if sleep is not None:
            kw["sleep"] = sleep
        self.http = ResilientHttpClient("twilio", policy, **kw)

    async def send(self, *, recipient, content, subject=None, idempotency_key, metadata=None) -> ProviderReceipt:
        if not (self.account_sid and self._auth_token and self.from_number):
            raise ProviderError("twilio: credentials not configured")
        metadata = metadata or {}
        form = {"To": "+" + _e164_digits(recipient), "From": self.from_number, "Body": content[:1600]}
        tenant_id = metadata.get("tenant_id")
        if self.status_callback_base and tenant_id:
            form["StatusCallback"] = f"{self.status_callback_base}/api/v1/channels/webhooks/sms/{tenant_id}"
        url = f"{self.base_url}/2010-04-01/Accounts/{self.account_sid}/Messages.json"
        resp, attempts, latency = await self.http.request(
            "POST", url, data=form, auth=(self.account_sid, self._auth_token),
            headers={"I-Twilio-Idempotency-Token": idempotency_key}, idempotency_key=idempotency_key)
        body = resp.json()
        if not body.get("sid"):
            raise ProviderError("twilio: accepted response without sid", retryable=True, ambiguous=True)
        return ProviderReceipt(provider=self.name, channel=self.channel, mode=self.mode,
                               provider_message_id=str(body["sid"]), provider_status=str(body.get("status", "queued")),
                               external_request_id=resp.headers.get("Twilio-Request-Id"),
                               latency_ms=round(latency, 2), attempts=attempts)


class SmtpEmailProvider(MessageProvider):
    """Transactional email over SMTP (STARTTLS / implicit TLS; plain only for the local wire lab)."""
    channel, name = "EMAIL", "smtp"

    def __init__(self, *, host: str, port: int, username: str, password: str, security: str,
                 from_address: str, timeout: float, mode: str, development: bool,
                 breaker_threshold: int = 3, breaker_cooldown: float = 30.0):
        if security == "none" and not (development and mode == ProviderMode.ADAPTER):
            raise ProviderError("smtp: plaintext SMTP is allowed only for the development wire lab", terminal=True)
        if security == "none" and host not in ("127.0.0.1", "localhost", "::1"):
            raise ProviderError("smtp: plaintext SMTP only on loopback", terminal=True)
        self.mode = mode
        self.host, self.port, self.username, self._password = host, port, username, password
        self.security, self.from_address, self.timeout = security, from_address, timeout
        self.breaker = CircuitBreaker(breaker_threshold, breaker_cooldown)

    def build_message(self, recipient: str, content: str, subject: Optional[str], idempotency_key: str) -> EmailMessage:
        if "@" not in recipient or recipient.count("@") != 1 or any(c in recipient for c in "\r\n<>,;"):
            raise ProviderError("email: invalid recipient address", terminal=True)
        domain = self.from_address.split("@", 1)[-1] or "selia.local"
        msg = EmailMessage()
        msg["From"] = self.from_address
        msg["To"] = recipient
        msg["Subject"] = (subject or "Selia").replace("\r", " ").replace("\n", " ")[:200]
        msg["Date"] = formatdate(localtime=False, usegmt=True)
        msg["Message-ID"] = make_msgid(idstring=uuid.uuid4().hex[:12], domain=domain)
        msg["X-Selia-Idempotency-Key"] = idempotency_key
        msg["Auto-Submitted"] = "auto-generated"
        msg.set_content(content)
        return msg

    def _send_sync(self, msg: EmailMessage) -> None:
        ctx = ssl.create_default_context()
        if self.security == "ssl":
            client = smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout, context=ctx)
        else:
            client = smtplib.SMTP(self.host, self.port, timeout=self.timeout)
        try:
            client.ehlo()
            if self.security == "starttls":
                client.starttls(context=ctx)
                client.ehlo()
            if self.username and self._password:
                client.login(self.username, self._password)
            refused = client.send_message(msg)
            if refused:
                raise smtplib.SMTPRecipientsRefused(refused)
        finally:
            try:
                client.quit()
            except Exception:  # noqa: BLE001
                client.close()

    async def send(self, *, recipient, content, subject=None, idempotency_key, metadata=None) -> ProviderReceipt:
        if not (self.host and self.from_address):
            raise ProviderError("smtp: not configured")
        if not self.breaker.allow():
            raise CircuitOpenError("smtp")
        msg = self.build_message(recipient, content, subject, idempotency_key)
        started = time.perf_counter()
        try:
            await asyncio.to_thread(self._send_sync, msg)
        except smtplib.SMTPRecipientsRefused:
            self.breaker.success()
            raise ProviderError("smtp: recipient refused", terminal=True) from None
        except smtplib.SMTPAuthenticationError:
            self.breaker.failure(fatal=True)
            raise ProviderError("smtp: authentication failed") from None
        except smtplib.SMTPResponseException as exc:
            code = int(getattr(exc, "smtp_code", 0) or 0)
            if 400 <= code < 500:
                self.breaker.failure()
                raise ProviderError(f"smtp: {code}", status=code, retryable=True) from None
            self.breaker.success()
            raise ProviderError(f"smtp: {code}", status=code, terminal=True) from None
        except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, ConnectionError,
                socket.timeout, TimeoutError, OSError) as exc:
            self.breaker.failure()
            raise ProviderError(f"smtp: transport_{type(exc).__name__}", retryable=True) from None
        self.breaker.success()
        return ProviderReceipt(provider=self.name, channel=self.channel, mode=self.mode,
                               provider_message_id=str(msg["Message-ID"]), provider_status="accepted",
                               latency_ms=round((time.perf_counter() - started) * 1000.0, 2))
