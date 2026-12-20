"""The clinic's notices (#184): the messages another app asks Medvita Core for, delivered by WhatsApp.

``PatientService.send_notice`` of Medvita Core (alaorneto/medvita-core#409) checks the patient's
contact and consent and calls ``queue_notice``, registered in ``ready()`` for the WhatsApp channel, in
the asking app's request and transaction. The asking app never learns of this app, and this one never
learns who asked: it gets the patient, the purpose, the text and an opaque key.

The notice is a message like the others: one row per key, the usage of the plan, the send job, the
patient's history and the provider's delivery. Only the text is new: it is kept ciphered until the send
and wiped after it, whatever the outcome. The phone is never kept: the send reads the contact again,
as for every message. The template of the kind (``{aviso}``, approved at Meta) wraps the text.
"""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from skeleton.service_api import Conflict, InvalidInput, Unavailable

from . import services
from .models import Message, MessageCenter, MessageTemplate
from .reminders import _count, _enqueue

NOTICE = services.NOTICE_KIND


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def queue_notice(
    *,
    actor: Any,
    patient_id: UUID,
    purpose: str,
    channel: str,
    destination: str,
    text: str,
    idempotency_key: str,
) -> str:
    """Queue a notice for ``patient_id`` on WhatsApp: "queued", or "duplicate" for a key already queued.

    ``destination`` is not kept: the send reads the contact of ``purpose`` again. The same key with
    another text is Conflict("idempotency_mismatch"); a center not set up, a missing template or the
    plan's limit is Unavailable, and nothing is recorded.
    """
    if channel != "whatsapp":
        raise InvalidInput({"channel": ["whatsapp"]})
    try:
        services.notice_variable(text)
    except ValueError as error:
        raise InvalidInput({"text": [str(error)]}) from None
    existing = Message.objects.filter(idempotency_key=idempotency_key).first()
    if existing is not None:
        if existing.kind != NOTICE or existing.notice_digest != digest(text):
            raise Conflict("idempotency_mismatch")
        return "duplicate"
    center = MessageCenter.objects.order_by("created_at").first()
    if center is None:
        raise Unavailable(code="not_set_up")
    template = MessageTemplate.objects.filter(center=center, kind=NOTICE).order_by("created_at", "sysid").first()
    if template is None:
        raise Unavailable(code="template_missing")
    now = timezone.now()
    row = Message(
        organization_id=center.organization_id,
        center=center,
        patient_id=patient_id,
        kind=NOTICE,
        purpose=purpose,
        channel=channel,
        status=Message.Status.QUEUED,
        idempotency_key=idempotency_key,
        template=template,
        send_at=now,
        notice_text=text,
        notice_digest=digest(text),
    )
    with transaction.atomic():
        row.save()
        if not _count(row, actor=actor):
            # Leaves nothing behind: the asking app shows the link and the reason instead.
            raise Unavailable(code="quota_exceeded")
        _enqueue(row, attempt=0, run_after=now, actor=actor)
    return "queued"


def register() -> None:
    from applications.med_patients.service_api import register_notice_sender

    register_notice_sender("whatsapp", queue_notice)
