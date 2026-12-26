"""
Email and Gmail Ingestion Channel Adapter.
Implements SPF/DKIM authentication verification, XSS sanitization, and MIME normalization.
(Baseline Controls 16, 19, 22)

C13 hardening:
* The ingestion relay is authenticated with a timestamped HMAC-SHA256 (X-Selia-Timestamp,
  X-Selia-Signature: sha256=<hex> over "<ts>.<raw body>"), compared in constant time with a
  bounded replay window - the same standard as payment and n8n webhooks. The old plain "=="
  Bearer comparison is gone.
* SPF and DKIM fail closed: a missing, unknown or non-"pass" result marks the message
  unauthenticated (it used to default to "pass"); the webhook route rejects it.
* Delivery events (delivered / bounced / complained / dropped) are parsed for the lifecycle.
"""
import re
import html
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone

from src.backend.integrations.base import BaseChannelAdapter, NormalizedInboundEvent
from src.backend.integrations.providers.webhook_auth import verify_relay_signature

EMAIL_REGEX = re.compile(r"[\w\.-]+@[\w\.-]+\.\w+")

class EmailAdapter(BaseChannelAdapter):
    """Adapter for inbound and outbound email / Gmail integration."""

    def verify_webhook_signature(self, headers: Dict[str, str], raw_body: bytes, secret: str,
                                 tolerance_seconds: int = 300) -> bool:
        """
        Constant-time HMAC-SHA256 over "<timestamp>.<raw body>" with a replay window (C13).
        Fails closed on a missing secret, signature or timestamp.
        """
        ok, _ = verify_relay_signature(headers, raw_body, secret, tolerance_seconds)
        return ok

    @staticmethod
    def sender_authentication(payload: Dict[str, Any]) -> Dict[str, Any]:
        """SPF and DKIM must both be an explicit "pass"; anything else (absent, none, softfail...) fails."""
        spf = str(payload.get("spf") or "").strip().lower()
        dkim = str(payload.get("dkim") or "").strip().lower()
        return {"spf": spf or "missing", "dkim": dkim or "missing",
                "authenticated": spf == "pass" and dkim == "pass"}

    @staticmethod
    def parse_delivery_events(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Normalizes provider delivery events: {"events": [{"event": "bounced", "message_id": "<...>",
        "recipient": "...", "reason": "...", "bounce_type": "hard"}]} (a single object is accepted too).
        """
        items = payload.get("events")
        if items is None:
            items = [payload]
        out: List[Dict[str, Any]] = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            message_id = str(item.get("message_id") or item.get("Message-ID") or "").strip()
            event = str(item.get("event") or "").strip().lower()
            if not message_id or not event:
                continue
            out.append({"message_id": message_id, "event": event,
                        "recipient": str(item.get("recipient") or "").strip().lower(),
                        "reason": str(item.get("reason") or "")[:300],
                        "bounce_type": str(item.get("bounce_type") or "").strip().lower(),
                        "event_id": str(item.get("event_id") or "")})
        return out

    def sanitize_content(self, raw_html_or_text: str) -> str:
        """
        Strips dangerous HTML/script tags to prevent stored XSS attacks (Control 19).
        """
        if not raw_html_or_text:
            return ""
        
        # Strip script and style blocks
        clean = re.sub(r"<(script|style).*?>.*?</\1>", "", raw_html_or_text, flags=re.DOTALL | re.IGNORECASE)
        # Strip all HTML tags
        clean = re.sub(r"<[^<]+?>", " ", clean)
        # Unescape entities
        clean = html.unescape(clean)
        # Collapse multiple spaces
        return re.sub(r"\s+", " ", clean).strip()

    def parse_inbound_event(self, headers: Dict[str, str], payload: Dict[str, Any], tenant_id: str) -> List[NormalizedInboundEvent]:
        """
        Parses inbound email payload (e.g. from SendGrid, Mailgun, or Gmail push notification).
        """
        provider_event_id = payload.get("message_id") or payload.get("id") or str(payload.get("timestamp", ""))
        from_field = payload.get("from", "")
        
        # Extract pure email address
        match = EMAIL_REGEX.search(from_field)
        sender_email = match.group(0).lower() if match else from_field.strip().lower()

        # Extract sender display name if present
        name_match = re.match(r"^\"?([^\"<]+)\"?\s*<", from_field)
        sender_name = name_match.group(1).strip() if name_match else sender_email

        subject = payload.get("subject", "").strip()
        body_text = payload.get("text") or payload.get("body_plain") or ""
        body_html = payload.get("html") or payload.get("body_html") or ""

        if body_text:
            content = body_text.strip()
        else:
            content = self.sanitize_content(body_html)

        if subject:
            content = f"Subject: {subject}\n\n{content}"

        # SPF / DKIM verification - fail closed (C13): missing results are NOT a pass.
        auth = self.sender_authentication(payload)
        is_authenticated = auth["authenticated"]

        attachments = []
        raw_attachments = payload.get("attachments", [])
        for att in raw_attachments:
            attachments.append({
                "file_name": att.get("filename") or att.get("name", "attachment"),
                "mime_type": att.get("content_type", "application/octet-stream"),
                "file_size": att.get("size", 0),
                "url": att.get("url"),
                "is_safe": False  # the relay only declares the file; core/attachment_scanner.py decides (control 21)
            })

        event = NormalizedInboundEvent(
            tenant_id=tenant_id,
            channel_type="EMAIL",
            provider_event_id=provider_event_id,
            sender_identifier=sender_email,
            sender_name=sender_name,
            content=content,
            event_type="MESSAGE",
            attachments=attachments,
            raw_payload={
                **payload,
                "spf_authenticated": is_authenticated
            },
            timestamp=datetime.now(timezone.utc)
        )
        return [event]

    def format_outbound_payload(self, recipient_identifier: str, content: str, attachments: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """
        Formats outbound email message payload.
        """
        return {
            "to": recipient_identifier,
            "subject": "Update from Sales AI Support",
            "body_text": content,
            "attachments": attachments or []
        }
