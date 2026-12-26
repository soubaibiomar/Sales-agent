"""
Web Chat Channel Adapter.
Verifies signed session tokens and normalizes chat messages. Rate limits are enforced by the
routes in api/channels.py. (Baseline Controls 28, 59)
"""
import uuid
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone

from src.backend.core.webchat_tokens import TOKEN_HEADER, WebChatTokenError, verify_webchat_token
from src.backend.integrations.base import BaseChannelAdapter, NormalizedInboundEvent

class WebChatAdapter(BaseChannelAdapter):
    """Adapter for embedded website chat widget sessions."""

    def verify_webhook_signature(self, headers: Dict[str, str], raw_body: bytes, secret: str) -> bool:
        """
        Validates the signed session token. The signing secret itself is never a credential.
        """
        token = next((v for k, v in headers.items() if k.lower() == TOKEN_HEADER.lower()), None)
        try:
            verify_webchat_token(token, secret=secret)
        except WebChatTokenError:
            return False
        return True

    def parse_inbound_event(self, headers: Dict[str, str], payload: Dict[str, Any], tenant_id: str) -> List[NormalizedInboundEvent]:
        """
        Parses inbound message from website chat widget.
        """
        session_id = payload.get("session_id") or payload.get("visitor_id")
        if not session_id:
            session_id = f"guest_{uuid.uuid4()}"

        sender_name = payload.get("customer_name") or "Web Visitor"
        content = payload.get("message", "").strip()
        provider_event_id = payload.get("message_id") or f"web_{uuid.uuid4()}"

        raw_attachments = payload.get("attachments", [])
        attachments = []
        for att in raw_attachments:
            attachments.append({
                "file_name": att.get("file_name", "upload"),
                "mime_type": att.get("mime_type", "application/octet-stream"),
                "file_size": att.get("file_size", 0),
                "url": att.get("url"),
                "is_safe": False  # the visitor only declares a file; core/attachment_scanner.py decides (control 21)
            })

        event = NormalizedInboundEvent(
            tenant_id=tenant_id,
            channel_type="WEB_CHAT",
            provider_event_id=provider_event_id,
            sender_identifier=session_id,
            sender_name=sender_name,
            content=content,
            event_type="MESSAGE",
            attachments=attachments,
            raw_payload=payload,
            timestamp=datetime.now(timezone.utc)
        )
        return [event]

    def format_outbound_payload(self, recipient_identifier: str, content: str, attachments: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """
        Formats outbound message to be delivered to web chat websocket or polling queue.
        """
        return {
            "session_id": recipient_identifier,
            "message": content,
            "sender": "AGENT",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "attachments": attachments or []
        }
