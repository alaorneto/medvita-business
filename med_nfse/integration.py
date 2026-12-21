"""How the NFS-e app plugs into Medvita Core: event consumers, jobs, registries and the charge's panel.

Consumers run in the system context of the event's organization, without an actor: they only write
the app's own rows (a payment notice; the situation of an invoice when the payment is reversed) and
never read another app's data.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.db import transaction
from django.utils.translation import gettext, gettext_lazy

APP_LABEL = "med_nfse"
STATUS_DOMAIN = "med_nfse.invoice"


def _book() -> Any:
    from .models import NfseBook

    return NfseBook.objects.order_by("created_at").first()


def on_payment_registered(envelope: Any) -> None:
    """``med_finance.payment_registered``: keep a notice for the review; the same payment keeps one (#12)."""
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
    """``med_finance.payment_reversed`` (#14): the invoice of the payment follows the reversal.

    A notice not yet reviewed gets no invoice; an invoice not yet sent is discarded; one on its way
    is cancelled once issued; one issued waits for its cancellation at the issuer, which a job asks.
    Each invoice of the payment still open follows it: the issued one and a replacement on its way
    (#204). A repeated event changes nothing.
    """
    from .jobs import enqueue_cancel
    from .models import Invoice, PaymentNotice
    from .services import CLOSED_STATUSES, move

    notice = PaymentNotice.objects.filter(payment_id=envelope.record_sysid).first()
    if notice is not None and notice.status == PaymentNotice.Status.NEW:
        notice.status, notice.reason = PaymentNotice.Status.SKIPPED, "payment_reversed"
        notice.save(update_fields={"status", "reason"})
    with transaction.atomic():
        rows = (
            Invoice.objects.select_for_update()
            .filter(payment_id=envelope.record_sysid)
            .exclude(status__in=CLOSED_STATUSES)
            .order_by("sysid")
        )
        status = Invoice.Status
        for invoice in rows:
            if invoice.status in (status.IN_REVIEW, status.REJECTED):
                move(invoice, status.DISCARDED)
            elif invoice.status == status.QUEUED:
                if invoice.dps_xml:
                    invoice.cancel_requested = True
                    invoice.save(update_fields={"cancel_requested"})
                else:
                    move(invoice, status.DISCARDED)
            elif invoice.status == status.ISSUED:
                move(invoice, status.CANCEL_PENDING)
                enqueue_cancel(None, invoice)


def keeps_patient(*, patient_id: UUID) -> str | None:
    """Retention guard: an NFS-e that reached the issuer is kept for the fiscal period (CTN, art. 173).

    Five years counted from the first day of the year after the payment: a payment of a year from
    ``today.year - 5`` on is still in the period.
    """
    from datetime import datetime

    from django.utils import timezone

    from .models import Invoice
    from .services import FISCAL_STATUSES

    start = datetime(timezone.localdate().year - 5, 1, 1, tzinfo=timezone.get_current_timezone())
    rows = Invoice.objects.filter(patient_id=patient_id, status__in=FISCAL_STATUSES, paid_at__gte=start)
    if rows.exists():
        return gettext("O paciente tem NFS-e no prazo de guarda fiscal (5 anos).")
    return None


def patient_data(*, actor: Any, patient_id: UUID) -> tuple[tuple[str, str], ...]:
    """Section of the data subject's report: the number and situation of each NFS-e the actor reads."""
    from django.utils import timezone

    from skeleton.service_api import NotFound

    from .models import Invoice
    from .service_api import _visible

    try:
        rows = _visible(actor).filter(patient_id=patient_id).order_by("paid_at", "sysid")
    except NotFound:
        return ()
    labels = dict(Invoice.Status.choices)
    return tuple(
        (
            gettext("NFS-e do pagamento de %(day)s") % {"day": timezone.localtime(row.paid_at).strftime("%d/%m/%Y")},
            f"{labels[row.status]}{' · ' + row.nfse_number if row.nfse_number else ''}",
        )
        for row in rows[:100]
    )


def setup_done(*, actor: Any) -> bool:
    from .service_api import NfseService

    return NfseService().is_set_up(actor=actor)


def charge_panel(*, actor: Any, charge_id: UUID, request: Any = None) -> dict[str, Any] | None:
    """Panel of the charge: the situation of the NFS-e of each of its payments."""
    from .service_api import NfseService

    invoices = NfseService().invoices_for_charge(actor=actor, charge_id=charge_id)
    if not invoices:
        return None
    return {"invoices": list(invoices), "status_domain": STATUS_DOMAIN}


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        SlotContribution(
            slot="med_finance.charge_panels",
            name="med_nfse.invoice",
            owner_app=APP_LABEL,
            label=gettext("NFS-e"),
            order=51,
            context=charge_panel,
            template="med_nfse/_charge_panel.html",
        ),
    )


def register_jobs() -> None:
    from skeleton.jobs.registry import JobType, register_job_type

    from . import jobs

    for code, handler in ((jobs.EMIT_JOB, jobs.emit_job), (jobs.CANCEL_JOB, jobs.cancel_job)):
        register_job_type(
            JobType(
                code=code,
                handler=handler,
                payload_schema={"invoice_id": "uuid"},
                run_as="system",
                owner_app=APP_LABEL,
                queue="default",
            )
        )
    register_job_type(
        JobType(
            code=jobs.SCAN_JOB,
            handler=jobs.scan,
            payload_schema={"generation": "uuid"},
            run_as="actor",
            owner_app=APP_LABEL,
            queue="default",
        )
    )


def register_all() -> None:
    """Called in ``ready()``: the consumers, the jobs, the registries of Medvita Core and the panel."""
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
        "med_finance.payment_registered", "med_nfse.notice_on_payment", on_payment_registered, owner_app=APP_LABEL
    )
    register_consumer(
        "med_finance.payment_reversed", "med_nfse.invoice_on_reversal", on_payment_reversed, owner_app=APP_LABEL
    )
    register_jobs()
    register_status(
        STATUS_DOMAIN,
        {
            "in_review": (gettext_lazy("Em revisão"), "warning"),
            "queued": (gettext_lazy("Enviando"), "brand"),
            "issued": (gettext_lazy("Emitida"), "success"),
            "rejected": (gettext_lazy("Recusada"), "danger"),
            "cancel_pending": (gettext_lazy("Cancelando"), "warning"),
            "cancelled": (gettext_lazy("Cancelada"), "neutral"),
            "cancel_refused": (gettext_lazy("Cancelamento recusado"), "danger"),
            "discarded": (gettext_lazy("Descartada"), "neutral"),
            "replaced": (gettext_lazy("Substituída"), "neutral"),
        },
    )
    register_retention_guard("med_nfse.fiscal_keeping", keeps_patient)
    register_patient_data_provider("med_nfse.invoices", patient_data)
    register_setup_step(SetupStep("med_nfse.book", gettext("NFS-e"), "med_nfse:setup", setup_done, 49))
    for contribution in contributions():
        contribute(contribution)
