"""WhatsApp by the Meta Cloud API (ADR 1), through the core's ``OutboundService``.

The clinic's number (``MessageCenter.whatsapp_phone_number_id``) and its system user token (the app
secret ``whatsapp_token``) come from its connection to Meta. A reminder goes as the approved template
of the message's template (``whatsapp_template``), in Portuguese, with the placeholders as variables.
The token, the phone and the response body never go to a log, an error or the message's row.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from skeleton.service_api import Forbidden, InvalidInput, Unavailable

from .base import InboundMessage, MediaFile, OutgoingMessage, ProviderEvent, SendResult, SessionMessage

HOST = "graph.facebook.com"
# Where Meta serves the file of a media id (#211): the URL it answers must be on this host, and
# it is also in the manifest's ``runtime.outbound_hosts``. The token goes to no other host.
MEDIA_HOSTS = frozenset({"lookaside.fbsbx.com"})
# Meta's media ids are digits; anything else never goes into a URL.
_MEDIA_ID = re.compile(r"[0-9A-Za-z_-]{1,120}\Z")
# The JSON that describes a media id is small.
_MEDIA_INFO_BYTES = 64 * 1024
# The Graph API version the app speaks; a new one is a change with its own test.
GRAPH_VERSION = "v23.0"
TOKEN_SECRET_NAME = "whatsapp_token"  # noqa: S105 - the name of the app secret, not its value
# The platform's secrets of the instance (#92, skeleton#1208): Meta's app secret signs every webhook
# call, and the verify token answers the GET that confirms the webhook's address. One value for all
# the organizations, written by the platform operator, never by a clinic.
APP_SECRET_NAME = "whatsapp_app_secret"  # noqa: S105 - the name of the app secret, not its value
VERIFY_TOKEN_NAME = "whatsapp_verify_token"  # noqa: S105 - the name of the app secret, not its value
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


# The header of Meta's webhook calls: ``sha256=<hex>``, the HMAC-SHA256 of the raw body with the app secret.
SIGNATURE_HEADER = "X-Hub-Signature-256"
_EVENT_STATUSES = frozenset({"sent", "delivered", "read", "failed"})


def signature_ok(body: bytes, header: str, secret: str) -> bool:
    """Whether ``header`` is Meta's signature of ``body`` with the app secret, compared in constant time."""
    if not secret or not isinstance(header, str) or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256=").strip().lower())


def _changes(payload: Any) -> list[dict[str, Any]]:
    """The ``value`` of each ``messages`` change of a webhook payload; anything malformed is skipped."""
    values: list[dict[str, Any]] = []
    if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
        return values
    for entry in payload.get("entry") or ():
        if not isinstance(entry, dict):
            continue
        for change in entry.get("changes") or ():
            if isinstance(change, dict) and change.get("field") == "messages" and isinstance(change.get("value"), dict):
                values.append(change["value"])
    return values


def phone_number_ids(payload: Any) -> frozenset[str]:
    """The clinic numbers (``metadata.phone_number_id``) a webhook payload speaks of."""
    found = set()
    for value in _changes(payload):
        metadata = value.get("metadata")
        if isinstance(metadata, dict) and metadata.get("phone_number_id"):
            found.add(str(metadata["phone_number_id"]))
    return frozenset(found)


def parse_statuses(payload: Any) -> tuple[ProviderEvent, ...]:
    """The statuses of sent messages in a webhook payload (sent, delivered, read, failed), in any order.

    Meta sends them in batches, out of order and again on retries; the caller keeps the most
    advanced. A failure carries the code of ``error_code``, never Meta's text; a status without an
    id, a known status or a valid timestamp is skipped.
    """
    events = []
    for value in _changes(payload):
        for status in value.get("statuses") or ():
            if not isinstance(status, dict) or status.get("status") not in _EVENT_STATUSES:
                continue
            provider_id = str(status.get("id") or "")[:120]
            try:
                at = datetime.fromtimestamp(int(status.get("timestamp")), tz=UTC)
            except (TypeError, ValueError, OverflowError, OSError):
                continue
            if not provider_id:
                continue
            error = ""
            if status["status"] == "failed":
                errors = status.get("errors")
                code = (
                    errors[0].get("code")
                    if isinstance(errors, list) and errors and isinstance(errors[0], dict)
                    else None
                )
                error = error_code(0, {"error": {"code": code}})
            events.append(ProviderEvent(provider_id=provider_id, status=status["status"], at=at, error=error))
    return tuple(events)


# What the patient may send, by Meta's ``type``. The files (#211) carry Meta's media id, which the
# media job downloads; a location or a contact card is recorded by its kind only.
_MEDIA = {"image", "audio", "video", "document", "sticker", "location", "contacts"}
_FILES = {"image", "audio", "video", "document", "sticker"}
_CAPTIONED = {"image", "video", "document"}


def media_id_of(body: Any) -> str:
    """Meta's id of the file of a media message, or "" when it has none or it is not a plain id."""
    value = str(body.get("id") or "") if isinstance(body, dict) else ""
    return value if _MEDIA_ID.match(value) else ""


def _sender_names(value: dict[str, Any]) -> dict[str, str]:
    names = {}
    for contact in value.get("contacts") or ():
        if isinstance(contact, dict) and isinstance(contact.get("profile"), dict):
            names[str(contact.get("wa_id") or "")] = str(contact["profile"].get("name") or "")[:120]
    return names


def parse_messages(payload: Any) -> tuple[InboundMessage, ...]:
    """The messages the patients sent in a webhook payload (#125), in the order Meta gives them.

    A text, a media (by its kind, with its caption and, for a file, Meta's media id, #211), or a
    choice of a list or a button the app sent. A reaction, a message without an id, a sender or
    a valid timestamp is skipped; the text is cut at 4096 characters, the limit of WhatsApp.
    """
    found = []
    for value in _changes(payload):
        names = _sender_names(value)
        for item in value.get("messages") or ():
            if not isinstance(item, dict):
                continue
            provider_id = str(item.get("id") or "")[:120]
            phone = "".join(character for character in str(item.get("from") or "") if character.isdigit())[:20]
            kind = item.get("type")
            try:
                at = datetime.fromtimestamp(int(item.get("timestamp")), tz=UTC)
            except (TypeError, ValueError, OverflowError, OSError):
                continue
            if not provider_id or not phone or kind == "reaction":
                continue
            base = {"provider_id": provider_id, "phone": phone, "name": names.get(phone, ""), "at": at}
            body = item.get(kind) if isinstance(item.get(kind), dict) else {}
            if kind == "text":
                found.append(InboundMessage(kind="text", text=str(body.get("body") or "")[:4096], **base))
            elif kind == "interactive":
                reply = body.get("button_reply") or body.get("list_reply") or {}
                if not isinstance(reply, dict):
                    reply = {}
                found.append(
                    InboundMessage(
                        kind="choice",
                        text=str(reply.get("title") or "")[:4096],
                        choice=str(reply.get("id") or "")[:40],
                        **base,
                    )
                )
            elif kind == "button":
                found.append(
                    InboundMessage(
                        kind="choice",
                        text=str(body.get("text") or "")[:4096],
                        choice=str(body.get("payload") or "")[:40],
                        **base,
                    )
                )
            elif kind in _MEDIA:
                caption = str(body.get("caption") or "")[:4096] if kind in _CAPTIONED else ""
                media_id = media_id_of(body) if kind in _FILES else ""
                found.append(InboundMessage(kind="media", text=caption, media_type=kind, media_id=media_id, **base))
            else:
                found.append(InboundMessage(kind="media", media_type="other", **base))
    return tuple(found)


def session_payload(message: SessionMessage) -> dict[str, Any]:
    """The Cloud API body of a free message: a text, buttons (at most 3) or a list (at most 10 rows)."""
    to = phone_e164(message.to)
    base = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to}
    if message.buttons:
        buttons = [
            {"type": "reply", "reply": {"id": key[:256], "title": title[:20]}} for key, title in message.buttons[:3]
        ]
        return {
            **base,
            "type": "interactive",
            "interactive": {"type": "button", "body": {"text": message.text[:1024]}, "action": {"buttons": buttons}},
        }
    if message.rows:
        rows = [
            {"id": key[:200], "title": title[:24], **({"description": text[:72]} if text else {})}
            for key, title, text in message.rows[:10]
        ]
        return {
            **base,
            "type": "interactive",
            "interactive": {
                "type": "list",
                "body": {"text": message.text[:1024]},
                "action": {"button": (message.list_label or "Ver opções")[:20], "sections": [{"rows": rows}]},
            },
        }
    return {**base, "type": "text", "text": {"preview_url": False, "body": message.text[:4096]}}


def _center() -> Any:
    from ..models import MessageCenter

    return MessageCenter.objects.order_by("created_at").first()


def _instance_secret(name: str) -> str:
    from skeleton.service_api.app_secrets import AppSecretService

    secret = AppSecretService().get(actor=None, name=name)
    return secret.reveal() if secret is not None else ""


class WebhookVerifier:
    """The verifier of Meta's webhook (#92), called by the core in ``system_context`` of the organization.

    A call is accepted only with ``X-Hub-Signature-256`` of the raw body by the platform's app secret,
    a JSON body and, when it names clinic numbers, only the organization's own. Meta has no id per
    call, so the event id is the SHA-256 of the body: a retry of the same batch is a duplicate the
    core answers without a new job. Nothing of the body, the headers or the secrets is logged.
    """

    def verify(self, request: Any) -> Any:
        from skeleton.service_api.inbound_webhooks import InboundEvent, InboundRejected

        secret = _instance_secret(APP_SECRET_NAME)
        if not secret:
            raise InboundRejected("not_configured")
        if not signature_ok(request.body, request.header(SIGNATURE_HEADER), secret):
            raise InboundRejected("invalid_signature")
        try:
            payload = request.json()
        except ValueError:
            raise InboundRejected("invalid_body") from None
        if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
            raise InboundRejected("invalid_body")
        center = _center()
        number = center.whatsapp_phone_number_id if center is not None else ""
        if not number or phone_number_ids(payload) - {number}:
            raise InboundRejected("other_number")
        return InboundEvent(event_id=hashlib.sha256(request.body).hexdigest(), event_type="statuses")

    def challenge(self, request: Any) -> str | None:
        """Meta's GET when the address is saved: ``hub.challenge`` back only with the right verify token."""
        if request.query.get("hub.mode") != "subscribe":
            return None
        token = _instance_secret(VERIFY_TOKEN_NAME)
        given = request.query.get("hub.verify_token", "")
        if not token or not hmac.compare_digest(given.encode("utf-8"), token.encode("utf-8")):
            return None
        return request.query.get("hub.challenge", "")[:200] or None


class WhatsAppCloudBackend:
    channel = "whatsapp"

    def send_session(self, *, message: SessionMessage) -> SendResult:
        """A free message inside the 24-hour window (#126): Meta refuses it outside, as ``outside_window``."""
        return self._post(session_payload(message))

    def send(self, *, message: OutgoingMessage) -> SendResult:
        template: dict[str, Any] = {"name": message.template, "language": {"code": LANGUAGE}}
        if message.variables:
            # A template without variables (the inbox's reopening, #126) goes without components.
            template["components"] = [
                {"type": "body", "parameters": [{"type": "text", "text": value} for value in message.variables]}
            ]
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": phone_e164(message.to),
            "type": "template",
            "template": template,
        }
        return self._post(payload)

    def fetch_media(self, *, media_id: str, max_bytes: int) -> MediaFile:
        """A file the patient sent (#211): Meta's description of the media id, then the file itself.

        Both requests carry the clinic's token, and the file's only to Meta's media host. A file
        Meta says is larger than ``max_bytes``, or that comes cut at it, is ``too_large``; a refusal
        of Meta is a code. A network failure, a 429 or a 5xx is ``Unavailable``: the job tries again.
        """
        from skeleton.service_api.app_secrets import AppSecretService

        secret = AppSecretService().get(actor=None, name=TOKEN_SECRET_NAME)
        if secret is None:
            return MediaFile(error="not_connected")
        if not _MEDIA_ID.match(media_id or ""):
            return MediaFile(error="provider_error")
        headers = (("Authorization", f"Bearer {secret.reveal()}"),)
        described = self._get(f"https://{HOST}/{GRAPH_VERSION}/{media_id}", headers, _MEDIA_INFO_BYTES)
        if isinstance(described, MediaFile):
            return described
        try:
            body = described.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return MediaFile(error="provider_error")
        url = str(body.get("url") or "")
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in MEDIA_HOSTS or parts.port or parts.username:
            return MediaFile(error="provider_error")
        size = body.get("file_size")
        if isinstance(size, int | str) and str(size).isdigit() and int(size) > max_bytes:
            return MediaFile(error="too_large")
        downloaded = self._get(url, headers, max_bytes)
        if isinstance(downloaded, MediaFile):
            return downloaded
        if downloaded.truncated:
            return MediaFile(error="too_large")
        return MediaFile(content=downloaded.content(), mime_type=str(body.get("mime_type") or "")[:100])

    def _get(self, url: str, headers: tuple[tuple[str, str], ...], limit: int) -> Any:
        """A GET to Meta: the response when it is a 2xx, or the ``MediaFile`` of the refusal."""
        from skeleton.service_api.outbound import OutboundService

        try:
            response = OutboundService().request(
                actor=None, method="GET", url=url, headers=headers, max_response_bytes=limit
            )
        except (Forbidden, InvalidInput):
            return MediaFile(error="provider_error")
        if response.status == 429 or response.status >= 500:
            raise Unavailable(code="provider_unavailable")
        if response.status in (401, 403):
            return MediaFile(error="not_connected")
        if not 200 <= response.status < 300:
            return MediaFile(error="provider_error")
        return response

    def _post(self, payload: dict[str, Any]) -> SendResult:
        import base64

        from skeleton.service_api.app_secrets import AppSecretService
        from skeleton.service_api.outbound import OutboundService

        center = _center()
        secret = AppSecretService().get(actor=None, name=TOKEN_SECRET_NAME)
        if center is None or not center.whatsapp_phone_number_id or secret is None:
            return SendResult(error="not_connected")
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
