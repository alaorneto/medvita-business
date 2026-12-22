"""How the Receita Saúde app plugs into Medvita Core: event consumers, registries and the charge's panel.

Consumers run in the system context of the event's organization, without an actor: they only write
the app's own rows (a payment notice; the situation of a receipt when the payment is reversed) and
never read another app's data.
"""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from django.utils.translation import gettext, gettext_lazy

APP_LABEL = "med_health_receipt"
RECEIPT_DOMAIN = "med_health_receipt.receipt"
ISSUER_DOMAIN = "med_health_receipt.issuer"
# The slots of "Notas e recibos" (#231): another fiscal app puts its tab and its report beside these.
FISCAL_TABS = "med_health_receipt.fiscal_tabs"
REPORT_VIEWS = "med_health_receipt.report_views"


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
    from .service_api import _visible, _zone

    try:
        rows = _visible(actor).filter(patient_id=patient_id).order_by("paid_at", "sysid")
    except NotFound:
        return ()
    labels, zone = dict(HealthReceipt.Status.choices), _zone(actor)
    return tuple(
        (
            gettext("Recibo do Receita Saúde de %(day)s") % {"day": row.paid_at.astimezone(zone).strftime("%d/%m/%Y")},
            f"{labels[row.status]}{' · ' + row.protocol if row.protocol else ''}",
        )
        for row in rows[:100]
    )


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


def receipt_panel(*, actor: Any, receipt_id: UUID, request: Any = None) -> dict[str, Any] | None:
    """Panel beside the payment receipt: the Receita Saúde of the payment it proves, if there is one (#231)."""
    from applications.med_finance.service_api import FinanceService

    receipt = FinanceService().receipt(actor=actor, receipt_id=receipt_id)
    found = charge_panel(actor=actor, charge_id=receipt.charge_id)
    if found is None:
        return None
    found["receipts"] = [item for item in found["receipts"] if item[0].payment_id == receipt.payment_id]
    return found if found["receipts"] else None


def reads_book(*, actor: Any, organization_id: Any = None) -> bool:
    """Whether the person reads the book of receipts."""
    return _pending(actor) is not None


def offered(*, actor: Any, organization_id: Any = None) -> bool:
    """Whether the receipts have something for the person: the book, or the setup for who manages the access."""
    from skeleton.service_api import NotFound, request_memo
    from skeleton.service_api.access import AccessService

    from .service_api import HealthReceiptService

    def load() -> bool:
        try:
            HealthReceiptService().book(actor=actor)
        except NotFound:
            # Who sets it up, with the permission the menu entry asks for: the tab and the menu say the same.
            access = AccessService()
            return "access.manage" in access.capabilities(actor=actor) and access.can(
                actor=actor, action="read", table_key="med_health_receipt.healthreceiptbook"
            )
        return True

    return request_memo("med_health_receipt.offered", actor.pk, load)


def in_menu(*, actor: Any) -> bool:
    """The entry "Notas e recibos" of this app, only while no other fiscal app brings the same place to the person.

    With the NFS-e app the entry is its own (#231), and the receipts are a tab of that place.
    """
    from types import SimpleNamespace

    from skeleton.service_api import request_memo
    from skeleton.tenancy.context import current_context
    from skeleton.web.slots import resolve_slot

    def load() -> bool:
        # The menu gives the person and no request; the slot only needs who is asking.
        request = SimpleNamespace(user=actor)
        organization_id = current_context().organization_id
        return not resolve_slot(request, FISCAL_TABS, organization_id=organization_id)

    return offered(actor=actor) and request_memo("med_health_receipt.in_menu", actor.pk, load)


def _pending(actor: Any) -> Any:
    """What waits for the person, once per request; ``None`` for who does not read the book."""
    from skeleton.service_api import NotFound, request_memo

    from .service_api import HealthReceiptService

    def load() -> Any:
        try:
            return HealthReceiptService().pending(actor=actor)
        except NotFound:
            return None

    return request_memo("med_health_receipt.pending", actor.pk, load)


def issues_receipts(*, actor: Any, organization_id: Any = None) -> bool:
    """Whether the line of the home is for the person: who registers the issuance, not who only reads."""
    from skeleton.service_api import NotFound, request_memo

    from .service_api import HealthReceiptService

    def load() -> bool:
        try:
            return HealthReceiptService().book(actor=actor).writable
        except NotFound:
            return False

    return request_memo("med_health_receipt.issues", actor.pk, load)


def home_rows(*, request: Any, actor: Any, organization_id: Any) -> dict[str, Any] | None:
    """ "Precisa de você": receipts to issue, cancellations to register and payments to review; never a name."""
    from django.urls import reverse
    from django.utils.translation import ngettext

    pending = _pending(actor)
    if pending is None:
        return None
    url = reverse("med_health_receipt:home", args=(organization_id,))
    action = {"label": gettext("Abrir os recibos"), "url": url}
    waiting = pending.to_approve + pending.to_issue
    rows = []
    if pending.to_cancel:
        count = pending.to_cancel
        rows.append(
            {
                "title": ngettext("%(count)d recibo para cancelar", "%(count)d recibos para cancelar", count)
                % {"count": count},
                "detail": gettext("O pagamento foi estornado: cancele no app oficial em até 10 dias da emissão."),
                "icon": "documents",
                "tone": "warning",
                "action": action,
            }
        )
    if waiting:
        rows.append(
            {
                "title": ngettext("%(count)d recibo por emitir", "%(count)d recibos por emitir", waiting)
                % {"count": waiting},
                "detail": gettext("Receita Saúde"),
                "icon": "documents",
                "action": action,
            }
        )
    if pending.to_review:
        count = pending.to_review
        rows.append(
            {
                "title": ngettext("%(count)d pagamento sem recibo", "%(count)d pagamentos sem recibo", count)
                % {"count": count},
                "detail": gettext("Confira para criar os recibos do Receita Saúde."),
                "icon": "documents",
                "action": {"label": gettext("Conferir pagamentos"), "url": url},
            }
        )
    return {"rows": rows} if rows else None


def payment_consequence(*, actor: Any, payment_id: UUID) -> Any:
    """What reversing a payment does to its receipt, for the confirmation of the finance (medvita-core#465)."""
    from applications.med_finance import service_api as finance

    from .models import HealthReceipt
    from .service_api import _visible

    status = HealthReceipt.Status
    states = set(_visible(actor).filter(payment_id=payment_id).values_list("status", flat=True))
    if states & {status.SENT, status.ISSUED}:
        return finance.PaymentConsequence(
            effects=(gettext("O recibo do Receita Saúde fica à espera do cancelamento."),),
            follow_ups=(gettext("Cancele o recibo no app oficial em até 10 dias da emissão e registre em Recibos."),),
        )
    if states & {status.IN_REVIEW, status.PENDING, status.REJECTED}:
        return finance.PaymentConsequence(effects=(gettext("O recibo do Receita Saúde é descartado sem emissão."),))
    return None


# ------------------------------------------------------------------------------------ the month (medvita-core#466)


def _period(actor: Any, start: date, end: date) -> Any:
    """The counts of the period, once per request: the checks and the files of the month both read them."""
    from skeleton.service_api import request_memo

    from .service_api import HealthReceiptService

    return request_memo(
        "med_health_receipt.period",
        (actor.pk, start, end),
        lambda: HealthReceiptService().period_receipts(actor=actor, start=start, end=end),
    )


def month_checks(*, actor: Any, start: date, end: date) -> tuple[Any, ...]:
    """ "Falta conferir antes de enviar": the receipts without their number or cancellation; counts only."""
    from django.urls import reverse
    from django.utils.translation import ngettext

    from applications.med_finance.service_api import MonthCheck
    from skeleton.tenancy.context import current_context

    found = _period(actor, start, end)
    url = reverse("med_health_receipt:home", args=(current_context().organization_id,))
    checks = []
    if found.to_issue or found.to_cancel:
        parts = []
        if found.to_issue:
            text = ngettext(
                "%(count)d recibo do Receita Saúde por emitir",
                "%(count)d recibos do Receita Saúde por emitir",
                found.to_issue,
            )
            parts.append(text % {"count": found.to_issue})
        if found.to_cancel:
            text = gettext("%(count)d por cancelar no app oficial")
            if not parts:
                text = ngettext(
                    "%(count)d recibo do Receita Saúde por cancelar no app oficial",
                    "%(count)d recibos do Receita Saúde por cancelar no app oficial",
                    found.to_cancel,
                )
            parts.append(text % {"count": found.to_cancel})
        checks.append(
            MonthCheck(
                label=gettext(" e ").join(parts),
                url=url,
                detail=gettext("Emita ou cancele no app oficial e registre aqui."),
                action=gettext("Abrir os recibos"),
            )
        )
    if found.to_review:
        text = ngettext(
            "%(count)d pagamento sem conferir no Receita Saúde",
            "%(count)d pagamentos sem conferir no Receita Saúde",
            found.to_review,
        )
        checks.append(
            MonthCheck(
                label=text % {"count": found.to_review},
                url=url,
                detail=gettext("Confira para criar os recibos que faltam."),
                action=gettext("Conferir pagamentos"),
            )
        )
    return tuple(checks)


def month_files(*, actor: Any, start: date, end: date) -> tuple[Any, ...]:
    """The receipts of the period for the accountant: the CSV the month report already gives, when there is one."""
    from django.utils.translation import ngettext

    from applications.med_finance.service_api import MonthFile

    found = _period(actor, start, end)
    if not found.receipts:
        return ()

    def read() -> bytes:
        from applications.med_scheduling.service_api import SchedulingService
        from skeleton.service_api import Forbidden, NotFound

        from .exports import receipts_csv
        from .service_api import HealthReceiptService

        try:
            people = SchedulingService().professionals(actor=actor, active_only=False)
        except (NotFound, Forbidden):
            people = ()
        rows = HealthReceiptService().period_receipt_lines(actor=actor, start=start, end=end)
        return receipts_csv(rows, {item.sysid: item.display_name for item in people})

    # The number of lines of the file, which lists the discarded and cancelled receipts as well.
    count = found.receipts + found.set_aside
    detail = ngettext("%(count)d recibo", "%(count)d recibos", count) % {"count": count}
    if found.set_aside:
        text = ngettext("%(count)d cancelado ou descartado", "%(count)d cancelados ou descartados", found.set_aside)
        detail = f"{detail}, {text % {'count': found.set_aside}}"
    return (
        MonthFile(
            f"receita-saude-{start.isoformat()}-a-{end.isoformat()}.csv",
            gettext("Receita Saúde"),
            read,
            detail=detail,
        ),
    )


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        SlotContribution(
            slot="med_finance.charge_side_panels",  # The receipt is only told of the charge.
            name="med_health_receipt.receipt",
            owner_app=APP_LABEL,
            label=gettext_lazy("Receita Saúde"),
            order=50,
            context=charge_panel,
            template="med_health_receipt/_charge_panel.html",
        ),
        SlotContribution(
            slot="med_finance.receipt_panels",
            name="med_health_receipt.payment_receipt",
            owner_app=APP_LABEL,
            label=gettext_lazy("Receita Saúde"),
            order=50,
            context=receipt_panel,
            template="med_health_receipt/_charge_panel.html",
        ),
        SlotContribution(
            slot="med_patients.home_pending",
            name="med_health_receipt.home_receipts",
            owner_app=APP_LABEL,
            label=gettext_lazy("Receita Saúde"),
            order=351,
            visible=issues_receipts,
            context=home_rows,
            template="skeleton/web/components/action-list.html",
        ),
        # "Notas e recibos" is one place for both apps (#231), whichever of them the clinic has.
        SlotContribution(
            slot="med_nfse.fiscal_tabs",
            name="med_health_receipt.fiscal_tab",
            owner_app=APP_LABEL,
            label=gettext_lazy("Receita Saúde"),
            order=20,
            visible=offered,
            url_name="med_health_receipt:home",
        ),
        SlotContribution(
            slot="med_nfse.report_views",
            name="med_health_receipt.report_view",
            owner_app=APP_LABEL,
            label=gettext_lazy("Receita Saúde"),
            order=20,
            visible=reads_book,
            url_name="med_health_receipt:report",
        ),
    )


def declare_slots() -> None:
    from skeleton.system.slots import Slot, declare_slot

    for name, label, description in (
        (FISCAL_TABS, gettext_lazy("Abas de Notas e recibos"), gettext_lazy("Abas ao lado de Receita Saúde.")),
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


def register_all() -> None:
    """Called in ``ready()``: the consumers, the registries of Medvita Core, the slots and the panel."""
    from applications.med_finance import service_api as finance
    from applications.med_patients.service_api import (
        SetupStep,
        register_patient_data_provider,
        register_retention_guard,
        register_setup_step,
    )
    from skeleton.events.registry import register_consumer
    from skeleton.system.navigation_visibility import register_navigation_visibility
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
        SetupStep(
            "med_health_receipt.book",
            gettext("Receita Saúde"),
            "med_health_receipt:setup",
            setup_done,
            48,
            description=gettext_lazy("O recibo da Receita Federal de cada consulta paga a um profissional autônomo."),
        )
    )
    declare_slots()
    register_navigation_visibility("med_health_receipt:home", in_menu)
    for contribution in contributions():
        contribute(contribution)
    # The reversal says what happens to the receipt before the person confirms (medvita-core#465).
    finance.register_payment_consequence("med_health_receipt.receipt", payment_consequence)
    finance.register_month_checks("med_health_receipt.month", month_checks)
    finance.register_month_files("med_health_receipt.month", month_files)
    # The receipt's situation in the five fixed tones of the base (v6, #144).
    register_status(
        RECEIPT_DOMAIN,
        {
            "in_review": (gettext_lazy("Em revisão"), "warning"),
            "pending": (gettext_lazy("Aguardando emissão"), "warning"),
            "sent": (gettext_lazy("No lote"), "brand"),
            "issued": (gettext_lazy("Recibo emitido"), "success"),
            "rejected": (gettext_lazy("Recusado pela Receita"), "danger"),
            "cancel_pending": (gettext_lazy("Cancelamento pendente"), "warning"),
            "cancelled": (gettext_lazy("Cancelado"), "neutral"),
            "discarded": (gettext_lazy("Descartado"), "neutral"),
        },
    )
    register_status(
        ISSUER_DOMAIN,
        {
            "review": (gettext_lazy("Com revisão"), "success"),
            "automatic": (gettext_lazy("Automática"), "success"),
            "off": (gettext_lazy("Desligada"), "neutral"),
        },
    )
