"""The return notice (#128): on the day of a return the physician asked for, the patient is told to book it.

``return_requested`` of Medvita Core plans one notice per request (key ``return:<request>``) for
``NOTICE_HOUR`` of the target day, in the clinic's time zone, through the same send job as the
reminders. Right before the send, ``return_notice`` is read again: a return already booked, or an
appointment to come in the same schedule, cancels the notice (``already_booked``), and a request
dismissed or gone cancels it too (``return_closed``). The text says only the day, the professional,
the clinic and its phone, never the reason of the return. Everything runs in ``system_context``
with ``actor=None``.
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from skeleton.service_api import NotFound

from . import services
from .backends import backend_for
from .models import Message, MessageTemplate
from .reminders import RETURN, _center, _close, _contact, _count, _enqueue, _notice

# The hour of the target day the notice goes, in the clinic's time zone.
NOTICE_HOUR = 9


def _return(request_id: UUID) -> Any:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        return SchedulingService().return_notice(actor=None, request_id=request_id)
    except NotFound:
        return None


def notice_time(target: date, zone: str, now: datetime) -> datetime | None:
    """When the notice of a return for ``target`` goes: ``NOTICE_HOUR`` of that day, or now later that day.

    None for a day already past: a notice never goes late.
    """
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(zone or "America/Sao_Paulo")
    if target < now.astimezone(tz).date():
        return None
    return max(datetime.combine(target, time(NOTICE_HOUR), tzinfo=tz), now)


def plan_return(request_id: UUID) -> Message | None:
    """Queue the notice of a return asked for; None when it is booked, closed, past or already queued."""
    center = _center()
    request = _return(request_id)
    if center is None or request is None or request.status != "open" or request.has_appointment:
        return None
    key = f"return:{request_id}"
    if Message.objects.filter(idempotency_key=key).exists():
        return None
    origin = _notice(request.origin_id)
    template = MessageTemplate.objects.filter(center=center, kind=RETURN).order_by("created_at", "sysid").first()
    if origin is None or template is None:
        return None
    send_at = notice_time(request.target_date, origin.timezone, timezone.now())
    if send_at is None:
        return None
    try:
        contact = _contact(request.patient_id)
    except NotFound:
        return None
    status, channel, reason = services.decision(contact)
    if status == Message.Status.QUEUED and backend_for(channel) is None:
        status, reason = Message.Status.BLOCKED, "channel_unavailable"
    row = Message(
        organization_id=center.organization_id,
        center=center,
        patient_id=request.patient_id,
        kind=RETURN,
        purpose=services.CONTACT_PURPOSE,
        channel=channel,
        status=status,
        reason=reason,
        subject_id=request_id,
        idempotency_key=key,
        template=template,
        send_at=send_at,
    )
    with transaction.atomic():
        row.save()
        if row.status == Message.Status.QUEUED:
            if _count(row):
                _enqueue(row, attempt=0, run_after=send_at)
            else:
                _close(row, Message.Status.BLOCKED, "quota_exceeded", counted=False)
    return row


def standing(row: Message) -> tuple[Any, dict[str, str], str]:
    """Read right before the send: the origin's notice, the placeholder values and why it no longer stands.

    The values are those of the appointment that asked for the return, with ``data`` as the target day.
    """
    request = _return(row.subject_id)
    if request is None or request.status != "open":
        return None, {}, "return_closed"
    if request.has_appointment:
        return None, {}, "already_booked"
    origin = _notice(request.origin_id)
    if origin is None:
        return None, {}, "return_closed"
    values = services.notice_values(origin)
    values["data"] = request.target_date.strftime("%d/%m/%Y")
    return origin, values, ""


def on_return_requested(envelope: Any) -> None:
    """``med_scheduling.return_requested``: the notice of the return, for its day."""
    plan_return(envelope.record_sysid)
