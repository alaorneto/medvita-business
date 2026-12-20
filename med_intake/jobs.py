"""A daily scan and a booking signal, run with the configuring member's current permissions.

A system consumer cannot read a birth date or impersonate the person who booked.
Only the actor job can create requests. Its minute tick checks a single flag between scans.
The delivery job receives just the request ID, never a URL or a patient field.
"""

from datetime import timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.utils import timezone

from skeleton.service_api import Conflict, InvalidInput, NotFound
from skeleton.service_api.jobs import JobService
from skeleton.system.applications import application_state

from . import requesting
from .models import AppointmentTypeForm, IntakeCenter, IntakeRequest

SCAN = "med_intake.scan"
DELIVER = "med_intake.deliver"
KIND = "med_intake.invitation"


def _schedule(actor, generation, when):
    JobService().enqueue(
        actor=actor,
        job_type=SCAN,
        payload=(("generation", str(generation)),),
        run_after=when,
        idempotency_key=f"scan:{generation}:{int(when.timestamp())}",
    )


def start(actor, center):
    center.automation = uuid4()
    center.scan_requested = True
    center.save(update_fields={"automation", "scan_requested"})
    _schedule(actor, center.automation, timezone.now())


def booked(envelope):
    kind = envelope.data.get("appointment_type")
    if (
        kind
        and AppointmentTypeForm.objects.filter(appointment_type_id=kind, is_active=True, form__is_active=True).exists()
    ):
        center = IntakeCenter.objects.select_for_update().first()
        if center and center.automation and not center.scan_requested:
            center.scan_requested = True
            center.save(update_fields={"scan_requested"})


def due(appointment, now, zone, days):
    return (
        appointment.status in requesting.SENDABLE
        and appointment.starts_at > now
        and appointment.starts_at.astimezone(zone).date() <= now.astimezone(zone).date() + timedelta(days=days)
    )


def scan(*, actor, generation):
    from applications.med_scheduling.service_api import SchedulingService

    from .service_api import IntakeService, _center

    center = _center(actor, write=True)
    center = IntakeCenter.objects.select_for_update().get(pk=center.pk)
    if str(center.automation) != str(generation):
        return
    now = timezone.now()
    if center.scan_requested or center.scanned_on is None or now.date() > center.scanned_on:
        scheduling = SchedulingService()
        zone = ZoneInfo(scheduling.practice(actor=actor).timezone or "America/Sao_Paulo")
        today = now.astimezone(zone).date()
        if center.scan_requested or center.scanned_on != today:
            links = {
                row.appointment_type_id: row
                for row in IntakeService().appointment_type_forms(actor=actor)
                if row.is_active
            }
            if not links:
                return
            center.scan_requested = False
            center.scanned_on = today
            center.save(update_fields={"scan_requested", "scanned_on"})
            cursor = None
            while True:
                page = scheduling.appointments(
                    actor=actor,
                    start=now,
                    end=now + timedelta(days=max(x.days_before for x in links.values()) + 1),
                    cursor=cursor,
                )
                for appointment in page.items:
                    link = links.get(appointment.appointment_type_id)
                    if link and due(appointment, now, zone, link.days_before):
                        _request(actor, appointment, link)
                cursor = page.next_cursor
                if not cursor:
                    break
    _schedule(actor, generation, timezone.now() + timedelta(minutes=1))


def _request(actor, appointment, link):
    from .service_api import IntakeService

    try:
        issued = IntakeService().request_form(
            actor=actor,
            appointment_id=appointment.sysid,
            form_id=link.form_id,
            idempotency_key=f"auto:{appointment.sysid}:{link.form_id}",
        )
    except Conflict as exc:
        if exc.code not in ("request_exists", "no_birth_date", "patient_unavailable", "appointment_closed"):
            raise
        return
    except (NotFound, InvalidInput):
        return
    pk = issued.request.sysid
    if messages_active():
        JobService().enqueue(
            actor=actor, job_type=DELIVER, payload=(("request_id", str(pk)),), idempotency_key=f"deliver:{pk}"
        )


def messages_active():
    try:
        return application_state("med_messages")["effective"]
    except KeyError:
        return False


def deliver(*, request_id):
    if not messages_active():
        return
    from skeleton.service_api.registry import service_registry

    services = service_registry().get("io.medvita.messages", ())
    sender = next((cls for cls in services if hasattr(cls, "send_link")), None)
    if sender is None:
        return
    from applications.med_scheduling.service_api import SchedulingService

    row = (
        IntakeRequest.objects.select_for_update()
        .filter(pk=request_id, status=IntakeRequest.Status.PENDING, links_issued=1, deadline__gt=timezone.now())
        .first()
    )
    if not row:
        return
    notice = SchedulingService().appointment_notice(actor=None, appointment_id=row.appointment_id)
    if (
        notice.status not in requesting.SENDABLE
        or notice.patient_id != row.patient_id
        or notice.starts_at <= timezone.now()
    ):
        return
    issued = requesting.issue(None, row)
    if not issued.url:
        return
    sender().send_link(
        actor=None,
        patient_id=row.patient_id,
        kind=KIND,
        url=issued.url,
        expires_at=min(row.deadline, issued.expires_at),
        source_ref=row.pk,
        idempotency_key=str(row.pk),
        appointment_id=row.appointment_id,
    )


def register():
    from skeleton.events.registry import register_consumer
    from skeleton.jobs.registry import JobType, register_job_type

    register_job_type(
        JobType(code=SCAN, handler=scan, payload_schema={"generation": "uuid"}, run_as="actor", owner_app="med_intake")
    )
    register_job_type(
        JobType(
            code=DELIVER,
            handler=deliver,
            payload_schema={"request_id": "uuid"},
            run_as="system",
            owner_app="med_intake",
        )
    )
    register_consumer("med_scheduling.appointment_booked", "med_intake.on_booked", booked, owner_app="med_intake")
    register_consumer("med_scheduling.appointment_rescheduled", "med_intake.on_moved", booked, owner_app="med_intake")
