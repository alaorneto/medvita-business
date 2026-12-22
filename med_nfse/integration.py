"""How the NFS-e app plugs into Medvita Core: event consumers, jobs, registries and the charge's panel.

Consumers run in the system context of the event's organization, without an actor: they only write
the app's own rows (a payment notice; the situation of an invoice when the payment is reversed) and
never read another app's data.
"""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from django.db import transaction
from django.utils.translation import gettext, gettext_lazy

APP_LABEL = "med_nfse"
STATUS_DOMAIN = "med_nfse.invoice"
# The slots of "Notas e recibos" (#231): another fiscal app puts its tab and its report beside these.
FISCAL_TABS = "med_nfse.fiscal_tabs"
REPORT_VIEWS = "med_nfse.report_views"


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


def receipt_panel(*, actor: Any, receipt_id: UUID, request: Any = None) -> dict[str, Any] | None:
    """Panel beside the payment receipt: the NFS-e of the payment it proves, if there is one (#231)."""
    from applications.med_finance.service_api import FinanceService

    receipt = FinanceService().receipt(actor=actor, receipt_id=receipt_id)
    found = charge_panel(actor=actor, charge_id=receipt.charge_id)
    if found is None:
        return None
    found["invoices"] = [row for row in found["invoices"] if row.payment_id == receipt.payment_id]
    return found if found["invoices"] else None


def offered(*, actor: Any, organization_id: Any = None) -> bool:
    """Whether "Notas e recibos" has something for the person: the book, or the setup for who manages the access."""
    from skeleton.service_api import NotFound, request_memo
    from skeleton.service_api.access import AccessService

    from .service_api import NfseService

    def load() -> bool:
        try:
            NfseService().book(actor=actor)
        except NotFound:
            # Who sets it up, with the permission the menu entry asks for: the tab and the menu say the same.
            access = AccessService()
            return "access.manage" in access.capabilities(actor=actor) and access.can(
                actor=actor, action="read", table_key="med_nfse.nfsebook"
            )
        return True

    return request_memo("med_nfse.offered", actor.pk, load)


def _pending(actor: Any) -> Any:
    """What waits for the person, once per request; ``None`` for who does not read the book."""
    from skeleton.service_api import NotFound, request_memo

    from .service_api import NfseService

    def load() -> Any:
        try:
            return NfseService().pending(actor=actor)
        except NotFound:
            return None

    return request_memo("med_nfse.pending", actor.pk, load)


def waiting_count(*, actor: Any) -> int:
    """The number beside "Notas e recibos": the notes refused by the issuer, which only a person solves."""
    pending = _pending(actor)
    return pending.rejected + pending.cancel_refused if pending is not None else 0


def sends_invoices(*, actor: Any, organization_id: Any = None) -> bool:
    """Whether the line of the home is for the person: who sends the invoices, not who only reads them."""
    from skeleton.service_api import NotFound, request_memo

    from .service_api import NfseService

    def load() -> bool:
        try:
            return NfseService().book(actor=actor).writable
        except NotFound:
            return False

    return request_memo("med_nfse.sends", actor.pk, load)


def home_rows(*, request: Any, actor: Any, organization_id: Any) -> dict[str, Any] | None:
    """ "Precisa de você": the notes to send and the refused ones, and the payments to review; never a name."""
    from django.urls import reverse
    from django.utils.translation import ngettext

    from .pages import pending_text

    pending = _pending(actor)
    if pending is None:
        return None
    url = reverse("med_nfse:home", args=(organization_id,))
    rows = []
    if pending.to_send or pending.rejected:
        what, _comma, total = pending_text(pending).rstrip(".").rpartition(", ")
        rows.append(
            {
                "title": what,
                "detail": total,
                "icon": "billing",
                "tone": "warning" if pending.rejected else "",
                "action": {"label": gettext("Abrir as notas"), "url": url},
            }
        )
    if pending.to_review:
        count = pending.to_review
        rows.append(
            {
                "title": ngettext("%(count)d pagamento sem nota", "%(count)d pagamentos sem nota", count)
                % {"count": count},
                "detail": gettext("Confira para criar as notas."),
                "icon": "billing",
                "action": {"label": gettext("Conferir pagamentos"), "url": url},
            }
        )
    return {"rows": rows} if rows else None


def payment_consequence(*, actor: Any, payment_id: UUID) -> Any:
    """What reversing a payment does to its NFS-e, for the confirmation of the finance (medvita-core#465)."""
    from applications.med_finance import service_api as finance

    from .models import Invoice
    from .service_api import _visible

    status = Invoice.Status
    states = set(_visible(actor).filter(payment_id=payment_id).values_list("status", flat=True))
    if status.ISSUED in states:
        return finance.PaymentConsequence(
            effects=(gettext("O cancelamento da NFS-e é pedido ao emissor nacional."),),
            follow_ups=(gettext("Confira em Notas e recibos se o cancelamento foi aceito."),),
        )
    if states & {status.QUEUED}:
        return finance.PaymentConsequence(effects=(gettext("A NFS-e a caminho é cancelada assim que sair."),))
    if states & {status.IN_REVIEW, status.REJECTED}:
        return finance.PaymentConsequence(effects=(gettext("A NFS-e deste pagamento é descartada sem envio."),))
    return None


# ------------------------------------------------------------------------------------ the month (medvita-core#466)


def _period(actor: Any, start: date, end: date) -> Any:
    """The counts of the period, once per request: the checks and the files of the month both read them."""
    from skeleton.service_api import request_memo

    from .service_api import NfseService

    return request_memo(
        "med_nfse.period",
        (actor.pk, start, end),
        lambda: NfseService().period_invoices(actor=actor, start=start, end=end),
    )


def month_checks(*, actor: Any, start: date, end: date) -> tuple[Any, ...]:
    """ "Falta conferir antes de enviar": the notes still out of the accountant's file; counts only."""
    from django.urls import reverse
    from django.utils.translation import ngettext

    from applications.med_finance.service_api import MonthCheck
    from skeleton.tenancy.context import current_context

    found = _period(actor, start, end)
    parts = []
    if found.to_send:
        text = ngettext("%(count)d nota fiscal por enviar", "%(count)d notas fiscais por enviar", found.to_send)
        parts.append(text % {"count": found.to_send})
    if found.rejected:
        text = ngettext("%(count)d recusada", "%(count)d recusadas", found.rejected)
        if not parts:
            text = ngettext("%(count)d nota fiscal recusada", "%(count)d notas fiscais recusadas", found.rejected)
        parts.append(text % {"count": found.rejected})
    url = reverse("med_nfse:home", args=(current_context().organization_id,))
    checks = []
    if parts:
        checks.append(
            MonthCheck(
                label=gettext(" e ").join(parts),
                url=url,
                detail=gettext("Ainda não entram no arquivo das notas."),
                action=gettext("Abrir as notas"),
            )
        )
    if found.to_review:
        text = ngettext("%(count)d pagamento sem nota", "%(count)d pagamentos sem nota", found.to_review)
        checks.append(
            MonthCheck(
                label=text % {"count": found.to_review},
                url=url,
                detail=gettext("Confira para criar as notas que faltam."),
                action=gettext("Conferir pagamentos"),
            )
        )
    return tuple(checks)


def month_files(*, actor: Any, start: date, end: date) -> tuple[Any, ...]:
    """The NFS-e of the period for the accountant: the ZIP the month report already gives, when there is one."""
    import base64

    from django.utils.translation import ngettext

    from applications.med_finance.service_api import MonthFile

    from .service_api import NfseService

    count = _period(actor, start, end).fiscal
    if not count:
        return ()

    def read() -> bytes:
        return base64.b64decode(NfseService().period_file(actor=actor, start=start, end=end).zip_base64)

    return (
        MonthFile(
            f"nfse-{start.isoformat()}-a-{end.isoformat()}.zip",
            gettext("Notas fiscais (NFS-e)"),
            read,
            detail=ngettext("%(count)d nota", "%(count)d notas", count) % {"count": count},
        ),
    )


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        SlotContribution(
            slot="med_finance.charge_side_panels",  # The invoice is only told of the charge.
            name="med_nfse.invoice",
            owner_app=APP_LABEL,
            label=gettext_lazy("NFS-e"),
            order=51,
            context=charge_panel,
            template="med_nfse/_charge_panel.html",
        ),
        SlotContribution(
            slot="med_finance.receipt_panels",
            name="med_nfse.receipt_invoice",
            owner_app=APP_LABEL,
            label=gettext_lazy("NFS-e"),
            order=51,
            context=receipt_panel,
            template="med_nfse/_charge_panel.html",
        ),
        SlotContribution(
            slot="med_patients.home_pending",
            name="med_nfse.home_invoices",
            owner_app=APP_LABEL,
            label=gettext_lazy("Notas fiscais"),
            order=350,
            visible=sends_invoices,
            context=home_rows,
            template="skeleton/web/components/action-list.html",
        ),
        # "Notas e recibos" is one place for both apps (#231), whichever of them the clinic has.
        SlotContribution(
            slot="med_health_receipt.fiscal_tabs",
            name="med_nfse.fiscal_tab",
            owner_app=APP_LABEL,
            label=gettext_lazy("NFS-e"),
            order=10,
            visible=offered,
            url_name="med_nfse:home",
        ),
        SlotContribution(
            slot="med_health_receipt.report_views",
            name="med_nfse.report_view",
            owner_app=APP_LABEL,
            label=gettext_lazy("NFS-e"),
            order=10,
            visible=reads_book,
            url_name="med_nfse:report",
        ),
    )


def reads_book(*, actor: Any, organization_id: Any = None) -> bool:
    return _pending(actor) is not None


def declare_slots() -> None:
    from skeleton.system.slots import Slot, declare_slot

    for name, label, description in (
        (FISCAL_TABS, gettext_lazy("Abas de Notas e recibos"), gettext_lazy("Abas ao lado de NFS-e.")),
        (REPORT_VIEWS, gettext_lazy("Relatórios do mês"), gettext_lazy("Outro relatório do mesmo mês.")),
    ):
        declare_slot(
            Slot(
                name=name,
                owner_app=APP_LABEL,
                kind="tab",
                subject=("organization_id",),
                label=label,
                description=description,
                limit=2,
            )
        )


def register_menu() -> None:
    from skeleton.system.navigation_counts import register_navigation_count
    from skeleton.system.navigation_visibility import register_navigation_visibility

    register_navigation_visibility("med_nfse:home", offered)
    register_navigation_count("med_nfse:home", waiting_count)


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
    register_setup_step(
        SetupStep(
            "med_nfse.book",
            gettext("NFS-e"),
            "med_nfse:setup",
            setup_done,
            49,
            description=gettext_lazy("A nota fiscal de serviço de cada pagamento, para o consultório com CNPJ."),
        )
    )
    declare_slots()
    register_menu()
    for contribution in contributions():
        contribute(contribution)
    from applications.med_finance import service_api as finance

    # The reversal says what happens to the invoice before the person confirms (medvita-core#465).
    finance.register_payment_consequence("med_nfse.invoice", payment_consequence)
    finance.register_month_checks("med_nfse.month", month_checks)
    finance.register_month_files("med_nfse.month", month_files)
