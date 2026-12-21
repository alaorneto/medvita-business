"""The charge on a Mercado Pago Point terminal (#115): send it, cancel it, and register what the provider confirms.

The reception sends the balance of a charge to one of the clinic's terminals; a job creates the
provider's order (``backend.create_order``) and the terminal shows it to the patient. Every change
of the order comes by the same signed webhook of the account, as a notice of the ``order`` topic:
the notice job asks the provider for the order (``backend.fetch_order``) and acts on that answer
alone, as for a link. Paid, the payment is registered on the charge through
``FinanceService.register_online_payment`` with the order's id as the key, so nothing is registered
twice; refunded, it is reversed. A refused card, nobody paying in 15 minutes or a cancellation
closes the terminal charge with the provider's code. A transient failure raises, and the core
tries the job again.
"""

from __future__ import annotations

import uuid
from typing import Any

from django.db import transaction

from .backends import CANCELLED, EXPIRED, FAILED, PAID, RETURNED, TRANSIENT, ProviderOrder, TerminalRequest, backend_for
from .models import PaymentAccount, TerminalCharge

APP_LABEL = "med_online_payments"
ORDER_JOB = "med_online_payments.terminal_order"
CANCEL_JOB = "med_online_payments.terminal_cancel"
LIVE = (TerminalCharge.Status.PENDING, TerminalCharge.Status.AT_TERMINAL, TerminalCharge.Status.CANCELLING)
CLOSED_BY = {
    FAILED: TerminalCharge.Status.FAILED,
    CANCELLED: TerminalCharge.Status.CANCELLED,
    EXPIRED: TerminalCharge.Status.EXPIRED,
}
RETURN_REASON = "Devolvido ao paciente no Mercado Pago (maquininha)"


class ProviderUnavailable(Exception):  # noqa: N818 - a retry signal for the job runner, never shown
    """The provider did not answer (network, rate limit): the core runs the job again."""


def order_job(*, terminal_charge_id: Any) -> None:
    """Create the provider's order of a pending terminal charge; a refusal leaves it failed with the code."""
    row = TerminalCharge.objects.select_related("account").filter(pk=terminal_charge_id).first()
    if row is None or row.status != TerminalCharge.Status.PENDING:
        return
    result = backend_for(row.account.provider).create_order(
        request=TerminalRequest(
            reference=str(row.pk),
            terminal_id=row.terminal_id,
            amount=row.amount,
            card_type=row.card_type,
            installments=row.installments,
            description=f"Conta {row.charge_id.hex[:8]}",
        )
    )
    if result.error in TRANSIENT:
        raise ProviderUnavailable(result.error)
    with transaction.atomic():
        row = TerminalCharge.objects.select_for_update().get(pk=row.pk)
        if row.status != TerminalCharge.Status.PENDING:
            return  # Cancelled here before the order existed.
        if result.error:
            row.status, row.reason = TerminalCharge.Status.FAILED, result.error[:40]
        else:
            row.status, row.provider_order_id = TerminalCharge.Status.AT_TERMINAL, result.order_id
        row.save(update_fields={"status", "reason", "provider_order_id"})


def cancel_job(*, terminal_charge_id: Any) -> None:
    """Ask the provider to cancel the order; cancelled at once, or when the terminal's notice confirms it."""
    row = TerminalCharge.objects.select_related("account").filter(pk=terminal_charge_id).first()
    if row is None or row.status != TerminalCharge.Status.CANCELLING or not row.provider_order_id:
        return
    result = backend_for(row.account.provider).cancel_order(order_id=row.provider_order_id, reference=str(row.pk))
    if result.error in TRANSIENT:
        raise ProviderUnavailable(result.error)
    with transaction.atomic():
        row = TerminalCharge.objects.select_for_update().get(pk=row.pk)
        if row.status != TerminalCharge.Status.CANCELLING:
            return  # The notice of the order came first.
        if result.error:
            # The terminal already has it (paying, or a model that cancels only on the device): the
            # order's notice says how it ends.
            row.status, row.reason = TerminalCharge.Status.AT_TERMINAL, result.error[:40]
        elif result.cancelled:
            row.status, row.reason = TerminalCharge.Status.CANCELLED, "canceled_by_api"
        else:
            return  # Asynchronous: the terminal confirms by the order's notice.
        row.save(update_fields={"status", "reason"})


def handle_order(account: PaymentAccount, order_id: str) -> str:
    """Ask the provider for the order and apply it; returns what happened, as a code."""
    found = backend_for(account.provider).fetch_order(order_id=order_id)
    if found.error in TRANSIENT:
        raise ProviderUnavailable(found.error)
    if found.error:
        return found.error
    return apply(found)


def apply(found: ProviderOrder) -> str:
    """Register, reverse or close the terminal charge of an order; the provider's answer is the only source."""
    try:
        reference = uuid.UUID(found.reference)
    except ValueError:
        return "unknown_reference"
    with transaction.atomic():
        row = TerminalCharge.objects.select_for_update().select_related("account").filter(pk=reference).first()
        if row is None:
            return "unknown_reference"
        if row.provider_order_id and row.provider_order_id != found.order_id:
            return "other_order"
        row.provider_order_id = found.order_id
        if found.outcome == PAID:
            return _register(row, found)
        if found.outcome == RETURNED:
            return _reverse(row, found)
        if found.outcome in CLOSED_BY:
            if row.status in (TerminalCharge.Status.PAID, TerminalCharge.Status.RETURNED):
                return "already_closed"
            row.status, row.reason = CLOSED_BY[found.outcome], found.detail
            row.save(update_fields={"status", "reason", "provider_order_id"})
            return row.status
        if row.status == TerminalCharge.Status.PENDING:
            row.status = TerminalCharge.Status.AT_TERMINAL
            row.save(update_fields={"status", "provider_order_id"})
        return "waiting"


def _register(row: TerminalCharge, found: ProviderOrder) -> str:
    from applications.med_finance.service_api import FinanceService
    from skeleton.service_api import Conflict, InvalidInput

    if row.payment_id is not None:
        return "already_registered"
    row.provider_payment_id, row.paid_at = found.payment_id, found.paid_at
    row.status, row.reason = TerminalCharge.Status.PAID, ""
    if not found.method:
        row.reason = "method_not_supported"
    elif found.amount != row.amount:
        row.reason = "amount_mismatch"
    else:
        try:
            with transaction.atomic():
                payment = FinanceService().register_online_payment(
                    actor=None,
                    origin=APP_LABEL,
                    charge_id=row.charge_id,
                    method=found.method,
                    amount=found.amount,
                    paid_at=found.paid_at,
                    idempotency_key=f"{row.account.provider}:order:{found.order_id}",
                    installments=found.installments if found.method == "credit_card" else 1,
                    authorization_code=found.nsu,
                )
        except Conflict as error:
            row.reason = "charge_not_open" if error.code == "not_open" else error.code[:40]
        except InvalidInput as error:
            row.reason = "above_balance" if "amount" in error.errors else "refused"
        else:
            row.payment_id = payment.sysid
    row.save(update_fields={"provider_order_id", "provider_payment_id", "paid_at", "status", "reason", "payment"})
    return "registered" if row.payment_id else row.reason


def _reverse(row: TerminalCharge, found: ProviderOrder) -> str:
    from applications.med_finance.service_api import FinanceService

    if row.status == TerminalCharge.Status.RETURNED:
        return "already_returned"
    if row.payment_id is not None:
        with transaction.atomic():
            FinanceService().reverse_online_payment(
                actor=None, origin=APP_LABEL, payment_id=row.payment_id, reason=RETURN_REASON
            )
    row.status, row.reason = TerminalCharge.Status.RETURNED, "refunded"
    row.save(update_fields={"provider_order_id", "status", "reason"})
    return "returned"
