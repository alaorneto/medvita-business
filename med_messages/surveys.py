"""The satisfaction survey (#91): queued when an appointment is completed, by the schedule's survey.

``appointment_completed`` queues one survey per appointment (key ``survey:<appointment>``) when the
schedule has its survey on, to go ``hours_after`` later, through the same send job as the reminders:
the send reads again that the appointment is completed, the survey still on and the patient's
consent. Everything runs in ``system_context`` with ``actor=None``.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from skeleton.service_api import NotFound

from . import services
from .backends import backend_for
from .models import Message, SurveyRule
from .reminders import SURVEY, _center, _close, _contact, _count, _enqueue, _notice


def plan_survey(appointment_id: UUID) -> Message | None:
    """Queue the survey of a completed appointment; None without a survey on or once it exists."""
    center = _center()
    notice = _notice(appointment_id)
    if center is None or notice is None or notice.status != "completed":
        return None
    rule = (
        SurveyRule.objects.filter(center=center, schedule_id=notice.schedule_id, is_active=True)
        .select_related("template")
        .first()
    )
    key = f"survey:{appointment_id}"
    if rule is None or Message.objects.filter(idempotency_key=key).exists():
        return None
    try:
        contact = _contact(notice.patient_id)
    except NotFound:
        return None
    status, channel, reason = services.decision(contact)
    if status == Message.Status.QUEUED and backend_for(channel) is None:
        status, reason = Message.Status.BLOCKED, "channel_unavailable"
    send_at = timezone.now() + timedelta(hours=rule.hours_after)
    row = Message(
        organization_id=center.organization_id,
        center=center,
        patient_id=notice.patient_id,
        kind=SURVEY,
        purpose=services.CONTACT_PURPOSE,
        channel=channel,
        status=status,
        reason=reason,
        subject_id=appointment_id,
        idempotency_key=key,
        survey_rule=rule,
        template=rule.template,
        subject_starts_at=notice.starts_at,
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


def on_appointment_completed(envelope: Any) -> None:
    """``appointment_completed``: the schedule's survey, when it is on."""
    plan_survey(envelope.record_sysid)
