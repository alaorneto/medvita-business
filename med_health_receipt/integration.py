"""How the Receita Saúde app plugs into Medvita Core: event consumers, registries and the charge's panel.

Consumers run in the system context of the event's organization, without an actor: they only write
the app's own rows (a payment notice; the situation of a receipt when the payment is reversed) and
never read another app's data.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.utils.translation import gettext, gettext_lazy

APP_LABEL = "med_health_receipt"
RECEIPT_DOMAIN = "med_health_receipt.receipt"


def _book() -> Any:
    from .models import HealthReceiptBook

    return HealthReceiptBook.objects.order_by("created_at").first()


def on_payment_registered(envelope: Any) -> None:
    """``med_finance.payment_registered``: keep a notice for the review; the same payment keeps one (#79)."""
    from .models import PaymentNotice

    book = _book()
    charge = dict(envelope.data).get("charge")
    if book is None or not charge:
        return
    if PaymentNotice.objects.filter(payment_id=envelope.record_sysid).exists():
        return
    PaymentNotice(
        organization_id=envelope.organization_id, book=book, payment_id=envelope.record_sysid, charge_id=charge
    ).save()


def on_payment_reversed(envelope: Any) -> None:
    """``med_finance.payment_reversed`` (#82): the receipt of the payment follows the reversal.

    A notice not yet reviewed gets no receipt; a receipt not yet sent is discarded; one sent or issued
    waits for its cancellation in the official app ("cancel_pending"). A repeated event changes nothing.
    """
    from .models import HealthReceipt, PaymentNotice
    from .services import move

    notice = PaymentNotice.objects.filter(payment_id=envelope.record_sysid).first()
    if notice is not None and notice.status == PaymentNotice.Status.NEW:
        notice.status, notice.reason = PaymentNotice.Status.SKIPPED, "payment_reversed"
        notice.save(update_fields={"status", "reason"})
    receipt = HealthReceipt.objects.filter(payment_id=envelope.record_sysid).first()
    if receipt is None:
        return
    status = HealthReceipt.Status
    if receipt.status in (status.PENDING, status.IN_REVIEW, status.REJECTED):
        move(receipt, status.DISCARDED)
    elif receipt.status in (status.SENT, status.ISSUED):
        move(receipt, status.CANCEL_PENDING)


def keeps_patient(*, patient_id: UUID) -> str | None:
    """Retention guard (#84): a receipt that reached the Receita is kept for the fiscal period (CTN, art. 173)."""
    from django.utils import timezone

    from .models import HealthReceipt
    from .services import keeps_patient as inside

    rows = HealthReceipt.objects.filter(patient_id=patient_id)
    if inside(rows, timezone.localdate()):
        return gettext("O paciente tem recibo do Receita Saúde no prazo de guarda fiscal (5 anos).")
    return None


def patient_data(*, actor: Any, patient_id: UUID) -> tuple[tuple[str, str], ...]:
    """Section of the data subject's report (#84): the number and situation of each receipt the actor reads."""
    from skeleton.service_api import NotFound

    from .models import HealthReceipt
    from .service_api import _visible

    try:
        rows = _visible(actor).filter(patient_id=patient_id).order_by("paid_at", "sysid")
    except NotFound:
        return ()
    labels = dict(HealthReceipt.Status.choices)
    return tuple(
        (
            gettext("Recibo do Receita Saúde de %(day)s") % {"day": timezone_day(row.paid_at)},
            f"{labels[row.status]}{' · ' + row.protocol if row.protocol else ''}",
        )
        for row in rows[:100]
    )


def timezone_day(moment: Any) -> str:
    from django.utils import timezone

    return timezone.localtime(moment).strftime("%d/%m/%Y")


def setup_done(*, actor: Any) -> bool:
    from .service_api import HealthReceiptService

    return HealthReceiptService().is_set_up(actor=actor)


def charge_panel(*, actor: Any, charge_id: UUID, request: Any = None) -> dict[str, Any] | None:
    """Panel of the charge (#79): the situation of the Receita Saúde receipt of each of its payments.

    The charge page already requires reading the cash desk; the service reads the receipts again.
    """
    from .models import HealthReceipt
    from .service_api import HealthReceiptService

    receipts = HealthReceiptService().receipts_for_charge(actor=actor, charge_id=charge_id)
    if not receipts:
        return None
    labels = dict(HealthReceipt.Status.choices)
    return {"receipts": [(row, labels[row.status]) for row in receipts]}


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        SlotContribution(
            slot="med_finance.charge_panels",
            name="med_health_receipt.receipt",
            owner_app=APP_LABEL,
            label=gettext("Receita Saúde"),
            order=50,
            context=charge_panel,
            template="med_health_receipt/_charge_panel.html",
        ),
    )


def register_all() -> None:
    """Called in ``ready()``: the consumers, the registries of Medvita Core and the panel."""
    from applications.med_patients.service_api import (
        SetupStep,
        register_patient_data_provider,
        register_retention_guard,
        register_setup_step,
    )
    from skeleton.events.registry import register_consumer
    from skeleton.system.slots import contribute
    from skeleton.web.vocabulary import register_status

    register_consumer(
        "med_finance.payment_registered",
        "med_health_receipt.notice_on_payment",
        on_payment_registered,
        owner_app=APP_LABEL,
    )
    register_consumer(
        "med_finance.payment_reversed",
        "med_health_receipt.receipt_on_reversal",
        on_payment_reversed,
        owner_app=APP_LABEL,
    )
    register_retention_guard("med_health_receipt.fiscal_keeping", keeps_patient)
    register_patient_data_provider("med_health_receipt.receipts", patient_data)
    register_setup_step(
        SetupStep("med_health_receipt.book", gettext("Receita Saúde"), "med_health_receipt:setup", setup_done, 48)
    )
    for contribution in contributions():
        contribute(contribution)
    # The receipt's situation in the five fixed tones of the base (v6, #144).
    register_status(
        RECEIPT_DOMAIN,
        {
            "in_review": (gettext_lazy("Em revisão"), "warning"),
            "pending": (gettext_lazy("Aguardando emissão"), "warning"),
            "sent": (gettext_lazy("Enviando"), "brand"),
            "issued": (gettext_lazy("Recibo emitido"), "success"),
            "rejected": (gettext_lazy("Recusado pela Receita"), "danger"),
            "cancel_pending": (gettext_lazy("Cancelamento pendente"), "warning"),
            "cancelled": (gettext_lazy("Cancelado"), "neutral"),
            "discarded": (gettext_lazy("Descartado"), "neutral"),
        },
    )
