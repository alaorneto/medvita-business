"""The contract between the send job and a provider (ADR 1): what goes and what comes back."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

# The errors of a send, as codes: never the provider's text, which may echo the phone or the message.
ERRORS = frozenset(
    {
        "rate_limited",
        "invalid_recipient",
        "template_rejected",
        "outside_window",
        "provider_error",
        "network_error",
        "not_connected",
    }
)


@dataclass(frozen=True, slots=True)
class OutgoingMessage:
    """One message to one patient: the ``sysid`` is the idempotency key.

    ``variables`` are the values of the template's placeholders, in order, for the provider's
    template (WhatsApp); ``text`` is the template filled in (e-mail). Never a kind of appointment,
    a procedure or a diagnosis.
    """

    message_id: UUID
    channel: str
    to: str
    template: str
    variables: tuple[str, ...]
    text: str
    subject: str
    category: str = "utility"


@dataclass(frozen=True, slots=True)
class SendResult:
    """What the provider said: its id of the message, or the error as a code of ``ERRORS``."""

    provider_id: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error


# What a provider says of a message after the send (#92), from the least to the most advanced.
DELIVERY_STATUSES = ("sent", "delivered", "read")


@dataclass(frozen=True, slots=True)
class ProviderEvent:
    """One status of a sent message from the provider's webhook: its id, the status, when, and the error code.

    ``status`` is one of ``DELIVERY_STATUSES`` or ``failed``; ``error`` is a code of ``ERRORS`` for a
    failure, never the provider's text.
    """

    provider_id: str
    status: str
    at: datetime
    error: str = ""


@dataclass(frozen=True, slots=True)
class InboundMessage:
    """One message the patient sent to the clinic's number (#125), from the provider's webhook.

    ``phone`` is the sender's number (digits with the country code) and ``name`` the profile name
    they set. ``kind`` is ``text``, ``media`` (with ``media_type``) or ``choice`` (a list row or a
    button the app sent, by its id in ``choice``; ``text`` is its title). ``media_id`` is the
    provider's id of a file the patient sent (#211), the only thing kept to download it later.
    """

    provider_id: str
    phone: str
    name: str
    at: datetime
    kind: str
    text: str = ""
    media_type: str = ""
    choice: str = ""
    media_id: str = ""


# Why a file the patient sent did not come (#211), as codes: never the provider's text.
MEDIA_ERRORS = frozenset({"too_large", "not_connected", "provider_error"})


@dataclass(frozen=True, slots=True)
class MediaFile:
    """A file the patient sent, downloaded from the provider (#211): the bytes and the type it declares.

    ``error`` is a code of ``MEDIA_ERRORS`` when the file did not come (never tried again); a
    network failure is raised as ``Unavailable``, so the job tries again.
    """

    content: bytes = b""
    mime_type: str = ""
    error: str = ""

    def __repr__(self) -> str:
        return f"MediaFile(size={len(self.content)}, mime_type={self.mime_type!r}, error={self.error!r})"


@dataclass(frozen=True, slots=True)
class SessionMessage:
    """A free message inside the 24-hour window (#126, #127): a text, with buttons or a list.

    ``buttons`` (at most 3) are ``(id, title)``; ``rows`` (at most 10) are ``(id, title,
    description)``, opened by ``list_label``. The ``message_id`` is the idempotency key.
    """

    message_id: UUID
    to: str
    text: str
    buttons: tuple[tuple[str, str], ...] = ()
    rows: tuple[tuple[str, str, str], ...] = ()
    list_label: str = ""


class MessageBackend(Protocol):
    channel: str

    def send(self, *, message: OutgoingMessage) -> SendResult:
        """Send one message; called by the send job, in ``system_context``, never in a request."""
        ...

    def send_session(self, *, message: SessionMessage) -> SendResult:
        """Send a free message inside the window (WhatsApp only); called by the inbox's send job."""
        ...

    def fetch_media(self, *, media_id: str, max_bytes: int) -> MediaFile:
        """Download a file the patient sent, up to ``max_bytes`` (WhatsApp only); called by the media job."""
        ...
