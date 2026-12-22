"""Registration of the Telemedicina app in Medvita Core and in the core: links, consumers, job, slots, section and step.

Everything that runs without a person (the consumers of the schedule's events and the sending of
the patient's link) runs in ``system_context`` of the organization, with ``actor=None``. A room is
made for an appointment of modality "telehealth" and closed when it is cancelled or moves to in
person; its patient link goes by Medvita Core's notice (``send_notice``, ``med_patients.contact``),
by the patient's preferred channel, a few hours before.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from .models import Room, Telehealth

APP_LABEL = "med_telehealth"
ROOM_DOMAIN = "med_telehealth.room"
SEND_JOB = "med_telehealth.send_links"
EVENT_PREFIX = "med_scheduling.appointment_"
EVENTS = ("booked", "rescheduled", "modality_changed", "cancelled", "confirmed")
# The link goes this long before the appointment.
LEAD = timedelta(hours=3)
LIVE = frozenset({"scheduled", "confirmed", "arrived", "in_progress"})


# --------------------------------------------------------------------------- the schedule's events


def _moment(value: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def _uuid(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def room_name() -> str:
    """A room name nobody guesses and that says nothing of the patient or the clinic."""
    return "mv-" + secrets.token_hex(16)


def close(row: Room, reason: str) -> None:
    from .service_api import revoke

    if row.status == Room.Status.CLOSED:
        return
    revoke(row.link_id)
    row.status = Room.Status.CLOSED
    row.closed_reason = reason
    row.link_id = None
    row.save()


def on_appointment_event(envelope: Any) -> None:
    """A schedule's event: the room of a teleconsultation follows its appointment, never past its revision."""
    telehealth = Telehealth.objects.order_by("created_at").first()
    if telehealth is None:
        return
    data = dict(envelope.data)
    revision = envelope.record_revision or 0
    row = Room.objects.select_for_update().filter(appointment_id=envelope.record_sysid).first()
    if row is not None and revision and row.last_revision >= revision:
        return
    status = str(data.get("status", ""))
    modality = str(data.get("modality") or "")
    if row is None:
        patient, schedule = _uuid(data.get("patient")), _uuid(data.get("schedule"))
        starts, ends = _moment(data.get("starts_at")), _moment(data.get("ends_at"))
        if modality != "telehealth" or status not in LIVE or None in (patient, schedule, starts, ends):
            return
        row = Room(
            organization_id=envelope.organization_id,
            telehealth=telehealth,
            appointment_id=envelope.record_sysid,
            patient_id=patient,
            schedule_id=schedule,
            starts_at=starts,
            ends_at=ends,
            name=room_name(),
            last_revision=revision,
        )
        row.save()
        return
    row.last_revision = max(revision, row.last_revision)
    if status == "cancelled":
        row.save()
        close(row, "cancelled")
        return
    if modality == "in_person":
        row.save()
        close(row, "in_person")
        return
    starts, ends = _moment(data.get("starts_at")), _moment(data.get("ends_at"))
    schedule = _uuid(data.get("schedule"))
    moved = starts is not None and ends is not None and (starts, ends) != (row.starts_at, row.ends_at)
    if moved:
        row.starts_at, row.ends_at = starts, ends
    if schedule is not None:
        row.schedule_id = schedule
    if modality == "telehealth" and row.status == Room.Status.CLOSED and row.closed_reason == "in_person":
        row.status, row.closed_reason = Room.Status.OPEN, ""
    if moved and row.link_id is not None:
        # The link sent said another time: it is revoked and a new one goes before the new time.
        from .service_api import revoke

        revoke(row.link_id)
        row.link_id, row.sent_at = None, None
    row.save()


# --------------------------------------------------------------------------- the patient's link


def send_links() -> None:
    """Every fifteen minutes: the link of each open room whose appointment starts within three hours, once."""
    from zoneinfo import ZoneInfo

    from applications.med_patients.service_api import PatientService
    from applications.med_scheduling.service_api import SchedulingService
    from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound, Unavailable

    from .service_api import CONTACT_PURPOSE, issue_patient_link, link_text, revoke

    telehealth = Telehealth.objects.order_by("created_at").first()
    if telehealth is None or not telehealth.send_link:
        return
    now = timezone.now()
    rows = Room.objects.select_for_update(skip_locked=True).filter(
        telehealth=telehealth,
        status=Room.Status.OPEN,
        link_id__isnull=True,
        sent_at__isnull=True,
        starts_at__gt=now,
        starts_at__lte=now + LEAD,
    )
    patients = PatientService()
    for row in rows.order_by("starts_at")[:200]:
        try:
            notice = SchedulingService().appointment_notice(actor=None, appointment_id=row.appointment_id)
        except NotFound:
            continue
        if notice.status not in LIVE or notice.modality != "telehealth" or notice.patient_id != row.patient_id:
            continue
        contact = patients.contact_for(actor=None, patient_id=row.patient_id, purpose=CONTACT_PURPOSE)
        if not contact.allowed:
            # No contact or no consent: nothing goes; the clinic hands the link from the room's page.
            row.sent_at = now
            row.save()
            continue
        issued = issue_patient_link(row, actor=None)
        if not issued.url:
            revoke(issued.sysid)
            continue
        local = notice.starts_at.astimezone(ZoneInfo(notice.timezone))
        when = gettext("em %(day)s às %(hour)s") % {"day": local.strftime("%d/%m"), "hour": local.strftime("%H:%M")}
        try:
            result = patients.send_notice(
                actor=None,
                patient_id=row.patient_id,
                purpose=CONTACT_PURPOSE,
                text=link_text(contact.first_name, issued.url, when),
                idempotency_key=f"med_telehealth:link:{row.pk}:{row.starts_at.isoformat()}",
            )
        except (Conflict, Forbidden, InvalidInput, Unavailable):
            # A failure of the provider: the link is withdrawn; a later run tries again.
            revoke(issued.sysid)
            continue
        if not result.queued:
            revoke(issued.sysid)
            row.sent_at = now
            row.save()
            continue
        row.link_id = issued.sysid
        row.sent_at = now
        row.save()


# --------------------------------------------------------------------------- the appointment's buttons


def _entry(actor: Any, appointment_id: UUID) -> str:
    """ "enter" for the professional of the schedule inside the room's window, "room" for who reads it, or ""."""
    from skeleton.service_api import Forbidden, NotFound
    from skeleton.service_api.memo import request_memo

    from .service_api import TelehealthService

    def read() -> str:
        service = TelehealthService()
        if service.can_enter(actor=actor, appointment_id=appointment_id):
            return "enter"
        try:
            service.room(actor=actor, appointment_id=appointment_id)
        except (NotFound, Forbidden):
            return ""
        return "room"

    return str(request_memo("med_telehealth.entry", str(appointment_id), read))


def can_enter(*, actor: Any, appointment_id: UUID) -> bool:
    """``visible`` of "Entrar na teleconsulta": the professional of the schedule, inside the room's window."""
    return _entry(actor, appointment_id) == "enter"


def has_room(*, actor: Any, appointment_id: UUID) -> bool:
    """``visible`` of "Sala da teleconsulta": who reads the room, out of the time to enter it."""
    return _entry(actor, appointment_id) == "room"


def follows_rooms(*, actor: Any = None, **subject: Any) -> bool:
    """``visible`` of the tab of the Agenda (#230): who reads the teleconsultations, and everyone before they are
    set up, so that the page says what is missing instead of hiding it."""
    from skeleton.service_api import NotFound
    from skeleton.service_api.memo import request_memo

    from .service_api import TelehealthService

    def read() -> bool:
        service = TelehealthService()
        try:
            service.telehealth(actor=actor)
        except NotFound:
            return not service.is_set_up(actor=actor)
        return True

    return bool(request_memo("med_telehealth.follows_rooms", "tab", read))


def portal_tasks(*, request: Any, actor: Any, organization_id: UUID) -> dict[str, Any] | None:
    """The teleconsultations on the portal's home (#133, #227): "Entrar na sala" once it is open, or when it opens.

    ``lead`` is what the home says on top of the appointment; a room not open yet has no action, so
    it is only that sentence.
    """
    from zoneinfo import ZoneInfo

    from django.urls import reverse

    from applications.med_patients.service_api import clinic_timezone

    from .service_api import TelehealthService

    rooms = TelehealthService().portal_rooms(actor=actor)
    if not rooms:
        return None
    # The hours are the clinic's, whatever the person's zone.
    zone = ZoneInfo(clinic_timezone(actor=actor).name)
    rows: list[dict[str, Any]] = []
    for room in rooms:
        starts, opens = room.starts_at.astimezone(zone), room.opens_at.astimezone(zone)
        row: dict[str, Any] = {
            "title": gettext("Teleconsulta de %(day)s, às %(hour)s")
            % {"day": starts.strftime("%d/%m"), "hour": starts.strftime("%H:%M")},
            "detail": room.professional_name,
            "icon": "connected_devices",
            "appointment_id": room.appointment_id,
            "patient_id": room.patient_id,
        }
        if room.can_enter:
            row["action"] = {
                "label": gettext("Entrar na sala"),
                "url": reverse("med_telehealth_portal:enter", args=(organization_id, room.appointment_id)),
                "method": "post",
            }
            row["lead"] = {
                "now": True,
                "eyebrow": gettext("Sua consulta é agora"),
                "detail": gettext("A chamada é no navegador, sem instalar nada."),
            }
        else:
            row["lead"] = {
                "detail": gettext("A sala abre às %(hour)s, 15 minutos antes, aqui no portal.")
                % {"hour": opens.strftime("%H:%M")}
            }
        rows.append(row)
    return {"rows": rows}


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        SlotContribution(
            slot="med_scheduling.tabs",
            name="med_telehealth.rooms_tab",
            owner_app=APP_LABEL,
            label=gettext_lazy("Teleconsultas"),
            order=10,
            visible=follows_rooms,
            url_name="med_telehealth:home",
        ),
        # The room's page opens the video in another window and goes on to the encounter (#230).
        SlotContribution(
            slot="med_scheduling.appointment_actions",
            name="med_telehealth.enter",
            owner_app=APP_LABEL,
            label=gettext_lazy("Entrar na teleconsulta"),
            order=10,
            visible=can_enter,
            url_name="med_telehealth:room",
            method="get",
        ),
        SlotContribution(
            slot="med_scheduling.appointment_actions",
            name="med_telehealth.room",
            owner_app=APP_LABEL,
            label=gettext_lazy("Sala da teleconsulta"),
            order=11,
            visible=has_room,
            url_name="med_telehealth:room",
            method="get",
        ),
        SlotContribution(
            slot="med_portal.home_tasks",
            name="med_telehealth.rooms",
            owner_app=APP_LABEL,
            label=gettext_lazy("Teleconsultas"),
            order=10,
            context=portal_tasks,
            template="skeleton/web/components/action-list.html",
        ),
    )


def document_note(*, actor: Any, patient_id: Any, kind: str, encounter_id: Any, issued_at: Any) -> str | None:
    """The records' line on a document issued in a teleconsultation (CFM 2.314/2022, art. 13; #216)."""
    from .service_api import DOCUMENT_NOTE, from_teleconsultation

    if from_teleconsultation(actor, patient_id=patient_id, encounter_id=encounter_id, issued_at=issued_at):
        return str(DOCUMENT_NOTE)
    return None


def setup_done(*, actor: Any) -> bool:
    from .service_api import TelehealthService

    return TelehealthService().is_set_up(actor=actor)


def register_all() -> None:
    """Called in ``ready()``: the links, the consumers, the job, the slots, the section, the purpose and the step."""
    from applications.med_patients.service_api import (
        ConsentPurpose,
        SetupStep,
        register_consent_purpose,
        register_setup_step,
    )
    from applications.med_records.service_api import (
        SectionField,
        SectionType,
        register_document_note,
        register_section_type,
    )
    from skeleton.events.registry import register_consumer
    from skeleton.jobs.periodic import register_periodic
    from skeleton.jobs.registry import JobType, register_job_type
    from skeleton.service_api.public_links import register_public_link
    from skeleton.system.slots import contribute
    from skeleton.web.vocabulary import register_status

    from . import public
    from .service_api import PURPOSE, SECTION_TYPE

    register_public_link("med_telehealth.patient", public.patient)
    register_public_link("med_telehealth.professional", public.professional)
    register_public_link("med_telehealth.document", public.document)
    for suffix in EVENTS:
        register_consumer(
            f"{EVENT_PREFIX}{suffix}", f"{APP_LABEL}.room_on_{suffix}", on_appointment_event, owner_app=APP_LABEL
        )
    register_job_type(JobType(code=SEND_JOB, handler=send_links, run_as="system", owner_app=APP_LABEL))
    register_periodic(SEND_JOB, SEND_JOB, every=timedelta(minutes=15))
    for item in contributions():
        contribute(item)
    register_status(
        ROOM_DOMAIN,
        {"open": (gettext_lazy("Aberta"), "success"), "closed": (gettext_lazy("Fechada"), "neutral")},
    )
    register_consent_purpose(
        ConsentPurpose(
            PURPOSE,
            gettext_lazy("Teleconsulta"),
            gettext_lazy(
                "Atendimento por vídeo e transmissão de imagem, voz e dados de saúde (Resolução CFM 2.314/2022). "
                "O termo é aceito antes de cada teleconsulta."
            ),
        )
    )
    register_section_type(
        SectionType(
            SECTION_TYPE,
            gettext_lazy("Teleconsulta"),
            fields=(
                SectionField("platform", gettext_lazy("Plataforma"), "text", required=True),
                SectionField("consent", gettext_lazy("Termo de concordância aceito pelo paciente"), "boolean"),
                SectionField("consented_at", gettext_lazy("Aceito em"), "text"),
                SectionField("term_version", gettext_lazy("Versão do termo"), "text"),
                SectionField("professional_joined_at", gettext_lazy("Entrada do profissional"), "text"),
                SectionField("patient_joined_at", gettext_lazy("Entrada do paciente"), "text"),
            ),
        )
    )
    register_document_note(f"{APP_LABEL}.issued_remotely", document_note)
    register_setup_step(
        SetupStep(
            "med_telehealth.rooms",
            gettext("Telemedicina"),
            "med_telehealth:setup",
            setup_done,
            64,
            description=gettext_lazy("Consulta por vídeo, com o termo do paciente e o registro no prontuário."),
        )
    )
