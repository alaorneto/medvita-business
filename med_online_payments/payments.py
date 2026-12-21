"""The app's jobs: create the provider's page of a link, and register what the provider confirms (ADR 1, "Recebimento").

Both run in ``system_context`` of the organization. A notice of the provider only says which
payment changed: the job asks the provider for it (``backend.fetch``) and acts on that answer alone.
A paid payment is registered on its charge through ``FinanceService.register_online_payment``, with
the provider's payment id as the key, so a repeated, late or out-of-order notice registers nothing
twice; a returned one (refund, MED, chargeback) is reversed through ``reverse_online_payment``. A
transient failure of the provider raises, and the core tries the job again.
"""

from __future__ import annotations

from typing import Any

from django.db import transaction

from .backends import PAID, RETURNED, TRANSIENT, LinkRequest, ProviderPayment, backend_for
from .models import PaymentAccount, PaymentLink

APP_LABEL = "med_online_payments"
LINK_JOB = "med_online_payments.create_link"
NOTICE_JOB = "med_online_payments.mercadopago_notice"
WEBHOOK_CODE = "mercadopago"
RETURN_REASONS = {
    "refunded": "Devolvido ao paciente no Mercado Pago",
    "charged_back": "Contestação do cartão no Mercado Pago",
}


class ProviderUnavailable(Exception):  # noqa: N818 - a retry signal for the job runner, never shown
    """The provider did not answer (network, rate limit): the core runs the job again."""


def _account() -> PaymentAccount | None:
    return PaymentAccount.objects.order_by("created_at").first()


def create_link_job(*, link_id: Any) -> None:
    """Create the provider's page of a pending link; a refusal leaves the link failed with the code."""
    row = PaymentLink.objects.select_related("account").filter(pk=link_id).first()
    if row is None or row.status != PaymentLink.Status.PENDING:
        return
    result = backend_for(row.account.provider).create_link(
        request=LinkRequest(
            reference=str(row.pk),
            title=row.title,
            amount=row.amount,
            methods=row.methods,
            max_installments=row.max_installments,
            expires_at=row.expires_at,
        )
    )
    if result.error in TRANSIENT:
        raise ProviderUnavailable(result.error)
    with transaction.atomic():
        row = PaymentLink.objects.select_for_update().get(pk=row.pk)
        if row.status != PaymentLink.Status.PENDING:
            return
        if result.error:
            row.status, row.reason = PaymentLink.Status.FAILED, result.error
        else:
            row.status, row.provider_ref, row.url = PaymentLink.Status.OPEN, result.provider_ref, result.url
        row.save(update_fields={"status", "reason", "provider_ref", "url"})
        from . import dunning

        dunning.on_link_ready(row)  # The dunning steps waiting for the link (#130).


def notice_job(*, delivery_id: Any) -> None:
    """The job of Mercado Pago's webhook: reads the notice the core verified and acts on the payment it names."""
    from skeleton.service_api.inbound_webhooks import InboundWebhookService

    delivery = InboundWebhookService().delivery(actor=None, delivery_id=delivery_id)
    account = _account()
    if delivery.body_purged or account is None:
        return
    backend = backend_for(account.provider)
    payload = delivery.json()
    payment_id = backend.notice_payment_id(payload)
    if payment_id:
        handle_payment(account, payment_id)
        return
    order_id = backend.notice_order_id(payload)  # A terminal's order (#115).
    if order_id:
        from . import terminals

        try:
            terminals.handle_order(account, order_id)
        except terminals.ProviderUnavailable as error:
            raise ProviderUnavailable(str(error)) from None


def handle_payment(account: PaymentAccount, payment_id: str) -> str:
    """Ask the provider for the payment and apply it; returns what happened, as a code."""
    found = backend_for(account.provider).fetch(provider_payment_id=payment_id)
    if found.error in TRANSIENT:
        raise ProviderUnavailable(found.error)
    if found.error:
        return found.error
    return apply(found)


def apply(found: ProviderPayment) -> str:
    """Register or reverse the payment of a link; the provider's answer is the only source."""
    import uuid

    try:
        rows = PaymentLink.objects.filter(pk=uuid.UUID(found.reference))
    except ValueError:
        if not found.link_ref:
            return "unknown_reference"
        rows = PaymentLink.objects.filter(provider_ref=found.link_ref)  # Asaas: the payment names its link.
    with transaction.atomic():
        row = rows.select_for_update().first()
        if row is None:
            return "unknown_reference"
        if row.provider_payment_id and row.provider_payment_id != found.provider_payment_id:
            # A second payment of the same page: the first stands, the clinic refunds this one.
            return "other_payment"
        if found.outcome == PAID:
            return _register(row, found)
        if found.outcome == RETURNED:
            return _reverse(row, found)
        return "waiting"


def _register(row: PaymentLink, found: ProviderPayment) -> str:
    from applications.med_finance.service_api import FinanceService
    from skeleton.service_api import Conflict, InvalidInput

    if row.payment_id is not None:
        return "already_registered"
    row.provider_payment_id, row.paid_at = found.provider_payment_id, found.paid_at
    row.status = PaymentLink.Status.PAID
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
                    idempotency_key=f"{row.account.provider}:{found.provider_payment_id}",
                    installments=found.installments if found.method == "credit_card" else 1,
                    authorization_code=found.authorization_code,
                    fee=found.fee if found.fee < found.amount else 0,
                )
        except Conflict as error:
            row.reason = "charge_not_open" if error.code == "not_open" else error.code[:40]
        except InvalidInput as error:
            row.reason = "above_balance" if "amount" in error.errors else "refused"
        else:
            row.payment_id, row.reason = payment.sysid, ""
    row.save(update_fields={"provider_payment_id", "paid_at", "status", "reason", "payment"})
    if row.payment_id:
        from .prepayments import on_link_paid

        on_link_paid(row)  # The prepayment of an online booking (#49) confirms the appointment.
    return "registered" if row.payment_id else row.reason


def _reverse(row: PaymentLink, found: ProviderPayment) -> str:
    from applications.med_finance.service_api import FinanceService

    if row.status == PaymentLink.Status.RETURNED:
        return "already_returned"
    if row.payment_id is not None:
        with transaction.atomic():
            FinanceService().reverse_online_payment(
                actor=None,
                origin=APP_LABEL,
                payment_id=row.payment_id,
                reason=RETURN_REASONS.get(found.returned_reason, RETURN_REASONS["refunded"]),
            )
    row.provider_payment_id = row.provider_payment_id or found.provider_payment_id
    row.status, row.reason = PaymentLink.Status.RETURNED, found.returned_reason[:40]
    row.save(update_fields={"provider_payment_id", "status", "reason"})
    return "returned"
