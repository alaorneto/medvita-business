"""The PSCs of the vault, each behind ``PscBackend`` (``docs/adr.md``, "Interface").

``backend_for(code)`` gives the backend of a PSC, or None for an unknown code. ``PROVIDERS`` is
what a professional may choose. The tests swap a backend with ``override(code, backend)``: the CI
never calls a real PSC.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from .base import ERRORS, TRANSIENT, Credentials, DiscoveredCertificate, HashToSign, PscBackend, PscError, Token

__all__ = [
    "ERRORS",
    "PROVIDERS",
    "TRANSIENT",
    "Credentials",
    "DiscoveredCertificate",
    "HashToSign",
    "PscBackend",
    "PscError",
    "Token",
    "backend_for",
    "override",
]

# The PSCs a professional may link, in the ADR's order of the ones this version has a backend for.
# VIDaaS, BirdID and NeoID come in when each PSC gives the platform its credential.
PROVIDERS = ("safeid",)

_overrides: dict[str, PscBackend] = {}


def backend_for(code: str) -> PscBackend | None:
    if code in _overrides:
        return _overrides[code]
    if code == "safeid":
        from .safeid import SafeIdBackend

        return SafeIdBackend()
    return None


@contextmanager
def override(code: str, backend: PscBackend) -> Iterator[PscBackend]:
    """Use ``backend`` for the PSC ``code`` inside the block (tests only)."""
    previous = _overrides.get(code)
    _overrides[code] = backend
    try:
        yield backend
    finally:
        if previous is None:
            _overrides.pop(code, None)
        else:
            _overrides[code] = previous
