"""WhatsApp by the Meta Cloud API (ADR 1), through the core's ``OutboundService``.

The clinic's number (``MessageCenter.whatsapp_phone_number_id``) and its system user token (the app
secret ``whatsapp_token``) come from its connection to Meta. A reminder goes as the approved template
of the message's template (``whatsapp_template``), in Portuguese, with the placeholders as variables.
The token, the phone and the response body never go to a log, an error or the message's row.
"""

from __future__ import annotations

import json
from typing import Any

from skeleton.service_api import Forbidden, InvalidInput, Unavailable

from .base import OutgoingMessage, SendResult

HOST = "graph.facebook.com"
# The Graph API version the app speaks; a new one is a change with its own test.
GRAPH_VERSION = "v23.0"
TOKEN_SECRET_NAME = "whatsapp_token"  # noqa: S105 - the name of the app secret, not its value
LANGUAGE = "pt_BR"

# Meta's error codes that are not the generic "provider_error".
_RATE_LIMITED = frozenset({4, 80007, 130429, 131048, 131056})
_INVALID_RECIPIENT = frozenset({131026, 131030, 131051})
_OUTSIDE_WINDOW = frozenset({131047})
_NOT_CONNECTED = frozenset({10, 190, 200})


def phone_e164(phone: str) -> str:
    """The patient's phone as Meta wants it (digits with the country code); Brazilian numbers get 55."""
    digits = "".join(character for character in phone if character.isdigit())
    if len(digits) in (10, 11):
        return f"55{digits}"
    return digits


def error_code(status: int, body: Any) -> str:
    """The code of a refused send, from the HTTP status and Meta's ``error.code``; never Meta's text."""
    code = None
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        code = body["error"].get("code")
    if status == 429 or code in _RATE_LIMITED:
        return "rate_limited"
    if code in _INVALID_RECIPIENT:
        return "invalid_recipient"
    if code in _OUTSIDE_WINDOW:
        return "outside_window"
    if isinstance(code, int) and 132000 <= code < 133000:
        return "template_rejected"
    if status in (401, 403) or code in _NOT_CONNECTED:
        return "not_connected"
    return "provider_error"


def _center() -> Any:
    from ..models import MessageCenter

    return MessageCenter.objects.order_by("created_at").first()


class WhatsAppCloudBackend:
    channel = "whatsapp"

    def send(self, *, message: OutgoingMessage) -> SendResult:
        import base64

        from skeleton.service_api.app_secrets import AppSecretService
        from skeleton.service_api.outbound import OutboundService

        center = _center()
        secret = AppSecretService().get(actor=None, name=TOKEN_SECRET_NAME)
        if center is None or not center.whatsapp_phone_number_id or secret is None:
            return SendResult(error="not_connected")
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": phone_e164(message.to),
            "type": "template",
            "template": {
                "name": message.template,
                "language": {"code": LANGUAGE},
                "components": [
                    {"type": "body", "parameters": [{"type": "text", "text": value} for value in message.variables]}
                ],
            },
        }
        try:
            response = OutboundService().request(
                actor=None,
                method="POST",
                url=f"https://{HOST}/{GRAPH_VERSION}/{center.whatsapp_phone_number_id}/messages",
                headers=(("Authorization", f"Bearer {secret.reveal()}"), ("Content-Type", "application/json")),
                body=json.dumps(payload),
            )
        except Unavailable:
            return SendResult(error="network_error")
        except (Forbidden, InvalidInput):
            return SendResult(error="provider_error")
        try:
            body = json.loads(base64.b64decode(response.body_base64 or b"") or b"{}")
        except ValueError:
            body = {}
        if 200 <= response.status < 300:
            messages = body.get("messages") if isinstance(body, dict) else None
            if isinstance(messages, list) and messages and isinstance(messages[0], dict) and messages[0].get("id"):
                return SendResult(provider_id=str(messages[0]["id"])[:120])
            return SendResult(error="provider_error")
        return SendResult(error=error_code(response.status, body))
