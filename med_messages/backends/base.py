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


class MessageBackend(Protocol):
    channel: str

    def send(self, *, message: OutgoingMessage) -> SendResult:
        """Send one message; called by the send job, in ``system_context``, never in a request."""
        ...
