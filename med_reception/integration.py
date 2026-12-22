"""Registration of the Recepção app in Medvita Core and in the core: links, consumers, jobs, slots and the step.

Everything that runs without a person (the consumers of the schedule's events and the sending of the
check-in link) runs in ``system_context`` of the organization, with ``actor=None``. The check-in
link goes by the Mensagens app when it is active (``send_link``, kind ``med_reception.check_in``),
found in the service registry: this app never imports it.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from .models import CheckIn, Desk

APP_LABEL = "med_reception"
DEVICE_DOMAIN = "med_reception.device"
SEND_JOB = "med_reception.send_links"
KIND = "med_reception.check_in"
# The link goes this long before the appointment, on its day.
LEAD = timedelta(hours=3)
SENDABLE = frozenset({"scheduled", "confirmed"})


# --------------------------------------------------------------------------- the schedule's events


def check_in_row(appointment_id: UUID, patient_id: UUID, starts_at: datetime) -> CheckIn | None:
    """The check-in of an appointment, made on the first event (or arrival) that names it; none without a desk."""
    desk = Desk.objects.order_by("created_at").first()
    if desk is None:
        return None
    row = CheckIn.objects.select_for_update().filter(appointment_id=appointment_id).first()
    if row is None:
        row = CheckIn(
            organization_id=desk.organization_id,
            desk=desk,
            appointment_id=appointment_id,
            patient_id=patient_id,
            starts_at=starts_at,
        )
        row.save()
    elif row.starts_at != starts_at:
        row.starts_at = starts_at
        row.save()
    return row


def on_booked(envelope: Any) -> None:
    """``appointment_booked`` and ``appointment_rescheduled``: the appointment may get its link on its day."""
    data = envelope.data
    try:
        starts_at = datetime.fromisoformat(data["starts_at"])
        patient = UUID(str(data["patient"]))
    except (KeyError, ValueError):
        return
    check_in_row(envelope.record_sysid, patient, starts_at)


def messages_sender() -> Any:
    from skeleton.service_api.registry import service_registry
    from skeleton.system.applications import application_state

    try:
        if not application_state("med_messages")["effective"]:
            return None
    except KeyError:
        return None
    return next((cls for cls in service_registry().get("io.medvita.messages", ()) if hasattr(cls, "send_link")), None)


def send_links() -> None:
    """Every half hour: the link of each appointment that starts within three hours, today, once."""
    from zoneinfo import ZoneInfo

    from applications.med_scheduling.service_api import SchedulingService
    from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound, Unavailable
    from skeleton.service_api.public_links import PublicLinkService

    from .service_api import CHECK_IN_TABLE

    desk = Desk.objects.order_by("created_at").first()
    sender = messages_sender()
    if desk is None or not desk.send_check_in_link or sender is None:
        return
    now = timezone.now()
    rows = CheckIn.objects.select_for_update(skip_locked=True).filter(
        desk=desk, link_id__isnull=True, arrived_at__isnull=True, starts_at__gt=now, starts_at__lte=now + LEAD
    )
    for row in rows.order_by("starts_at")[:200]:
        try:
            notice = SchedulingService().appointment_notice(actor=None, appointment_id=row.appointment_id)
        except NotFound:
            continue
        # The link lives until the end of the appointment's day, on its practice's clock.
        local = now.astimezone(ZoneInfo(notice.timezone))
        end_of_day = local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        if notice.status not in SENDABLE or notice.patient_id != row.patient_id or row.starts_at >= end_of_day:
            continue
        links = PublicLinkService()
        issued = links.issue(
            actor=None, scope="check_in", table_key=CHECK_IN_TABLE, record_id=row.pk, expires_at=end_of_day
        )
        try:
            sender().send_link(
                actor=None,
                patient_id=row.patient_id,
                kind=KIND,
                url=issued.url,
                expires_at=end_of_day,
                source_ref=row.pk,
                idempotency_key=str(row.pk),
                appointment_id=row.appointment_id,
            )
        except (Conflict, Forbidden, InvalidInput, Unavailable):
            # No center, no consent or a failure of the provider: the link is withdrawn; a later run tries again.
            links.revoke(actor=None, link_id=issued.sysid)
            continue
        row.link_id = issued.sysid
        row.sent_at = now
        row.save()


# --------------------------------------------------------------------------- the appointment's button


def can_call(*, actor: Any, appointment_id: UUID) -> bool:
    """``visible`` of "Chamar": who writes the desk, on an appointment whose patient arrived."""
    from applications.med_scheduling.service_api import SchedulingService
    from skeleton.service_api import NotFound

    from .service_api import CALLABLE, ReceptionService

    try:
        if not ReceptionService().desk(actor=actor).writable:
            return False
        appointment = SchedulingService().appointment(actor=actor, appointment_id=appointment_id).appointment
    except NotFound:
        return False
    return appointment.status in CALLABLE


def follows_desk(*, actor: Any, organization_id: UUID) -> bool:
    """``visible`` of the tab "Painel de chamadas" of the agenda: who reads the desk."""
    from .service_api import ReceptionService

    return ReceptionService().follows(actor=actor)


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        SlotContribution(
            slot="med_scheduling.appointment_actions",
            name="med_reception.call",
            owner_app=APP_LABEL,
            label=gettext_lazy("Chamar no painel"),
            # Beside "Atender" (10): whoever attends sees the first two actions of the patient of the turn (#229).
            order=15,
            visible=can_call,
            url_name="med_reception:call",
            method="post",
        ),
        SlotContribution(
            slot="med_scheduling.tabs",
            name="med_reception.panel_tab",
            owner_app=APP_LABEL,
            label=gettext_lazy("Painel de chamadas"),
            order=20,
            visible=follows_desk,
            url_name="med_reception:home",
        ),
    )


def setup_done(*, actor: Any) -> bool:
    from .service_api import ReceptionService

    return ReceptionService().is_set_up(actor=actor)


def register_all() -> None:
    """Called in ``ready()``: the public links, the consumers, the job, the slots, the vocabulary and the step."""
    from applications.med_patients.service_api import SetupStep, register_setup_step
    from skeleton.events.registry import register_consumer
    from skeleton.jobs.periodic import register_periodic
    from skeleton.jobs.registry import JobType, register_job_type
    from skeleton.service_api.public_links import register_public_link
    from skeleton.system.slots import contribute
    from skeleton.web.vocabulary import register_status

    from . import public

    register_public_link("med_reception.panel", public.panel)
    register_public_link("med_reception.kiosk", public.kiosk)
    register_public_link("med_reception.desk_qr", public.desk_qr)
    register_public_link("med_reception.check_in", public.check_in)
    for event in ("med_scheduling.appointment_booked", "med_scheduling.appointment_rescheduled"):
        register_consumer(event, f"med_reception.on_{event.split('_', 2)[-1]}", on_booked, owner_app=APP_LABEL)
    register_job_type(JobType(code=SEND_JOB, handler=send_links, run_as="system", owner_app=APP_LABEL))
    register_periodic(SEND_JOB, SEND_JOB, every=timedelta(minutes=30))
    for item in contributions():
        contribute(item)
    register_status(
        DEVICE_DOMAIN,
        {"active": (gettext_lazy("Ativo"), "success"), "revoked": (gettext_lazy("Revogado"), "neutral")},
    )
    register_setup_step(
        SetupStep(
            "med_reception.desk",
            gettext("Recepção"),
            "med_reception:setup",
            setup_done,
            62,
            description=gettext_lazy("Painel de chamada, totem e check-in por link ou QR code."),
        )
    )
