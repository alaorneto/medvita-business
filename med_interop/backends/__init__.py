"""The RNDS behind ``RndsBackend`` (ADR 1); the tests swap it with ``override(backend)``.

The CI never calls the RNDS: the app's tests use a double, and the HTTP client of ``rnds.py`` is
tested against the core's ``outbound_double``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from .base import (
    DUPLICATE,
    DUPLICATE_CODE,
    EXPIRED_CODE,
    REFUSED,
    SENT,
    UNAUTHORIZED,
    Answer,
    RndsBackend,
    TokenRefused,
)

__all__ = [
    "DUPLICATE",
    "DUPLICATE_CODE",
    "EXPIRED_CODE",
    "REFUSED",
    "SENT",
    "UNAUTHORIZED",
    "Answer",
    "RndsBackend",
    "TokenRefused",
    "backend",
    "override",
]

_override: list[RndsBackend] = []


def backend() -> RndsBackend:
    if _override:
        return _override[-1]
    from .rnds import HttpBackend

    return HttpBackend()


@contextmanager
def override(replacement: RndsBackend) -> Iterator[RndsBackend]:
    """Swap the RNDS for a test."""
    _override.append(replacement)
    try:
        yield replacement
    finally:
        _override.remove(replacement)
