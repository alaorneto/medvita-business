"""The campaigns (#129): one template to a ready-made segment, at a time, only to who consented to marketing.

A campaign is scheduled by the clinic's manager (``MessagesService.schedule_campaign``) and run by the
job ``med_messages.campaign_run`` at its time, one page of Medvita Core's list at a time: the
birthdays of the day or of the month (``PatientService.birthday_patients``) or the patients inactive
for N months (``SchedulingService.inactive_patients``). Those lists are registry and schedule data
only, never the record. Each patient gets one message (key ``campaign:<campaign>:<patient>``),
decided by ``contact_for`` with the app's own purpose ``med_messages.marketing``: without it, nothing
goes. The send goes through the same job as the reminders, which reads the consent again, so an
unsubscribe holds at once for what is still queued. Everything here runs in ``system_context`` with
``actor=None``.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from skeleton.service_api import NotFound

from . import services
from .backends import backend_for
from .models import Campaign, Message
from .reminders import _close, _contact, _count, _enqueue

RUN_JOB = "med_messages.campaign_run"
PAGE_SIZE = 100


def enqueue_run(campaign: Campaign, *, run_after: datetime, actor: Any = None) -> None:
    """The job that reads the next page of the campaign's segment (``pages`` already read).

    The manager who schedules it enqueues the first page (``actor``); the job runs as the system
    either way (``run_as="system"``), and enqueues the next pages itself.
    """
    from skeleton.service_api.jobs import JobService

    JobService().enqueue(
        actor=actor,
        job_type=RUN_JOB,
        payload=(("campaign_id", str(campaign.pk)),),
        idempotency_key=f"campaign:{campaign.pk}:{campaign.pages}",
        run_after=run_after,
    )


def segment_day(campaign: Campaign) -> Any:
    """The send's day on the clinic's clock, the day the segment is read for."""
    from zoneinfo import ZoneInfo

    return campaign.send_at.astimezone(ZoneInfo(campaign.timezone or "America/Sao_Paulo")).date()


def _page(campaign: Campaign) -> Any:
    """One page of the segment's patients (ids only), from Medvita Core, as a system task."""
    query = services.segment_query(campaign.segment, campaign.inactive_months, segment_day(campaign))
    cursor = campaign.cursor or None
    if campaign.segment == "inactive":
        from applications.med_scheduling.service_api import SchedulingService

        return SchedulingService().inactive_patients(actor=None, cursor=cursor, page_size=PAGE_SIZE, **query)
    from applications.med_patients.service_api import PatientService

    return PatientService().birthday_patients(actor=None, cursor=cursor, page_size=PAGE_SIZE, **query)


def _message(campaign: Campaign, patient_id: UUID, now: datetime) -> Message | None:
    """The campaign's message to one patient, decided by the marketing consent; None once it exists."""
    key = f"campaign:{campaign.pk}:{patient_id}"
    if Message.objects.filter(idempotency_key=key).exists():
        return None
    try:
        contact = _contact(patient_id, purpose=services.MARKETING_PURPOSE)
    except NotFound:
        return None
    status, channel, reason = services.decision(contact)
    if status == Message.Status.QUEUED and backend_for(channel) is None:
        status, reason = Message.Status.BLOCKED, "channel_unavailable"
    row = Message(
        organization_id=campaign.organization_id,
        center_id=campaign.center_id,
        patient_id=patient_id,
        kind=services.CAMPAIGN_KIND,
        purpose=services.MARKETING_PURPOSE,
        channel=channel,
        status=status,
        reason=reason,
        subject_id=campaign.pk,
        idempotency_key=key,
        campaign=campaign,
        template_id=campaign.template_id,
        send_at=now,
    )
    with transaction.atomic():
        row.save()
        if row.status == Message.Status.QUEUED:
            # Marketing has its own meter (``med_messages.whatsapp_marketing``), counted as it is queued.
            if _count(row):
                _enqueue(row, attempt=0, run_after=now)
            else:
                _close(row, Message.Status.BLOCKED, "quota_exceeded", counted=False)
    return row


def run(campaign_id: UUID) -> str:
    """Read one page of the campaign's segment and queue its messages; the next page is another job.

    A cancelled or finished campaign does nothing; one whose time has not come waits. Returns the
    campaign's situation afterwards.
    """
    campaign = Campaign.objects.select_for_update().filter(pk=campaign_id).first()
    if campaign is None or campaign.status in (Campaign.Status.CANCELLED, Campaign.Status.DONE):
        return campaign.status if campaign is not None else ""
    now = timezone.now()
    if campaign.send_at - timedelta(minutes=1) > now:
        return campaign.status
    page = _page(campaign)
    for patient_id in page.items:
        _message(campaign, patient_id, now)
    campaign.pages += 1
    campaign.cursor = page.next_cursor or ""
    campaign.status = Campaign.Status.RUNNING if page.next_cursor else Campaign.Status.DONE
    campaign.save(update_fields={"pages", "cursor", "status"})
    if page.next_cursor:
        enqueue_run(campaign, run_after=now)
    return campaign.status


def cancel(campaign: Campaign) -> int:
    """Stop a campaign: no page is read again and its queued messages are cancelled; how many."""
    campaign.status = Campaign.Status.CANCELLED
    campaign.save(update_fields={"status"})
    cancelled = 0
    for row in Message.objects.select_for_update().filter(campaign=campaign, status=Message.Status.QUEUED):
        _close(row, Message.Status.CANCELLED, "campaign_cancelled")
        cancelled += 1
    return cancelled


def run_job(*, campaign_id: Any) -> None:
    """The job ``med_messages.campaign_run``: one page of a campaign, in the transaction of the job."""
    run(UUID(str(campaign_id)))
