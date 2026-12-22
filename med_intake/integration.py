"""What the Pré-consulta app plugs into the core and Medvita Core, called in ``ready()``.

The clinic setup step (#172); and the requests' (#173): the public link of the answer, the event
``med_intake.form_answered``, the consumers of the schedule's cancellation and rescheduling, the
action "Enviar pré-consulta" and the panel of the appointment page, the item of the patient's
timeline and the section of the data subject's report. None of them shows an answer.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.utils.translation import gettext, gettext_lazy

APP_LABEL = "med_intake"
SETUP_STEP = "med_intake.center"
ANSWERED_EVENT = "med_intake.form_answered"
STATUS_DOMAIN = "med_intake.request"
FORM_DOMAIN = "med_intake.form"
ITEM_DOMAIN = "med_intake.item"
STATES = {
    "pending": (gettext_lazy("Pendente"), "warning"),
    "blocked": (gettext_lazy("Bloqueado"), "danger"),
    "answered": (gettext_lazy("Respondido"), "warning"),
    "registry_reviewed": (gettext_lazy("Cadastro revisado"), "success"),
    "record_reviewed": (gettext_lazy("Prontuário revisado"), "success"),
    "expired": (gettext_lazy("Expirado"), "neutral"),
    "cancelled": (gettext_lazy("Cancelado"), "neutral"),
}
# A published form in use is the core's "Ativo"; these are the two states before it.
FORM_STATES = {
    "changed": (gettext_lazy("Mudanças não publicadas"), "warning"),
    "unpublished": (gettext_lazy("Não publicado"), "neutral"),
}
ITEM_STATES = {
    "listed": (gettext_lazy("Já consta"), "success"),
    "new": (gettext_lazy("Novo"), "brand"),
}
TIMELINE_SOURCE = "med_intake.requests"
ANSWERED = ("answered", "registry_reviewed", "record_reviewed")


def setup_done(*, actor: Any) -> bool:
    from .service_api import IntakeService

    return IntakeService().is_set_up(actor=actor)


# ------------------------------------------------------------------------ the appointment page


def can_send(*, actor: Any, appointment_id: UUID) -> bool:
    """``visible`` of "Enviar pré-consulta": a published form and an appointment that has not started."""
    from django.utils import timezone

    from applications.med_scheduling.service_api import SchedulingService
    from skeleton.service_api import NotFound

    from . import requesting
    from .service_api import IntakeService

    try:
        if not IntakeService().sendable_forms(actor=actor):
            return False
        appointment = SchedulingService().appointment(actor=actor, appointment_id=appointment_id).appointment
    except NotFound:
        return False
    return appointment.status in requesting.SENDABLE and appointment.starts_at > timezone.now()


def appointment_panel(*, actor: Any, appointment_id: UUID, request: Any = None) -> dict[str, Any]:
    """The "Pré-consulta" panel of the appointment: each request with its situation, never an answer."""
    from .service_api import IntakeService

    return {"requests": IntakeService().appointment_requests(actor=actor, appointment_id=appointment_id)}


def has_requests(*, actor: Any, appointment_id: UUID) -> bool:
    from skeleton.service_api import NotFound

    from .service_api import IntakeService

    try:
        return bool(IntakeService().appointment_requests(actor=actor, appointment_id=appointment_id))
    except NotFound:
        return False


def keeps_patient(*, patient_id: UUID) -> str | None:
    from django.utils import timezone

    from .models import IntakeRequest

    today = timezone.localdate()
    try:
        cutoff = today.replace(year=today.year - 20)
    except ValueError:
        cutoff = today.replace(year=today.year - 20, day=28)
    if IntakeRequest.objects.filter(
        patient_id=patient_id, answered_at__isnull=False, updated_at__date__gte=cutoff
    ).exists():
        return gettext("O paciente tem respostas de pré-consulta no prazo de guarda do prontuário.")
    return None


def registry_notice(*, actor, patient_id, request=None):
    from skeleton.system.slots import Notice

    from .service_api import IntakeService

    if IntakeService().pending(actor=actor, patient_id=patient_id):
        return Notice(
            "info",
            gettext("Pré-consulta com cadastro a revisar"),
            href_name="med_intake:patient_pending",
            href_args=("patient_id",),
        )
    return None


def clinical_visible(*, actor, patient_id, **kwargs):
    from applications.med_records.service_api import RecordsService

    from .service_api import IntakeService

    if not RecordsService().charts_for_patient(actor=actor, patient_id=patient_id):
        return False
    if "encounter_id" in kwargs:
        encounter = RecordsService().encounter(actor=actor, encounter_id=kwargs["encounter_id"])
        if (
            encounter.header.patient_id != patient_id
            or encounter.header.chart_id != kwargs["chart_id"]
            or encounter.header.author_id != actor.pk
            or encounter.header.signed
        ):
            return False
    return any(row.answered_at for row in IntakeService().patient_requests(actor=actor, patient_id=patient_id))


def _answered_for(actor: Any, appointment_id: UUID) -> Any:
    """The latest answer of this appointment that the actor may open, as a request without its content."""
    from skeleton.service_api import NotFound

    from .service_api import IntakeService

    try:
        rows = IntakeService().appointment_requests(actor=actor, appointment_id=appointment_id)
    except NotFound:
        return None
    return max((row for row in rows if row.answered_at), key=lambda row: row.answered_at, default=None)


def answered_before_turn(*, actor: Any, appointment_id: UUID, patient_id: UUID) -> bool:
    """``visible`` of the highlight: who reads the patient's chart, once the patient answered."""
    from applications.med_records.service_api import RecordsService

    if not RecordsService().charts_for_patient(actor=actor, patient_id=patient_id):
        return False
    return _answered_for(actor, appointment_id) is not None


def turn_answered(*, request: Any, actor: Any, appointment_id: UUID, patient_id: UUID) -> Any:
    """That the answers came and where to read them: never an answer, whose reading is recorded on its page."""
    from applications.med_patients.service_api import clinic_local
    from skeleton.system.slots import Highlight

    row = _answered_for(actor, appointment_id)
    if row is None:
        return None
    when = clinic_local(row.answered_at, actor=actor)
    return Highlight(
        label=gettext("Pré-consulta"),
        value=gettext("respondida em %(day)s") % {"day": f"{when:%d/%m}"},
        href_name="med_intake:clinical",
        href_args=("patient_id",),
    )


def portal_tasks(*, request: Any, actor: Any, organization_id: UUID) -> dict[str, Any] | None:
    """The forms the person has to answer, on the portal's home (#47, #227)."""
    from zoneinfo import ZoneInfo

    from django.urls import reverse

    from applications.med_patients.service_api import clinic_timezone

    from .service_api import IntakeService

    found = IntakeService().portal_requests(actor=actor)
    if not found:
        return None
    zone = ZoneInfo(clinic_timezone(actor=actor).name)
    return {
        "rows": [
            {
                "title": gettext("Responder a pré-consulta: %(form)s") % {"form": item.form_name},
                "detail": gettext("Algumas perguntas antes da consulta de %(day)s")
                % {"day": item.appointment_starts_at.astimezone(zone).strftime("%d/%m")},
                "icon": "tasks",
                "appointment_id": item.appointment_id,
                "patient_id": item.patient_id,
                "action": {
                    "label": gettext("Continuar") if item.started else gettext("Responder"),
                    "url": reverse("med_intake_portal:answer", args=(organization_id, item.sysid)),
                    "subject": item.form_name,
                },
            }
            for item in found
        ]
    }


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        SlotContribution(
            slot="med_portal.home_tasks",
            name="med_intake.pending",
            owner_app=APP_LABEL,
            label=gettext_lazy("Pré-consultas pendentes"),
            context=portal_tasks,
            template="skeleton/web/components/action-list.html",
            order=20,
        ),
        SlotContribution(
            slot="med_patients.notices",
            name="med_intake.review",
            owner_app=APP_LABEL,
            label=gettext_lazy("Revisar cadastro"),
            context=registry_notice,
            order=40,
        ),
        SlotContribution(
            slot="med_patients.tabs",
            name="med_intake.answers_tab",
            owner_app=APP_LABEL,
            label=gettext_lazy("Pré-consulta"),
            visible=clinical_visible,
            url_name="med_intake:clinical",
            order=36,
        ),
        SlotContribution(
            slot="med_records.encounter_draft_actions",
            name="med_intake.import",
            owner_app=APP_LABEL,
            label=gettext_lazy("Importar pré-consulta"),
            visible=clinical_visible,
            url_name="med_intake:import",
            method="get",
            order=40,
        ),
        SlotContribution(
            slot="med_scheduling.turn_highlights",
            name="med_intake.turn_answered",
            owner_app=APP_LABEL,
            label=gettext_lazy("Pré-consulta"),
            order=30,
            visible=answered_before_turn,
            context=turn_answered,
        ),
        SlotContribution(
            slot="med_scheduling.appointment_actions",
            name="med_intake.send",
            owner_app=APP_LABEL,
            label=gettext_lazy("Enviar pré-consulta"),
            order=40,
            visible=can_send,
            url_name="med_intake:send",
            method="get",
        ),
        SlotContribution(
            slot="med_scheduling.appointment_panels",
            name="med_intake.requests",
            owner_app=APP_LABEL,
            label=gettext_lazy("Pré-consulta"),
            order=50,
            context=appointment_panel,
            visible=has_requests,
            template="med_intake/appointment_panel.html",
        ),
    )


# --------------------------------------------------------------------------- the patient page


def timeline_provider(*, actor: Any, patient_id: UUID, before: Any, limit: int) -> tuple[Any, ...]:
    """ "Pré-consulta respondida" when each answer came: never the form's content."""
    from applications.med_patients.service_api import TimelineEntry
    from skeleton.service_api import NotFound

    from .service_api import IntakeService

    try:
        rows = IntakeService().patient_requests(actor=actor, patient_id=patient_id)
    except NotFound:
        return ()
    entries = [
        TimelineEntry(
            at=row.answered_at, source=TIMELINE_SOURCE, kind="answered", title=gettext("Pré-consulta respondida")
        )
        for row in rows
        if row.status in ANSWERED and row.answered_at is not None and (before is None or row.answered_at <= before)
    ]
    return tuple(sorted(entries, key=lambda entry: entry.at, reverse=True)[: max(0, int(limit))])


def patient_data(*, actor: Any, patient_id: UUID) -> tuple[tuple[str, str], ...]:
    """Section of the data subject's report: each request, its form and situation.

    The clinical answers reach the report through the chart once a professional brings them in
    (#175); here only what the request is, so that whoever reads the registration sees no health data.
    """
    from django.utils import timezone

    from skeleton.service_api import NotFound

    from .service_api import IntakeService

    try:
        rows = IntakeService().patient_requests(actor=actor, patient_id=patient_id)
    except NotFound:
        return ()
    lines = []
    for row in rows:
        day = timezone.localtime(row.created_at).strftime("%d/%m/%Y")
        label = gettext("Pré-consulta pedida em %(day)s") % {"day": day}
        situation = STATES.get(row.status, (row.status, ""))[0]
        lines.append((label, f"{row.form_name}: {situation}"))
    return tuple(lines)


# ------------------------------------------------------------------------------- registration


def register_requests() -> None:
    from skeleton.events.registry import EventType, register_consumer, register_event_type
    from skeleton.jobs.registry import JobType, register_job_type
    from skeleton.service_api.public_links import register_public_link
    from skeleton.web.vocabulary import register_status

    from . import public, requesting

    register_public_link(f"{APP_LABEL}.{requesting.SCOPE}", public.answer)
    register_event_type(
        EventType(
            code=ANSWERED_EVENT,
            table_key=requesting.TABLE,
            payload_fields=("appointment", "patient"),
            owner_app=APP_LABEL,
        )
    )
    register_consumer(
        "med_scheduling.appointment_cancelled",
        "med_intake.cancel_on_cancelled",
        requesting.on_appointment_cancelled,
        owner_app=APP_LABEL,
    )
    register_consumer(
        ANSWERED_EVENT,
        "med_intake.revoke_on_answered",
        requesting.on_form_answered,
        owner_app=APP_LABEL,
    )
    register_consumer(
        "med_scheduling.appointment_rescheduled",
        "med_intake.deadline_on_rescheduled",
        requesting.on_appointment_rescheduled,
        owner_app=APP_LABEL,
    )
    register_job_type(
        JobType(
            code=requesting.REVOKE_JOB,
            handler=requesting.revoke_job,
            payload_schema={"link_id": "uuid"},
            run_as="system",
            owner_app=APP_LABEL,
        )
    )
    register_status(STATUS_DOMAIN, STATES)
    register_status(FORM_DOMAIN, FORM_STATES)
    register_status(ITEM_DOMAIN, ITEM_STATES)


def register_all() -> None:
    from applications.med_patients.service_api import (
        SetupStep,
        register_patient_data_provider,
        register_retention_guard,
        register_setup_step,
        register_timeline_provider,
    )
    from skeleton.system.slots import contribute

    register_setup_step(
        SetupStep(
            SETUP_STEP,
            gettext("Pré-consulta"),
            "med_intake:setup",
            setup_done,
            70,
            description=gettext_lazy("Formulários que o paciente responde antes da consulta."),
        )
    )
    from applications.med_records.service_api import SectionType, register_section_type

    register_section_type(SectionType("med_intake.answers", gettext_lazy("Pré-consulta")))
    from . import jobs

    jobs.register()
    register_requests()
    register_timeline_provider(TIMELINE_SOURCE, timeline_provider)
    register_retention_guard("med_intake.answers", keeps_patient)
    register_patient_data_provider("med_intake.requests", patient_data)
    for contribution in contributions():
        contribute(contribution)
