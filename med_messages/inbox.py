"""The patients' conversations with the clinic (#120): the receipt, the sends and the retention.

The receipt runs in the job of Meta's webhook (``deliveries.status_job``), in ``system_context`` of
the organization: each message the patient sent is recorded once, by the provider's id, in the
conversation of the number that sent it. The conversation is tied to the patient Medvita Core
recognizes by the number (``PatientService.recognize_phone``), or to nobody; the attendant sees
which. The answers of the clinic and of the assistant (#127) go by a job of their own, as the
reminders do: a free message inside the 24-hour window, or the approved template outside it.

A file the patient sends (#211) is downloaded by the media job, through the WhatsApp backend,
and kept as the core's attachment of its message (``FileService.attach`` without a person); only
Meta's media id and a code of what became of it stay on the message. The file goes with the text
past the retention.

Nothing of the text, the number or the provider's answer goes to a log, an event or an error.
"""

from __future__ import annotations

import io
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.db import IntegrityError, transaction
from django.utils import timezone

from skeleton.service_api import Conflict, InvalidInput, NotFound, Unavailable

from . import services
from .backends import DELIVERY_STATUSES, InboundMessage, OutgoingMessage, ProviderEvent, SessionMessage, backend_for
from .models import Conversation, ConversationForward, ConversationMessage, Inbox

SEND_JOB = "med_messages.send_conversation"
RETENTION_JOB = "med_messages.conversation_retention"
MEDIA_JOB = "med_messages.fetch_media"
MESSAGE_TABLE = "med_messages.conversationmessage"
# The largest file a conversation keeps (#211): Meta's own limit for an audio or a video. The
# core's ``SKELETON_UPLOAD_MAX_BYTES`` (10 MiB by default) caps it too.
MEDIA_MAX_BYTES = 16 * 1024 * 1024
# The types a conversation keeps, by the ``mime_type`` Meta gives, with the extension of the file's
# name; the core proves the type again by the content (``AttachmentPolicy`` of the message).
MEDIA_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "application/pdf": ".pdf",
    "audio/ogg": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/aac": ".aac",
    "audio/amr": ".amr",
    "audio/mp4": ".m4a",
    "video/mp4": ".mp4",
    "video/3gpp": ".3gp",
}
MEDIA_TYPES = tuple(MEDIA_EXTENSIONS)
# What became of the file of a message: waiting for the job, kept, or why not (never tried again),
# and removed past the retention.
MEDIA_PENDING, MEDIA_STORED, MEDIA_REMOVED = "pending", "stored", "removed"
MEDIA_STATUSES = frozenset(
    {MEDIA_PENDING, MEDIA_STORED, "too_large", "unsupported", "quota_exceeded", "failed", MEDIA_REMOVED}
)
# Meta takes a free message only within 24 hours of the patient's last one.
WINDOW = timedelta(hours=24)
# The conversations are kept two years after their last message (``docs/compliance.md``).
RETENTION = timedelta(days=730)
TEMPLATE_METER = "med_messages.whatsapp_utility"
RANK = {status: position for position, status in enumerate(DELIVERY_STATUSES, start=1)}


def window_open(conversation: Conversation, now: datetime | None = None) -> bool:
    """Whether a free message may go: the patient wrote in the last 24 hours."""
    now = now or timezone.now()
    return conversation.last_inbound_at is not None and conversation.last_inbound_at > now - WINDOW


def end_forward(row: ConversationForward, *, returned: bool = False, note: str = "") -> None:
    """The professional no longer has the conversation (#228): given back, passed on, taken over or over."""
    row.ended_at, row.returned, row.return_note = timezone.now(), returned, note
    row.save(update_fields={"ended_at", "returned", "return_note"})


def _inbox() -> Inbox | None:
    return Inbox.objects.order_by("created_at").first()


def _recognize(phone: str) -> UUID | None:
    from applications.med_patients.service_api import PatientService

    try:
        return PatientService().recognize_phone(actor=None, phone=phone)
    except (InvalidInput, NotFound, Unavailable):
        return None


def _conversation_for(inbox: Inbox, item: InboundMessage) -> Conversation:
    """The conversation of the number, locked; a new one is tied to the patient the number is."""
    found = Conversation.objects.select_for_update().filter(phone=item.phone).first()
    if found is not None:
        return found
    row = Conversation(
        organization_id=inbox.organization_id,
        inbox=inbox,
        phone=item.phone,
        contact_name=item.name,
        patient_id=_recognize(item.phone),
        last_message_at=item.at,
    )
    try:
        with transaction.atomic():
            row.save()
    except IntegrityError:
        return Conversation.objects.select_for_update().get(phone=item.phone)
    return row


def receive(messages: Iterable[InboundMessage]) -> int:
    """Record the patients' messages of a webhook call; returns how many were new.

    The same message again (Meta's retries) changes nothing. A resolved conversation opens again
    with the patient's message, and the assistant (#127) answers when the inbox has it on.
    """
    from . import booking

    inbox = _inbox()
    if inbox is None:
        return 0
    new = 0
    for item in messages:
        with transaction.atomic():
            if ConversationMessage.objects.filter(provider_id=item.provider_id).exists():
                continue
            conversation = _conversation_for(inbox, item)
            row = ConversationMessage(
                organization_id=inbox.organization_id,
                conversation=conversation,
                direction=ConversationMessage.Direction.INBOUND,
                kind=item.kind,
                text=item.text,
                media_type=item.media_type,
                media_id=item.media_id,
                media_status=MEDIA_PENDING if item.media_id else "",
                choice=item.choice,
                status=ConversationMessage.Status.RECEIVED,
                provider_id=item.provider_id,
                at=item.at,
            )
            try:
                with transaction.atomic():
                    row.save()
            except IntegrityError:
                continue
            if row.media_id:
                _enqueue_media(row)
            if conversation.last_inbound_at is None or item.at > conversation.last_inbound_at:
                conversation.last_inbound_at = item.at
            conversation.last_message_at = max(conversation.last_message_at, item.at)
            conversation.unread += 1
            if item.name:
                conversation.contact_name = item.name
            if conversation.patient_id is None:
                conversation.patient_id = _recognize(conversation.phone)
            if conversation.status == Conversation.Status.RESOLVED:
                conversation.status = Conversation.Status.OPEN
                conversation.assistant_step, conversation.assistant_offer = "", []
                # A new subject starts at the reception: who had the resolved one reads it no more.
                for forward in ConversationForward.objects.filter(conversation=conversation, ended_at__isnull=True):
                    end_forward(forward)
            if conversation.waiting_since is None:
                conversation.waiting_since = item.at
            conversation.save()
            if inbox.booking_assistant and conversation.assignee_id is None:
                booking.answer(conversation, row)
                if conversation.assistant_step != "handoff":
                    # The assistant answered: nobody of the clinic is waited for.
                    conversation.waiting_since = None
                    conversation.save(update_fields={"waiting_since"})
            new += 1
    return new


def apply_statuses(events: Iterable[ProviderEvent]) -> int:
    """What Meta says of the answers sent (#126): kept at the most advanced, as for the reminders."""
    events = sorted(events, key=lambda event: (event.at, RANK.get(event.status, 0)))
    ids = {event.provider_id for event in events if event.provider_id}
    if not ids:
        return 0
    changed: dict[Any, ConversationMessage] = {}
    with transaction.atomic():
        rows = {
            row.provider_id: row
            for row in ConversationMessage.objects.select_for_update()
            .filter(direction=ConversationMessage.Direction.OUTBOUND, provider_id__in=ids, status__in=tuple(RANK))
            .order_by("sysid")
        }
        for event in events:
            row = rows.get(event.provider_id)
            if row is None or row.status not in RANK:
                continue
            if event.status == "failed":
                if row.status != ConversationMessage.Status.SENT:
                    continue
                row.status, row.error = ConversationMessage.Status.FAILED, event.error or "provider_error"
            elif RANK.get(event.status, 0) > RANK[row.status]:
                row.status = event.status
                if row.delivered_at is None:
                    row.delivered_at = event.at
                if event.status == ConversationMessage.Status.READ:
                    row.read_at = event.at
            else:
                continue
            changed[row.pk] = row
        for row in changed.values():
            row.save(update_fields={"status", "error", "delivered_at", "read_at"})
    return len(changed)


# ------------------------------------------------------------------------------- media (#211)


def _enqueue_media(row: ConversationMessage) -> None:
    from skeleton.service_api.jobs import JobService

    JobService().enqueue(
        actor=None,
        job_type=MEDIA_JOB,
        payload=(("message_id", str(row.pk)),),
        idempotency_key=f"media:{row.pk}",
    )


def media_limit() -> int:
    """The largest file kept: the app's limit, or the core's upload limit when smaller."""
    from django.conf import settings

    return min(MEDIA_MAX_BYTES, int(getattr(settings, "SKELETON_UPLOAD_MAX_BYTES", MEDIA_MAX_BYTES)))


def media_filename(row: ConversationMessage, extension: str) -> str:
    """The name of the kept file: the message's code, never the name the patient's file had."""
    return f"midia-{row.pk.hex[:12]}{extension}"


def _media_done(row: ConversationMessage, status: str) -> str:
    row.media_status = status
    row.save(update_fields={"media_status", "attachment_id"})
    return status


def fetch_media(message_id: UUID) -> str:
    """Download the file of one patient's message and attach it to the message, once.

    Runs in the job's transaction, with the message locked: a second run finds it no longer
    pending and does nothing. A file too large, of a type the inbox does not keep, or that Meta
    refused gets only its code; a network failure raises, and the core's job tries again.
    """
    from skeleton.service_api.files import FileService

    with transaction.atomic():
        row = (
            ConversationMessage.objects.select_for_update()
            .filter(pk=message_id, direction=ConversationMessage.Direction.INBOUND)
            .first()
        )
        if row is None or row.media_status != MEDIA_PENDING or not row.media_id or row.redacted_at is not None:
            return row.media_status if row is not None else ""
        backend = backend_for("whatsapp")
        fetch = getattr(backend, "fetch_media", None)
        if fetch is None:
            return _media_done(row, "failed")
        limit = media_limit()
        found = fetch(media_id=row.media_id, max_bytes=limit)
        if found.error:
            return _media_done(row, "too_large" if found.error == "too_large" else "failed")
        if len(found.content) > limit:
            return _media_done(row, "too_large")
        extension = MEDIA_EXTENSIONS.get(found.mime_type.split(";", 1)[0].strip().lower())
        if extension is None or not found.content:
            return _media_done(row, "unsupported")
        try:
            with transaction.atomic():
                attached = FileService().attach(
                    actor=None,
                    table_key=MESSAGE_TABLE,
                    record_id=row.pk,
                    filename=media_filename(row, extension),
                    stream=io.BytesIO(found.content),
                )
        except InvalidInput:
            # The size was checked above: the content is not the type Meta said, or not one kept.
            return _media_done(row, "unsupported")
        except Conflict as error:
            if error.code == "storage_changed":
                raise  # The organization's storage moved under the upload: the job tries again.
            return _media_done(row, "quota_exceeded" if error.code == "quota_exceeded" else "failed")
        row.attachment_id = attached.sysid
        return _media_done(row, MEDIA_STORED)


def media_job(*, message_id: Any) -> None:
    """The job ``med_messages.fetch_media``: the file of one patient's message."""
    fetch_media(UUID(str(message_id)))


def _release_media(row: ConversationMessage) -> None:
    """Past the retention, the file goes with the text: soft deleted, its bytes purged by ``files.purge``.

    The job removes the attachment's current revision (``expected_revision=None``, skeleton#1465):
    it reads no attachment through the core, and the antivirus scan changes the revision.
    """
    from skeleton.service_api.files import FileService

    if row.attachment_id is not None:
        try:
            with transaction.atomic():
                FileService().remove(actor=None, attachment_id=row.attachment_id, expected_revision=None)
        except NotFound:
            pass  # Already removed.
        row.media_status = MEDIA_REMOVED
    row.media_id = ""


# ------------------------------------------------------------------------------- sends


def queue(
    conversation: Conversation,
    *,
    kind: str,
    text: str,
    author_id: Any = None,
    options: tuple[tuple[str, str, str], ...] = (),
    idempotency_key: str = "",
    actor: Any = None,
) -> ConversationMessage:
    """An answer of the clinic or of the assistant, queued for the send job in the same transaction."""
    now = timezone.now()
    row = ConversationMessage(
        organization_id=conversation.organization_id,
        conversation=conversation,
        direction=ConversationMessage.Direction.OUTBOUND,
        kind=kind,
        text=text,
        options=[list(option) for option in options],
        status=ConversationMessage.Status.QUEUED,
        author_id=author_id,
        at=now,
        idempotency_key=idempotency_key,
    )
    row.save()
    conversation.last_message_at = max(conversation.last_message_at, now)
    if kind != ConversationMessage.Kind.ASSISTANT:
        conversation.waiting_since = None  # A person of the clinic answered (#228).
    conversation.save(update_fields={"last_message_at", "waiting_since"})
    _enqueue(row, attempt=0, run_after=None, actor=actor)
    return row


def _enqueue(row: ConversationMessage, *, attempt: int, run_after: Any, actor: Any = None) -> None:
    from skeleton.service_api.jobs import JobService

    JobService().enqueue(
        actor=actor,
        job_type=SEND_JOB,
        payload=(("message_id", str(row.pk)),),
        idempotency_key=f"conversation:{row.pk}:{attempt}",
        run_after=run_after,
    )


def usage_key(row: ConversationMessage) -> str:
    return f"conversation:{row.pk}"


def _give_back(row: ConversationMessage) -> None:
    from skeleton.service_api.billing import BillingService

    if row.kind != ConversationMessage.Kind.TEMPLATE:
        return
    try:
        BillingService().void_usage(actor=None, meter=TEMPLATE_METER, idempotency_key=usage_key(row))
    except (NotFound, Conflict, Unavailable, InvalidInput):
        pass


def _fail(row: ConversationMessage, error: str) -> None:
    row.status, row.error = ConversationMessage.Status.FAILED, error
    row.save(update_fields={"status", "error", "attempts"})
    _give_back(row)


def _session(row: ConversationMessage, to: str) -> SessionMessage:
    options = tuple((str(key), str(title), str(text)) for key, title, text in row.options)
    if options and len(options) <= 3 and not any(text for _key, _title, text in options):
        return SessionMessage(row.pk, to, row.text, buttons=tuple((key, title) for key, title, _text in options))
    return SessionMessage(row.pk, to, row.text, rows=options, list_label=str(services.LIST_LABEL))


def send(message_id: UUID) -> str:
    """Send one answer, in the transaction of the job; a transient error tries again later."""
    with transaction.atomic():
        row = (
            ConversationMessage.objects.select_for_update()
            .select_related("conversation", "conversation__inbox")
            .filter(pk=message_id, direction=ConversationMessage.Direction.OUTBOUND)
            .first()
        )
        if row is None or row.status != ConversationMessage.Status.QUEUED:
            return row.status if row is not None else ""
        conversation = row.conversation
        backend = backend_for("whatsapp")
        row.attempts += 1
        if backend is None or not conversation.phone:
            _fail(row, "channel_unavailable")
            return row.status
        if row.kind == ConversationMessage.Kind.TEMPLATE:
            template = conversation.inbox.reopen_template
            if not template:
                _fail(row, "template_rejected")
                return row.status
            result = backend.send(
                message=OutgoingMessage(
                    message_id=row.pk,
                    channel="whatsapp",
                    to=conversation.phone,
                    template=template,
                    variables=(),
                    text=row.text,
                    subject="",
                )
            )
        elif not window_open(conversation):
            _fail(row, "outside_window")
            return row.status
        else:
            result = backend.send_session(message=_session(row, conversation.phone))
        now = timezone.now()
        if result.ok:
            row.status, row.sent_at, row.provider_id, row.error = (
                ConversationMessage.Status.SENT,
                now,
                result.provider_id,
                "",
            )
            row.save(update_fields={"status", "sent_at", "provider_id", "error", "attempts"})
            return row.status
        error = result.error if result.error in services.REASONS else "provider_error"
        if error in services.TRANSIENT_ERRORS and row.attempts < services.MAX_ATTEMPTS:
            row.error = error
            row.save(update_fields={"attempts", "error"})
            _enqueue(row, attempt=row.attempts, run_after=now + services.retry_delay(row.attempts))
            return row.status
        _fail(row, error)
        return row.status


def send_job(*, message_id: Any) -> None:
    """The job ``med_messages.send_conversation``: one answer of a conversation."""
    send(UUID(str(message_id)))


# ----------------------------------------------------------------------------- retention


def retention_job() -> int:
    """Every day: the text of the messages older than two years is wiped, with the file the patient
    sent (#211), the notes of the forwards (#228), and the number of a conversation silent for two
    years with it; returns how many messages were wiped."""
    limit = timezone.now() - RETENTION
    rows = ConversationMessage.objects.filter(at__lt=limit, redacted_at__isnull=True).order_by("at", "sysid")
    wiped = 0
    now = timezone.now()
    for row in rows[:5000]:
        row.text, row.options, row.choice, row.redacted_at = "", [], "", now
        _release_media(row)
        row.save(update_fields={"text", "options", "choice", "redacted_at", "media_id", "media_status"})
        wiped += 1
    notes = ConversationForward.objects.filter(forwarded_at__lt=limit).exclude(note="", return_note="")
    for forward in notes.order_by("forwarded_at", "sysid")[:1000]:
        forward.note = forward.return_note = ""
        forward.save(update_fields={"note", "return_note"})
    for conversation in Conversation.objects.filter(last_message_at__lt=limit).exclude(phone="")[:1000]:
        conversation.phone, conversation.contact_name, conversation.patient_id = "", "", None
        conversation.assistant_step, conversation.assistant_offer = "", []
        conversation.save(update_fields={"phone", "contact_name", "patient_id", "assistant_step", "assistant_offer"})
    return wiped
