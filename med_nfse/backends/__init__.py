"""The national issuer behind ``NfseBackend`` (ADR 1); the tests swap it with ``override(backend)``.

The CI never calls the issuer: the app's tests use a double, and the HTTP client of
``national.py`` is tested against the core's ``outbound_double``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from .base import (
    DUPLICATE,
    DUPLICATE_CODE,
    ISSUED,
    NOT_ADHERED_CODE,
    REGISTERED,
    REJECTED,
    EventResult,
    NfseBackend,
    Submission,
)

__all__ = [
    "DUPLICATE",
    "DUPLICATE_CODE",
    "ISSUED",
    "NOT_ADHERED_CODE",
    "REGISTERED",
    "REJECTED",
    "EventResult",
    "NfseBackend",
    "Submission",
    "backend",
    "override",
]

_override: list[NfseBackend] = []


def backend() -> NfseBackend:
    if _override:
        return _override[-1]
    from .national import NationalBackend

    return NationalBackend()


@contextmanager
def override(replacement: NfseBackend) -> Iterator[NfseBackend]:
    """Swap the issuer for a test."""
    _override.append(replacement)
    try:
        yield replacement
    finally:
        _override.remove(replacement)
