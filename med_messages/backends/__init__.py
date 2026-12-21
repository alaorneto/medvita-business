"""The providers of the messages, each behind ``MessageBackend`` (ADR 1, "Interface de backend").

``backend_for(channel)`` gives the backend of a channel, or None when the channel has no automatic
send (``phone``, and ``sms`` until its issue). The tests swap a channel's backend with
``override(channel, backend)``: the CI never calls a real provider.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from .base import (
    DELIVERY_STATUSES,
    ERRORS,
    MEDIA_ERRORS,
    InboundMessage,
    MediaFile,
    MessageBackend,
    OutgoingMessage,
    ProviderEvent,
    SendResult,
    SessionMessage,
)

__all__ = [
    "DELIVERY_STATUSES",
    "ERRORS",
    "MEDIA_ERRORS",
    "InboundMessage",
    "MediaFile",
    "MessageBackend",
    "OutgoingMessage",
    "ProviderEvent",
    "SendResult",
    "SessionMessage",
    "backend_for",
    "override",
]

_overrides: dict[str, MessageBackend] = {}


def backend_for(channel: str) -> MessageBackend | None:
    if channel in _overrides:
        return _overrides[channel]
    if channel == "whatsapp":
        from .whatsapp import WhatsAppCloudBackend

        return WhatsAppCloudBackend()
    if channel == "email":
        from .email import EmailBackend

        return EmailBackend()
    return None


@contextmanager
def override(channel: str, backend: MessageBackend) -> Iterator[MessageBackend]:
    """Use ``backend`` for ``channel`` inside the block (tests only)."""
    previous = _overrides.get(channel)
    _overrides[channel] = backend
    try:
        yield backend
    finally:
        if previous is None:
            _overrides.pop(channel, None)
        else:
            _overrides[channel] = previous
