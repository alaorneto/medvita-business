"""The video provider behind ``VideoBackend`` (ADR 1, "Interface de backend").

``backend()`` is the platform's Jitsi Meet; the tests swap it with ``override(backend)``: the CI never
calls a real provider (a Jitsi address is only built, never opened).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from .base import PATIENT, PROFESSIONAL, Participant, ProviderSettings, VideoBackend

__all__ = ["PATIENT", "PROFESSIONAL", "Participant", "ProviderSettings", "VideoBackend", "backend", "override"]

_override: list[VideoBackend] = []


def backend() -> VideoBackend:
    if _override:
        return _override[-1]
    from .jitsi import JitsiBackend

    return JitsiBackend()


@contextmanager
def override(found: VideoBackend) -> Iterator[VideoBackend]:
    """Use ``found`` inside the block (tests only)."""
    _override.append(found)
    try:
        yield found
    finally:
        _override.pop()
