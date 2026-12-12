"""The freed time offered to the waitlist (#90): one patient at a time, in the order of the list.

A cancellation (``appointment_cancelled``) offers its time to the first waiting patient Medvita
Core lists for it (``waitlist_offer_candidates``: only with the schedule's option on, the time still
free and in the future). Each offer is a message with a link valid until the start. Without an
answer within ``OFFER_WINDOW``, or with "Não quero", the next patient gets the offer; an offer still
open can still be accepted, and the first to accept takes the time (``book_from_waitlist_by_patient``),
the others see "horário já ocupado". Everything runs in ``system_context`` with ``actor=None``.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from skeleton.service_api import Conflict, NotFound

from . import services
from .backends import backend_for
from .models import Message, MessageTemplate
from .reminders import WAITLIST_OFFER, _center, _close, _contact, _count, _enqueue, _notice

OFFER_JOB = "med_messages.offer_next"
# How long one patient has the time to themself before the next one is offered it too.
OFFER_WINDOW = timedelta(hours=2)


def candidates(appointment_id: UUID) -> tuple[Any, ...]:
    """The waiting patients Medvita Core lists for a cancelled time, in its order; () when none or off."""
    from applications.med_scheduling.service_api import SchedulingService

    try:
        return SchedulingService().waitlist_offer_candidates(actor=None, appointment_id=appointment_id)
    except (NotFound, Conflict):
        return ()


def still_offered(row: Message) -> bool:
    """Whether the time of an offer is still free for its waitlist entry."""
    return any(item.entry_id == row.waitlist_entry_id for item in candidates(row.subject_id))


def _schedule_next(row: Message) -> None:
    from skeleton.service_api.jobs import JobService

    JobService().enqueue(
        actor=None,
        job_type=OFFER_JOB,
        payload=(("message_id", str(row.pk)),),
        idempotency_key=f"offer-next:{row.pk}",
        run_after=timezone.now() + OFFER_WINDOW,
    )


def offer_next(appointment_id: UUID) -> Message | None:
    """Offer a freed time to the next waiting patient not offered it yet; the queued offer, or None.

    A patient whose consent or channel does not allow the message is recorded as "Não enviada" and
    skipped. Without a waitlist template, a center or a candidate, nothing happens.
    """
    center = _center()
    if center is None:
        return None
    template = MessageTemplate.objects.filter(center=center, kind=WAITLIST_OFFER).order_by("name", "sysid").first()
    listed = candidates(appointment_id)
    if template is None or not listed:
        return None
    offered = set(
        Message.objects.filter(subject_id=appointment_id, kind=WAITLIST_OFFER).values_list(
            "waitlist_entry_id", flat=True
        )
    )
    now = timezone.now()
    for item in listed:
        if item.entry_id in offered:
            continue
        try:
            contact = _contact(item.patient_id)
        except NotFound:
            continue
        status, channel, reason = services.decision(contact)
        if status == Message.Status.QUEUED and backend_for(channel) is None:
            status, reason = Message.Status.BLOCKED, "channel_unavailable"
        row = Message(
            organization_id=center.organization_id,
            center=center,
            patient_id=item.patient_id,
            kind=WAITLIST_OFFER,
            purpose=services.CONTACT_PURPOSE,
            channel=channel,
            status=status,
            reason=reason,
            subject_id=appointment_id,
            idempotency_key=f"offer:{appointment_id}:{item.entry_id}",
            template=template,
            subject_starts_at=item.starts_at,
            send_at=now,
            waitlist_entry_id=item.entry_id,
        )
        with transaction.atomic():
            row.save()
            if row.status == Message.Status.QUEUED and not _count(row):
                _close(row, Message.Status.BLOCKED, "quota_exceeded", counted=False)
            if row.status == Message.Status.QUEUED:
                _enqueue(row, attempt=0, run_after=now)
                _schedule_next(row)
                return row
    return None


def on_appointment_cancelled(envelope: Any) -> None:
    """``appointment_cancelled``: offer the freed time to the waitlist, when the schedule allows."""
    offer_next(envelope.record_sysid)


def offer_next_job(*, message_id: Any) -> None:
    """The job ``med_messages.offer_next``: the window of an offer closed; the next patient, if it is the latest."""
    row = Message.objects.filter(pk=UUID(str(message_id)), kind=WAITLIST_OFFER).first()
    if row is None:
        return
    # The blocked messages of a round are saved with the offer that went, in its transaction.
    latest = (
        Message.objects.filter(subject_id=row.subject_id, kind=WAITLIST_OFFER)
        .exclude(status=Message.Status.BLOCKED)
        .order_by("-created_at", "-sysid")
        .first()
    )
    if latest is not None and latest.pk == row.pk and _notice(row.subject_id) is not None:
        offer_next(row.subject_id)
