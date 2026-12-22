"""Reminders of the appointments (#88): planned from the schedule's events, sent by a job at their time.

Everything here runs in ``system_context`` of the organization (an event consumer or a job), with
``actor=None``. The decision of each message is Medvita Core's (``contact_for``), read when the
reminder is planned and again right before the send; the appointment is read again too
(``appointment_notice``), so a reminder of a rescheduled or cancelled appointment never goes.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from skeleton.service_api import Conflict, InvalidInput, NotFound, Unavailable

from . import services
from .backends import OutgoingMessage, backend_for
from .models import Message, MessageCenter, ReminderRule

REMINDER = "med_messages.reminder"
WAITLIST_OFFER = "med_messages.waitlist_offer"
SURVEY = "med_messages.survey"
RETURN = services.RETURN_KIND
CAMPAIGN = services.CAMPAIGN_KIND
NOTICE = services.NOTICE_KIND
SEND_JOB = "med_messages.send"
# The appointments a reminder may still announce.
ACTIVE = frozenset({"scheduled", "confirmed"})
# The usage meter of each channel (ADR 1, "Custo na cobrança"); WhatsApp by the kind's category: the
# notices are utility, the campaigns (#129) marketing.
METERS = {"email": "med_messages.email", "sms": "med_messages.sms"}
# A send that starts a little before its time is fine (the worker's clock); earlier, it waits.
EARLY = timedelta(minutes=1)


def _center() -> MessageCenter | None:
    return MessageCenter.objects.order_by("created_at").first()


def _notice(appointment_id: UUID) -> Any:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        return SchedulingService().appointment_notice(actor=None, appointment_id=appointment_id)
    except NotFound:
        return None


def _contact(patient_id: UUID, *, purpose: str = services.CONTACT_PURPOSE) -> Any:
    from applications.med_patients.service_api import PatientService

    return PatientService().contact_for(actor=None, patient_id=patient_id, purpose=purpose)


def _meter(message: Message, channel: str | None = None) -> str | None:
    channel = channel or message.channel
    if channel == "whatsapp":
        return f"med_messages.whatsapp_{services.category_of(message.kind)}"
    return METERS.get(channel)


def _usage_key(message: Message) -> str:
    return f"message:{message.pk}"


def _count(message: Message, *, actor: Any = None) -> bool:
    """Count the message in its channel's meter; False when the plan's limit is reached.

    ``actor`` is the person of the request that queues a clinic's notice (#184); None in a job.
    """
    from skeleton.service_api.billing import BillingService

    meter = _meter(message)
    if meter is None:
        return True
    try:
        BillingService().record_usage(actor=actor, meter=meter, idempotency_key=_usage_key(message))
    except Conflict:
        return False
    return True


def _give_back(message: Message, channel: str | None = None) -> None:
    """Give back the message's consumption: it will not go (an open period only; a closed one stays)."""
    from skeleton.service_api.billing import BillingService

    meter = _meter(message, channel)
    if meter is None:
        return
    try:
        BillingService().void_usage(actor=None, meter=meter, idempotency_key=_usage_key(message))
    except (NotFound, Conflict, Unavailable, InvalidInput):
        pass


def _enqueue(message: Message, *, attempt: int, run_after: Any, actor: Any = None) -> None:
    from skeleton.service_api.jobs import JobService

    JobService().enqueue(
        actor=actor,
        job_type=SEND_JOB,
        payload=(("message_id", str(message.pk)),),
        idempotency_key=f"send:{message.pk}:{attempt}",
        run_after=run_after,
    )


ANSWER_SCOPE = "answer"
OFFER_SCOPE = "offer"
SURVEY_SCOPE = "survey"
UNSUBSCRIBE_SCOPE = "unsubscribe"
# The answers the appointment's link takes until the start (the core's most): a use is an answer, not a visit.
ANSWER_USES = 100
SCOPES = {WAITLIST_OFFER: OFFER_SCOPE, SURVEY: SURVEY_SCOPE, CAMPAIGN: UNSUBSCRIBE_SCOPE}


def _expires(message: Message, notice: Any) -> Any:
    if message.kind == SURVEY:
        return timezone.now() + timedelta(days=services.SURVEY_DAYS)
    if message.kind == CAMPAIGN:
        return timezone.now() + timedelta(days=services.UNSUBSCRIBE_DAYS)
    return notice.starts_at


def _answer_link(message: Message, notice: Any) -> str:
    """A new link to answer (#89, #90), valid until the start; the previous one is revoked.

    A reminder's link confirms, moves or cancels and works until the start (scope ``answer``, #228), so
    the patient can come back to it; every other link takes one answer. A waitlist offer's accepts or declines
    the freed time (scope ``offer``), both until the start; a survey's (scope ``survey``, #91)
    takes one answer for ``services.SURVEY_DAYS``; a campaign's (scope ``unsubscribe``, #129) stops
    the campaigns for ``services.UNSUBSCRIBE_DAYS``.

    Each attempt issues its own link, since the core returns the token only once; the link of a
    failed attempt never reached the patient. Returns the URL, or "" without a public address.
    """
    from skeleton.service_api.public_links import PublicLinkService

    links = PublicLinkService()
    if message.link_id is not None:
        try:
            links.revoke(actor=None, link_id=message.link_id)
        except NotFound:
            pass
    scope = SCOPES.get(message.kind, ANSWER_SCOPE)
    issued = links.issue(
        actor=None,
        scope=scope,
        table_key="med_messages.message",
        record_id=message.pk,
        expires_at=_expires(message, notice),
        max_uses=ANSWER_USES if scope == ANSWER_SCOPE else 1,
    )
    message.link_id = issued.sysid
    message.save(update_fields={"link_id"})
    return issued.url


def _close(message: Message, status: str, reason: str, *, counted: bool = True) -> None:
    message.status, message.reason = status, reason
    message.save(update_fields={"status", "reason"})
    if counted:
        _give_back(message)


def cancel_pending(appointment_id: UUID, *, keep_starts_at: Any = None) -> int:
    """Cancel the queued reminders of an appointment, but those of ``keep_starts_at``; how many."""
    reason = "rescheduled" if keep_starts_at is not None else "appointment_cancelled"
    rows = Message.objects.select_for_update().filter(
        subject_id=appointment_id, kind=REMINDER, status=Message.Status.QUEUED
    )
    if keep_starts_at is not None:
        rows = rows.exclude(subject_starts_at=keep_starts_at)
    cancelled = 0
    with transaction.atomic():
        for row in rows:
            _close(row, Message.Status.CANCELLED, reason)
            cancelled += 1
    return cancelled


def plan(appointment_id: UUID) -> int:
    """Plan the reminders of an appointment by its schedule's rules; the stale ones are cancelled.

    A reminder whose time has passed is not planned (never sent late). The same appointment, rule
    and start plan one reminder, however many times the event comes. Returns how many were planned.
    """
    center = _center()
    notice = _notice(appointment_id)
    if center is None or notice is None:
        return 0
    if notice.status not in ACTIVE:
        cancel_pending(appointment_id)
        return 0
    cancel_pending(appointment_id, keep_starts_at=notice.starts_at)
    now = timezone.now()
    planned = 0
    rules = ReminderRule.objects.filter(center=center, schedule_id=notice.schedule_id, is_active=True)
    for rule in rules.select_related("template").order_by("-hours_before", "sysid"):
        send_at = services.send_time(notice.starts_at, rule.hours_before)
        key = f"reminder:{appointment_id}:{rule.pk}:{int(notice.starts_at.timestamp())}"
        if send_at <= now or Message.objects.filter(idempotency_key=key).exists():
            continue
        try:
            contact = _contact(notice.patient_id)
        except NotFound:
            return planned
        status, channel, reason = services.decision(contact)
        if status == Message.Status.QUEUED and backend_for(channel) is None:
            status, reason = Message.Status.BLOCKED, "channel_unavailable"
        row = Message(
            organization_id=center.organization_id,
            center=center,
            patient_id=notice.patient_id,
            kind=REMINDER,
            purpose=services.CONTACT_PURPOSE,
            channel=channel,
            status=status,
            reason=reason,
            subject_id=appointment_id,
            idempotency_key=key,
            rule=rule,
            template=rule.template,
            subject_starts_at=notice.starts_at,
            send_at=send_at,
        )
        with transaction.atomic():
            row.save()
            if row.status == Message.Status.QUEUED:
                # The consumption is counted in the transaction that enqueues the send (ADR 1).
                if _count(row):
                    _enqueue(row, attempt=0, run_after=send_at)
                else:
                    _close(row, Message.Status.BLOCKED, "quota_exceeded", counted=False)
        planned += 1
    return planned


def _stale(row: Message, notice: Any, now: Any) -> str:
    """Why the subject of the message no longer stands, read right before the send; "" when it does."""
    if row.kind == CAMPAIGN:
        return "" if row.campaign is not None and row.campaign.status != "cancelled" else "campaign_cancelled"
    if row.kind == SURVEY:
        if notice is None or notice.status != "completed":
            return "appointment_cancelled"
        return "" if row.survey_rule is not None and row.survey_rule.is_active else "survey_off"
    if row.kind == WAITLIST_OFFER:
        from .waitlist import still_offered

        if notice is None or notice.starts_at <= now:
            return "too_late"
        return "" if still_offered(row) else "offer_closed"
    if notice is None or notice.status not in ACTIVE:
        return "appointment_cancelled"
    if notice.starts_at != row.subject_starts_at:
        return "rescheduled"
    if notice.starts_at <= now:
        return "too_late"
    if row.rule is not None and not row.rule.is_active:
        return "rule_inactive"
    return ""


def send(message_id: UUID, *, link_values: dict[str, str] | None = None) -> str:
    """Send one queued reminder or waitlist offer, deciding again: its subject and the patient's consent.

    Returns the situation of the message afterwards. A transient error of the provider tries again
    later, up to ``services.MAX_ATTEMPTS``; any other fails the message for good and gives back its
    consumption. The text of a clinic's notice (#184) is wiped once the message leaves the queue.
    """
    row = (
        Message.objects.select_for_update(of=("self",))
        .select_related("rule", "survey_rule", "template", "campaign")
        .filter(pk=message_id)
        .first()
    )
    if row is None or row.status != Message.Status.QUEUED or row.template is None:
        return row.status if row is not None else ""
    try:
        return _send(row, link_values=link_values)
    finally:
        if row.notice_text and row.status != Message.Status.QUEUED:
            row.notice_text = ""
            row.save(update_fields={"notice_text"})


def _revealed(value: Any) -> str:
    """The text of an ``AppSecretField``: a sealed secret decrypted, the empty text as it is."""
    return value.reveal() if value and not isinstance(value, str) else ""


def _send(row: Message, *, link_values: dict[str, str] | None = None) -> str:
    now = timezone.now()
    if row.send_at is not None and row.send_at - EARLY > now:
        return row.status
    if link_values is not None:
        notice, values, stale = None, link_values, ""
    elif row.kind == RETURN:
        from .returns import standing

        notice, values, stale = standing(row)
    elif row.kind == CAMPAIGN:
        # A campaign has no appointment: its only placeholder is the unsubscribe link, made below.
        notice, values, stale = None, {}, _stale(row, None, now)
    elif row.kind == NOTICE:
        # Another app's notice (#184): its text is the only placeholder, and nothing else is read.
        text = _revealed(row.notice_text)
        notice, values, stale = None, {"aviso": text}, "" if text else "notice_gone"
    else:
        notice = _notice(row.subject_id) if row.subject_id else None
        stale = _stale(row, notice, now)
        values = services.notice_values(notice) if not stale else {}
    if stale:
        _close(row, Message.Status.CANCELLED, stale)
        return row.status
    try:
        contact = _contact(row.patient_id, purpose=row.purpose)
    except NotFound:
        _close(row, Message.Status.BLOCKED, "anonymized")
        return row.status
    status, channel, reason = services.decision(contact)
    if status != Message.Status.QUEUED:
        _close(row, Message.Status.BLOCKED, reason)
        return row.status
    backend = backend_for(channel)
    if backend is None:
        _close(row, Message.Status.BLOCKED, "channel_unavailable")
        return row.status
    if channel != row.channel:
        # A new preferred channel: the consumption moves to its meter.
        _give_back(row)
        row.channel = channel
        row.save(update_fields={"channel"})
        if not _count(row):
            _close(row, Message.Status.BLOCKED, "quota_exceeded", counted=False)
            return row.status
    link_field = "descadastro" if row.kind == CAMPAIGN else "link"
    if link_values is None and link_field in services.template_fields(row.template.body):
        values[link_field] = _answer_link(row, notice)
        if not values[link_field]:
            row.attempts += 1
            row.status, row.reason, row.last_error = Message.Status.FAILED, "link_unavailable", "link_unavailable"
            row.save(update_fields={"status", "reason", "attempts", "last_error"})
            _give_back(row)
            return row.status
    if row.kind == NOTICE and channel == "whatsapp":
        values["aviso"] = services.notice_variable(values["aviso"])
    text, variables = services.render(row.template.body, values)
    result = backend.send(
        message=OutgoingMessage(
            message_id=row.pk,
            channel=channel,
            to=contact.phone if channel == "whatsapp" else contact.email,
            template=row.template.whatsapp_template,
            variables=variables,
            text=text,
            subject=row.template.name if link_values is not None else _subject(row, notice),
        )
    )
    row.attempts += 1
    if result.ok:
        row.status, row.sent_at, row.provider_id, row.last_error = Message.Status.SENT, now, result.provider_id, ""
        row.save(update_fields={"status", "sent_at", "provider_id", "last_error", "attempts"})
        return row.status
    row.last_error = result.error if result.error in services.REASONS else "provider_error"
    if row.last_error in services.TRANSIENT_ERRORS and row.attempts < services.MAX_ATTEMPTS:
        if link_values is not None:
            # Roll back consumption and let the source job issue a fresh URL on retry.
            raise Conflict("retry_link")
        row.save(update_fields={"attempts", "last_error"})
        _enqueue(row, attempt=row.attempts, run_after=now + services.retry_delay(row.attempts))
        return row.status
    row.status, row.reason = Message.Status.FAILED, row.last_error
    row.save(update_fields={"status", "reason", "attempts", "last_error"})
    _give_back(row)
    return row.status


def _subject(row: Message, notice: Any) -> str:
    """The e-mail's subject: the clinic and the kind; a campaign's is the clinic only (its name is the clinic's)."""
    if row.kind == CAMPAIGN:
        return row.campaign.clinic_name or str(services.CAMPAIGN_SUBJECT)
    if row.kind == NOTICE:
        return str(services.KINDS[NOTICE])
    return f"{notice.clinic_name}: {services.KINDS[row.kind]}"


def on_appointment_changed(envelope: Any) -> None:
    """``appointment_booked`` and ``appointment_rescheduled``: plan the reminders of the appointment's time."""
    plan(envelope.record_sysid)


def on_appointment_cancelled(envelope: Any) -> None:
    """``appointment_cancelled`` (also the old appointment of a move to another schedule): nothing goes."""
    cancel_pending(envelope.record_sysid)


def send_job(*, message_id: Any) -> None:
    """The job ``med_messages.send``: one message, in the transaction of the job."""
    send(UUID(str(message_id)))
