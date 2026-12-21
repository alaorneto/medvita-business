"""The interface of a payment provider (ADR 1, "Interface de backend"): what the app asks and what it reads back.

A backend runs only in a job of the app (``system_context`` of the organization), so it reads the
clinic's credentials from the core's app secrets. Credentials, the provider's answer and the
payer's data never go to a log, an error, an event or a row: a refusal is a code of ``ERRORS``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

# The codes of a refused call; ``network_error`` and ``rate_limited`` are worth another attempt.
ERRORS = ("not_connected", "network_error", "rate_limited", "provider_error", "invalid_answer")
TRANSIENT = frozenset({"network_error", "rate_limited"})
# What the app does with the provider's payment: register it, reverse it, or wait.
PAID, RETURNED, WAITING = "paid", "returned", "waiting"
METHODS = ("pix", "credit_card", "debit_card")


@dataclass(frozen=True, slots=True)
class LinkRequest:
    """A payment page for one charge: ``reference`` is the link's ``sysid``, the provider's external reference."""

    reference: str
    title: str
    amount: int  # Centavos.
    methods: str  # "all", "pix" or "card" (PaymentLink.Methods).
    max_installments: int
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class LinkResult:
    provider_ref: str = ""
    url: str = ""
    error: str = ""


@dataclass(frozen=True, slots=True)
class ProviderPayment:
    """A payment as the provider confirms it when asked, never as the webhook's body says.

    ``outcome`` is ``PAID``, ``RETURNED`` (refunded, Pix returned by the MED, card chargeback) or
    ``WAITING`` (pending, rejected, cancelled). ``method`` is empty for a method the app does not
    register (boleto, provider balance). Amounts in centavos; ``fee`` is what the clinic pays.
    """

    provider_payment_id: str = ""
    reference: str = ""
    # The provider's id of the link the payment came from, when the payment does not carry the
    # reference itself (Asaas, #188).
    link_ref: str = ""
    outcome: str = WAITING
    returned_reason: str = ""  # "refunded" or "charged_back" when RETURNED.
    method: str = ""
    amount: int = 0
    fee: int = 0
    installments: int = 1
    authorization_code: str = ""
    paid_at: datetime | None = None
    error: str = ""


# What the app does with a terminal's order (#115), besides PAID, RETURNED and WAITING.
FAILED, CANCELLED, EXPIRED = "failed", "cancelled", "expired"


@dataclass(frozen=True, slots=True)
class TerminalRequest:
    """A charge on a terminal: ``reference`` is the terminal charge's ``sysid`` (external reference and key)."""

    reference: str
    terminal_id: str
    amount: int  # Centavos.
    card_type: str  # "any", "debit_card" or "credit_card" (TerminalCharge.CardType).
    installments: int
    description: str


@dataclass(frozen=True, slots=True)
class OrderResult:
    order_id: str = ""
    error: str = ""
    # Cancelling: True when the provider cancelled at once; False when the terminal still has to confirm.
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class ProviderOrder:
    """A terminal's order as the provider confirms it when asked.

    ``outcome`` is ``PAID``, ``RETURNED``, ``FAILED``, ``CANCELLED``, ``EXPIRED`` or ``WAITING`` (created,
    at the terminal, waiting for an action). ``method`` is empty for a method the cash desk does not
    register here (QR, voucher). ``nsu`` is the acquirer's reference the provider gives, kept as the
    payment's authorization code. ``detail`` is the provider's status code, for the reason.
    """

    order_id: str = ""
    reference: str = ""
    outcome: str = WAITING
    detail: str = ""
    method: str = ""
    amount: int = 0
    installments: int = 1
    payment_id: str = ""
    nsu: str = ""
    paid_at: datetime | None = None
    error: str = ""


class PaymentBackend(Protocol):
    provider: str

    def create_link(self, *, request: LinkRequest) -> LinkResult:
        """Create the provider's payment page; idempotent by ``request.reference``."""

    def fetch(self, *, provider_payment_id: str) -> ProviderPayment:
        """Ask the provider for one payment of the clinic's account: the only source of what is registered."""

    def verifier(self) -> Any:
        """The core's inbound webhook verifier of the provider's notices (``verify`` and ``challenge``)."""

    def notice_payment_id(self, payload: Any) -> str:
        """The provider's payment id a verified notice is about, or "" for a notice of anything else."""

    def create_order(self, *, request: TerminalRequest) -> OrderResult:
        """Send a charge to the terminal (#115); idempotent by ``request.reference``."""

    def cancel_order(self, *, order_id: str, reference: str) -> OrderResult:
        """Ask the provider to cancel an order still at the terminal."""

    def fetch_order(self, *, order_id: str) -> ProviderOrder:
        """Ask the provider for one order of the clinic's account: the only source of what is registered."""

    def notice_order_id(self, payload: Any) -> str:
        """The provider's order id a verified notice is about, or "" for a notice of anything else."""
