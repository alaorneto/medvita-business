"""The operator's TISS webservice behind ``TissBackend`` (ADR 6); the tests swap it with ``override(backend)``.

The CI never calls an operator: the app's tests use a double, and the SOAP client of ``soap.py`` is
tested against the core's ``outbound_double``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from .base import Answer, TissBackend

__all__ = ["Answer", "TissBackend", "backend", "override"]

_override: list[TissBackend] = []


def backend() -> TissBackend:
    if _override:
        return _override[-1]
    from .soap import SoapBackend

    return SoapBackend()


@contextmanager
def override(replacement: TissBackend) -> Iterator[TissBackend]:
    """Swap the operator's webservice for a test."""
    _override.append(replacement)
    try:
        yield replacement
    finally:
        _override.remove(replacement)
