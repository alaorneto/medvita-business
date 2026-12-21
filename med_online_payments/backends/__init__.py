"""The payment providers, each behind ``PaymentBackend`` (ADR 1, "Interface de backend").

``backend_for(provider)`` gives the backend of the account's provider. Mercado Pago is the first;
the tests run its backend against the core's ``outbound_double``, so the CI never calls a real
provider, or swap it with ``override(provider, backend)``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from .base import (
    CANCELLED,
    ERRORS,
    EXPIRED,
    FAILED,
    METHODS,
    PAID,
    RETURNED,
    TRANSIENT,
    WAITING,
    LinkRequest,
    LinkResult,
    OrderResult,
    PaymentBackend,
    ProviderOrder,
    ProviderPayment,
    TerminalRequest,
)

__all__ = [
    "CANCELLED",
    "ERRORS",
    "EXPIRED",
    "FAILED",
    "METHODS",
    "PAID",
    "RETURNED",
    "TRANSIENT",
    "WAITING",
    "LinkRequest",
    "LinkResult",
    "OrderResult",
    "PaymentBackend",
    "ProviderOrder",
    "ProviderPayment",
    "TerminalRequest",
    "backend_for",
    "override",
]

_overrides: dict[str, PaymentBackend] = {}


def backend_for(provider: str) -> PaymentBackend:
    if provider in _overrides:
        return _overrides[provider]
    if provider == "mercadopago":
        from .mercadopago import MercadoPagoBackend

        return MercadoPagoBackend()
    if provider == "asaas":
        from .asaas import AsaasBackend

        return AsaasBackend()
    raise LookupError(provider)


@contextmanager
def override(provider: str, backend: PaymentBackend) -> Iterator[PaymentBackend]:
    """Swap a provider's backend for a test."""
    previous = _overrides.get(provider)
    _overrides[provider] = backend
    try:
        yield backend
    finally:
        if previous is None:
            _overrides.pop(provider, None)
        else:
            _overrides[provider] = previous
