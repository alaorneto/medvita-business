"""How the Convênios app plugs into Medvita Core: the consumer of completed visits, the registries and the panel.

The consumer runs in the system context of the organization, without an actor. It reads the
schedule's notice of the appointment (``SchedulingService.appointment_notice``, ``allow_system``)
for its form of payment, billing code, professional and card, the card itself
(``PatientService.coverage``), creates the guide and issues it at once with its charge
(``FinanceService.create_charge_by_origin``). What it cannot complete stays pending with its reason,
for the person who bills (ADR 1); the consumer itself never fails on it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from django.utils.translation import gettext, gettext_lazy

APP_LABEL = "med_insurance"
GUIDE_DOMAIN = "med_insurance.guide"
OPERATOR_DOMAIN = "med_insurance.operator"
BATCH_DOMAIN = "med_insurance.batch"
ANALYSIS_DOMAIN = "med_insurance.analysis"
ELIGIBILITY_DOMAIN = "med_insurance.eligibility"
ELIGIBILITY_PANEL = "med_insurance.eligibility"
PANEL_CODE = "med_insurance.cards"
# The years an issued guide keeps the patient from being anonymized: the billing to the operator
# and its statements (docs/compliance.md).
KEEP_YEARS = 5


def _uuid(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def on_appointment_completed(envelope: Any) -> None:
    """``med_scheduling.appointment_completed``: the guide and the charge of a visit paid by a health plan (#107).

    The form of payment is the appointment's (``payment_kind`` "insurance"); a private or courtesy
    visit makes nothing. One appointment has one guide and the guide one charge: the repeated event
    only tries again a guide still pending. The professional's council is not read here
    (``SchedulingService.professional`` takes an actor): the guide gets the name from the notice,
    and the council when a person issues guides or builds the batch.
    """
    from zoneinfo import ZoneInfo

    from applications.med_patients.service_api import PatientService, clinic_timezone
    from applications.med_scheduling.service_api import SchedulingService
    from skeleton.service_api import NotFound

    from .models import Guide, InsuranceBook
    from .service_api import _views, complete_guide
    from .services import guide_kind

    book = InsuranceBook.objects.order_by("created_at").first()
    patient = _uuid(dict(envelope.data).get("patient"))
    if book is None or patient is None:
        return
    try:
        notice = SchedulingService().appointment_notice(actor=None, appointment_id=envelope.record_sysid)
    except NotFound:
        return
    if notice.payment_kind != "insurance" or notice.patient_id != patient:
        return
    guide = Guide.objects.filter(appointment_id=envelope.record_sysid).first()
    if guide is None:
        started = notice.starts_at if isinstance(notice.starts_at, datetime) else envelope.occurred_at
        day = started.astimezone(ZoneInfo(clinic_timezone(actor=None).name)).date()
        code = (notice.billing_code or "").strip()[:40]
        guide = Guide(
            organization_id=envelope.organization_id,
            book=book,
            appointment_id=envelope.record_sysid,
            patient_id=patient,
            kind=guide_kind(code),
            procedure_code=code,
            performed_on=day,
            professional_id=notice.professional_id,
            coverage_id=notice.coverage_id,
        )
        guide.save()
    elif guide.status != Guide.Status.PENDING:
        return
    coverage = None
    wanted = guide.coverage_id or notice.coverage_id  # the card chosen by a person, else the booked one
    if wanted is not None:
        try:
            coverage = PatientService().coverage(actor=None, coverage_id=wanted)
        except NotFound:
            coverage = None  # removed since: the guide waits with "no_coverage"
        if coverage is not None and coverage.patient_id != patient:
            coverage = None
    professional = {"professional_name": (notice.professional_name or "")[:200]}
    complete_guide(guide.pk, actor=None, coverage=coverage, professional=professional, views=_views(book))


def on_payment_reversed(envelope: Any) -> None:
    """``med_finance.payment_reversed``: a deposit of the operator reversed in the Finance leaves the guide (#110).

    The payment is found by its ``sysid`` among the receipts this app registered; the receipt gets
    ``reversed_at`` and the guide's ``received_amount`` drops by its amount. A payment that is not one
    of this app's, or a repeated event, changes nothing.
    """
    from django.db import transaction
    from django.utils import timezone

    from .models import Guide, GuideReceipt
    from .service_api import RECONCILED_EVENT, publish_guide

    with transaction.atomic():
        receipt = (
            GuideReceipt.objects.select_for_update()
            .filter(payment_id=envelope.record_sysid, reversed_at__isnull=True)
            .first()
        )
        if receipt is None:
            return
        receipt.reversed_at = timezone.now()
        receipt.save(update_fields={"reversed_at"})
        guide = Guide.objects.select_for_update().get(pk=receipt.guide_id)
        guide.received_amount = max(guide.received_amount - receipt.amount, 0)
        guide.save(update_fields={"received_amount"})
        publish_guide(None, guide, RECONCILED_EVENT)


def keeps_patient(*, patient_id: UUID) -> str | None:
    """Retention guard: a guide issued in the last five years keeps the patient (billing to the operator)."""
    from datetime import date

    from django.utils import timezone

    from .models import Guide

    today = timezone.localdate()
    try:
        since = today.replace(year=today.year - KEEP_YEARS)
    except ValueError:  # 29 February
        since = date(today.year - KEEP_YEARS, 2, 28)
    if Guide.objects.filter(patient_id=patient_id, status=Guide.Status.ISSUED, performed_on__gte=since).exists():
        return gettext("O paciente tem guia de convênio no prazo de guarda do faturamento (5 anos).")
    return None


def patient_data(*, actor: Any, patient_id: UUID) -> tuple[tuple[str, str], ...]:
    """Section of the data subject's report: each guide (number, operator, situation) and eligibility check the actor reads."""
    from skeleton.service_api import NotFound

    from .models import EligibilityCheck, Guide, InsuranceBook, Operator
    from .service_api import _queryset

    try:
        book = _queryset(InsuranceBook, actor).get()
    except (InsuranceBook.DoesNotExist, InsuranceBook.MultipleObjectsReturned, NotFound):
        return ()
    rows = _queryset(Guide, actor).filter(book=book, patient_id=patient_id).order_by("performed_on", "sysid")
    names = dict(Operator.objects.filter(book=book).values_list("sysid", "name"))
    labels = dict(Guide.Status.choices)
    guides = tuple(
        (
            gettext("Guia de convênio de %(day)s") % {"day": row.performed_on.strftime("%d/%m/%Y")},
            " · ".join(part for part in (str(labels[row.status]), row.number, names.get(row.operator_id, "")) if part),
        )
        for row in rows[:100]
    )
    from zoneinfo import ZoneInfo

    from applications.med_patients.service_api import clinic_timezone

    zone = ZoneInfo(clinic_timezone(actor=actor).name)
    states = dict(EligibilityCheck.Status.choices)
    checks = _queryset(EligibilityCheck, actor).filter(book=book, patient_id=patient_id).order_by("created_at", "sysid")
    return guides + tuple(
        (
            gettext("Consulta de elegibilidade de %(day)s")
            % {"day": row.created_at.astimezone(zone).strftime("%d/%m/%Y")},
            " · ".join(
                part for part in (str(states[row.status]), row.card_number, names.get(row.operator_id, "")) if part
            ),
        )
        for row in checks[:100]
    )


def cards_panel(*, actor: Any, patient_id: UUID, request: Any = None) -> dict[str, Any] | None:
    """Panel "Convênios" of the patient's summary: each card of the patient and the operator it is billed to.

    Shown to whoever reads the patient (``PatientService.coverages``); the operator only to who
    reads the book. Nothing when the patient has no card.
    """
    from .service_api import InsuranceService

    cards = InsuranceService().patient_cards(actor=actor, patient_id=patient_id)
    if not cards:
        return None
    return {"cards": cards, "linked": cards[0].linked}


def eligibility_panel(*, actor: Any, appointment_id: UUID, request: Any = None) -> dict[str, Any] | None:
    """Panel "Elegibilidade do convênio" of the appointment (#111): the last check and the button to ask one.

    For who reads the book and the appointment, on an appointment paid by a health plan. Never the
    operator's answer nor the beneficiary's name: the result, the card's validity and the reason.
    """
    import uuid

    from django.template.context_processors import csrf

    from skeleton.service_api import NotFound

    from .service_api import InsuranceService

    try:
        panel = InsuranceService().appointment_eligibility(actor=actor, appointment_id=appointment_id)
    except NotFound:
        return None
    if panel.blocked == "not_insurance":
        return None
    return {
        "panel": panel,
        "appointment_id": appointment_id,
        "status_domain": ELIGIBILITY_DOMAIN,
        "blocked_text": BLOCKED_TEXTS.get(panel.blocked, ""),
        "idempotency_key": uuid.uuid4().hex,
        # The core draws the panel without the request's values (alaorneto/skeleton#1498).
        **(csrf(request) if request is not None else {}),
    }


def reads_insurance_appointment(*, actor: Any, appointment_id: UUID) -> bool:
    from skeleton.service_api import NotFound

    from .service_api import InsuranceService

    try:
        panel = InsuranceService().appointment_eligibility(actor=actor, appointment_id=appointment_id)
    except NotFound:
        return False
    return panel.blocked != "not_insurance"


BLOCKED_TEXTS = {
    "no_card": gettext_lazy("A consulta não tem carteirinha válida do paciente."),
    "no_operator": gettext_lazy("A operadora da carteirinha não está cadastrada nos Convênios."),
    "no_webservice": gettext_lazy(
        "A operadora não tem webservice configurado: confira a elegibilidade no portal dela."
    ),
}


def setup_done(*, actor: Any) -> bool:
    from .service_api import InsuranceService

    return InsuranceService().is_set_up(actor=actor)


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        SlotContribution(
            slot="med_patients.summary",
            name=PANEL_CODE,
            owner_app=APP_LABEL,
            label=gettext_lazy("Convênios"),
            order=42,
            context=cards_panel,
            template="med_insurance/_cards_panel.html",
        ),
        SlotContribution(
            slot="med_scheduling.appointment_panels",
            name=ELIGIBILITY_PANEL,
            owner_app=APP_LABEL,
            label=gettext_lazy("Elegibilidade do convênio"),
            order=45,
            context=eligibility_panel,
            visible=reads_insurance_appointment,
            template="med_insurance/_eligibility_panel.html",
        ),
    )


def register_all() -> None:
    """Called in ``ready()``: the consumer, the sequence, the registries of Medvita Core and the panel."""
    from applications.med_finance.service_api import ChargeOrigin, register_charge_origin
    from applications.med_patients.service_api import (
        SetupStep,
        register_patient_data_provider,
        register_retention_guard,
        register_setup_step,
    )
    from skeleton.events.registry import EventType, register_consumer, register_event_type
    from skeleton.jobs.registry import JobType, register_job_type
    from skeleton.sequences.registry import SequenceSpec, register_sequence
    from skeleton.system.slots import contribute
    from skeleton.web.vocabulary import register_status

    from . import jobs
    from .service_api import BATCH_SEQUENCE, GUIDE_EVENT_FIELDS, GUIDE_SEQUENCE, ISSUED_EVENT, RECONCILED_EVENT

    register_consumer(
        "med_scheduling.appointment_completed",
        "med_insurance.guide_on_completed",
        on_appointment_completed,
        owner_app=APP_LABEL,
    )
    register_consumer(
        "med_finance.payment_reversed",
        "med_insurance.receipt_on_reversed",
        on_payment_reversed,
        owner_app=APP_LABEL,
    )
    # The guide's state for other apps (Indicadores, #28): never the patient, card, professional,
    # procedure nor the guide's number (docs/service-api.md, "Eventos").
    for code in (ISSUED_EVENT, RECONCILED_EVENT):
        register_event_type(
            EventType(
                code=code, table_key="med_insurance.guide", payload_fields=GUIDE_EVENT_FIELDS, owner_app=APP_LABEL
            )
        )
    register_sequence(SequenceSpec(key=GUIDE_SEQUENCE, period="none", template="{number:08d}", owner_app=APP_LABEL))
    # ``numeroLote`` and ``sequencialTransacao`` (st_texto12) of the batch (#108).
    register_sequence(SequenceSpec(key=BATCH_SEQUENCE, period="none", template="{number:06d}", owner_app=APP_LABEL))
    # Owed by the operator, not the patient: out of the patient's balance (#450).
    register_charge_origin(ChargeOrigin(APP_LABEL, gettext_lazy("Convênios"), third_party=True))
    register_retention_guard("med_insurance.billing_keeping", keeps_patient)
    register_patient_data_provider("med_insurance.guides", patient_data)
    register_setup_step(SetupStep("med_insurance.book", gettext("Convênios"), "med_insurance:setup", setup_done, 62))
    # The guide's and the operator's situations in the five fixed tones of the base (v6, #144).
    register_status(
        GUIDE_DOMAIN,
        {
            "pending": (gettext_lazy("A conferir"), "warning"),
            "issued": (gettext_lazy("Emitida"), "success"),
            "discarded": (gettext_lazy("Descartada"), "neutral"),
        },
    )
    register_status(
        BATCH_DOMAIN,
        {"closed": (gettext_lazy("Fechado"), "success"), "cancelled": (gettext_lazy("Cancelado"), "neutral")},
    )
    # What the operator's statement said of an issued guide (#109); "in analysis" is not the brand's tone.
    register_status(
        ANALYSIS_DOMAIN,
        {
            "analysis": (gettext_lazy("Em análise"), "neutral"),
            "paid": (gettext_lazy("Paga"), "success"),
            "partial": (gettext_lazy("Glosada em parte"), "warning"),
            "glossed": (gettext_lazy("Glosada"), "danger"),
        },
    )
    # The eligibility check at the operator (#111): asked, eligible, not eligible, without an answer.
    register_status(
        ELIGIBILITY_DOMAIN,
        {
            "queued": (gettext_lazy("Consultando"), "neutral"),
            "eligible": (gettext_lazy("Elegível"), "success"),
            "not_eligible": (gettext_lazy("Não elegível"), "danger"),
            "failed": (gettext_lazy("Sem resposta"), "warning"),
        },
    )
    register_job_type(
        JobType(
            code=jobs.CALL_JOB,
            handler=jobs.call_eligibility,
            payload_schema={"check_id": "uuid"},
            run_as="system",
            max_attempts=jobs.MAX_ATTEMPTS,
            owner_app=APP_LABEL,
            queue="default",
        )
    )
    register_job_type(
        JobType(
            code=jobs.ELIGIBILITY_JOB,
            handler=jobs.check_eligibility,
            payload_schema={
                "appointment_id": "uuid",
                "patient_id": "uuid",
                "coverage_id": "uuid",
                "operator_id": "uuid",
                "requested_by": "uuid",
                "request": "str",
            },
            run_as="system",
            owner_app=APP_LABEL,
            queue="default",
        )
    )
    register_status(
        OPERATOR_DOMAIN,
        {"active": (gettext_lazy("Ativa"), "success"), "inactive": (gettext_lazy("Inativa"), "neutral")},
    )
    for item in contributions():
        contribute(item)
