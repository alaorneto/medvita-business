"""The app's system jobs: the transcription into drafts (#52), the summary (#53) and the retention.

They run in ``system_context`` of the organization (``run_as="system"``), the only place where the
platform's credential is read (``AppSecretService``). Each run does one step and commits it, so an
effect at the provider is never lost with a rollback of the next one:

1. ``queued``: the audio (``FileService.content``) goes to the provider and its transcription starts;
2. ``transcribing``: asked again every ``CHECK_SECONDS`` until the transcript is ready; then it is
   kept, the audio attachment removed (``FileService.remove``), and the drafting queued;
3. ``drafting``: the copies at the provider are removed and the language model writes the drafts.

A step that runs again finds the row past it and does nothing (idempotency by the request's
``sysid``). ``ProviderUnavailable`` is raised so the core tries again with backoff; ``ProviderRefused``
fails the request for good, removes the audio and gives the usage back.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any
from uuid import UUID

from django.utils import timezone

from skeleton.service_api import Conflict, InvalidInput, NotFound, Unavailable

from . import backends, prompts
from .backends import ProviderError, ProviderRefused, ProviderSettings, ProviderUnavailable
from .models import Draft, Recording, Summary
from .service_api import (
    DRAFT_DAYS,
    RECORDING_METER,
    SUMMARIZE_JOB,
    SUMMARY_METER,
    SUMMARY_MINUTES,
    TRANSCRIBE_JOB,
    redact_recording,
    redact_summary,
)

logger = logging.getLogger(__name__)

SECRET_NAMES = ("aws_access_key_id", "aws_secret_access_key", "aws_s3_bucket")
CHECK_SECONDS = 20
# A consultation of an hour is transcribed in a few minutes; past this, the request fails.
MAX_CHECKS = 180
# One step of the transcription, or the summary: the longest request to the provider (240 s) and the rest.
JOB_TIMEOUT = 420
# A request that has not finished in a day failed (the provider was down for longer than the retries).
STUCK = timedelta(hours=24)


def provider_settings() -> ProviderSettings:
    """The platform's credential and bucket, instance secrets read in ``system_context``."""
    from skeleton.service_api.app_secrets import AppSecretService

    secrets = AppSecretService()
    values = []
    for name in SECRET_NAMES:
        found = secrets.get(actor=None, name=name)
        values.append(found.reveal().strip() if found is not None else "")
    return ProviderSettings(access_key_id=values[0], secret_access_key=values[1], bucket=values[2])


def _key(row: Any) -> str:
    return row.pk.hex


def _enqueue(job_type: str, field_name: str, row_id: UUID, key: str, run_after: Any = None) -> None:
    from skeleton.service_api.jobs import JobService

    JobService().enqueue(
        actor=None,
        job_type=job_type,
        payload=((field_name, str(row_id)),),
        idempotency_key=key,
        run_after=run_after,
    )


def _void(meter: str, row: Any) -> None:
    from skeleton.service_api.billing import BillingService

    try:
        BillingService().void_usage(actor=None, meter=meter, idempotency_key=str(row.pk))
    except (NotFound, Conflict, Unavailable, InvalidInput):
        pass


def remove_audio(row: Recording) -> None:
    """Remove the audio attachment (logical removal, purged with the core's removed attachments)."""
    from skeleton.service_api.files import FileService

    if row.attachment_id is not None and row.audio_removed_at is None:
        try:
            FileService().remove(actor=None, attachment_id=row.attachment_id, expected_revision=None)
        except NotFound:
            pass
        row.audio_removed_at = timezone.now()


def _discard(settings: ProviderSettings, row: Recording) -> None:
    try:
        backends.transcription().discard(settings=settings, key=_key(row))
    except ProviderError:
        logger.warning("med_assistant: the provider's copies of a recording were not removed yet.")


def fail_recording(row: Recording, code: str, settings: ProviderSettings | None = None) -> None:
    if settings is not None:
        _discard(settings, row)
    remove_audio(row)
    row.status = Recording.Status.FAILED
    row.failure = code[:40]
    row.transcript = ""
    row.save()
    _void(RECORDING_METER, row)


# ------------------------------------------------------------------------------- transcription


def transcribe(*, recording_id: Any) -> None:
    """The job ``med_assistant.transcribe``: one step of the recording (module docstring)."""
    row = Recording.objects.select_for_update().filter(pk=UUID(str(recording_id))).first()
    if row is None or row.status not in (
        Recording.Status.QUEUED,
        Recording.Status.TRANSCRIBING,
        Recording.Status.DRAFTING,
    ):
        return
    settings = provider_settings()
    try:
        if row.status == Recording.Status.QUEUED:
            _start(row, settings)
        elif row.status == Recording.Status.TRANSCRIBING:
            _check(row, settings)
        else:
            _draft(row, settings)
    except ProviderRefused as error:
        fail_recording(row, error.code, settings)


def _start(row: Recording, settings: ProviderSettings) -> None:
    from skeleton.service_api.files import FileService

    if row.attachment_id is None:
        raise ProviderRefused("audio_missing")
    try:
        audio = FileService().content(actor=None, attachment_id=row.attachment_id)
    except NotFound:
        # Still being scanned by the antivirus, or held by it: tried again, then the retention fails it.
        raise ProviderUnavailable("audio_not_available") from None
    backends.transcription().start(settings=settings, key=_key(row), audio=audio, media_format=row.media_format)
    row.status = Recording.Status.TRANSCRIBING
    row.save()
    _enqueue(
        TRANSCRIBE_JOB, "recording_id", row.pk, f"{row.pk}-check-0", timezone.now() + timedelta(seconds=CHECK_SECONDS)
    )


def _check(row: Recording, settings: ProviderSettings) -> None:
    text = backends.transcription().result(settings=settings, key=_key(row))
    if text is None:
        row.checks += 1
        if row.checks > MAX_CHECKS:
            raise ProviderRefused("transcription_timeout")
        row.save()
        _enqueue(
            TRANSCRIBE_JOB,
            "recording_id",
            row.pk,
            f"{row.pk}-check-{row.checks}",
            timezone.now() + timedelta(seconds=CHECK_SECONDS),
        )
        return
    now = timezone.now()
    row.transcript = text
    row.transcribed_at = now
    remove_audio(row)
    row.status = Recording.Status.DRAFTING
    row.save()
    _enqueue(TRANSCRIBE_JOB, "recording_id", row.pk, f"{row.pk}-draft")


def _draft(row: Recording, settings: ProviderSettings) -> None:
    _discard(settings, row)
    answer = backends.language().complete(
        settings=settings,
        system=prompts.draft_system(),
        prompt=prompts.draft_prompt(row.transcript),
        max_tokens=prompts.MAX_TOKENS,
    )
    try:
        proposed = prompts.parse_drafts(answer.text)
    except ValueError:
        raise ProviderRefused("answer_unreadable") from None
    now = timezone.now()
    for position, item in enumerate(proposed):
        Draft.objects.get_or_create(
            recording=row,
            target=item.target.code,
            defaults={
                "organization_id": row.organization_id,
                "position": position,
                "text": item.text,
                "source": item.source,
            },
        )
    row.status = Recording.Status.DRAFTED
    row.drafted_at = now
    row.save()
    if not proposed:
        # Nothing of the consultation fits the fields: nothing to review, nothing to keep.
        redact_recording(row, now)


# ------------------------------------------------------------------------------------- summary


def summarize(*, summary_id: Any) -> None:
    """The job ``med_assistant.summarize``: the excerpt to the language model, the summary kept until shown."""
    row = Summary.objects.select_for_update().filter(pk=UUID(str(summary_id))).first()
    if row is None or row.status != Summary.Status.QUEUED:
        return
    now = timezone.now()
    if row.created_at <= now - timedelta(minutes=SUMMARY_MINUTES):
        redact_summary(row, now, Summary.Status.EXPIRED)
        _void(SUMMARY_METER, row)
        return
    try:
        answer = backends.language().complete(
            settings=provider_settings(),
            system=prompts.SUMMARY_SYSTEM,
            prompt=prompts.summary_prompt(row.excerpt),
            max_tokens=prompts.MAX_TOKENS,
        )
    except ProviderRefused as error:
        row.failure = error.code
        redact_summary(row, now, Summary.Status.FAILED)
        _void(SUMMARY_METER, row)
        return
    row.excerpt = ""
    row.summary = answer.text[: prompts.SUMMARY_LIMIT]
    row.status = Summary.Status.READY
    row.ready_at = timezone.now()
    row.save()


# ------------------------------------------------------------------------------------ retention


def retention() -> None:
    """The periodic job ``med_assistant.retention`` (ADR 1, "Retenção"), per organization.

    The summary is emptied 15 minutes after it was asked; the transcript and the drafts 7 days
    after the recording; a request that has not finished in a day fails, without its audio. A
    summary that was never written gives its usage back. A row whose job is at the provider now is
    left for the next run.
    """
    now = timezone.now()
    for row in Summary.objects.select_for_update(skip_locked=True).filter(
        redacted_at__isnull=True, created_at__lte=now - timedelta(minutes=SUMMARY_MINUTES)
    )[:500]:
        never_written = row.status == Summary.Status.QUEUED
        redact_summary(row, now, Summary.Status.EXPIRED if row.status in ("queued", "ready") else row.status)
        if never_written:
            _void(SUMMARY_METER, row)
    working = (Recording.Status.QUEUED, Recording.Status.TRANSCRIBING, Recording.Status.DRAFTING)
    stuck = list(
        Recording.objects.select_for_update(skip_locked=True).filter(status__in=working, created_at__lte=now - STUCK)[
            :100
        ]
    )
    settings = provider_settings() if stuck else None
    for row in stuck:
        fail_recording(row, "timeout", settings)
    for row in Recording.objects.select_for_update(skip_locked=True).filter(
        redacted_at__isnull=True, created_at__lte=now - timedelta(days=DRAFT_DAYS)
    )[:500]:
        redact_recording(row, now)


def register() -> None:
    from django.utils.translation import gettext_lazy

    from skeleton.jobs.periodic import register_periodic
    from skeleton.jobs.registry import JobType, register_job_type
    from skeleton.service_api.billing import register_usage_meter

    from .service_api import APP_LABEL, RETENTION_JOB

    register_job_type(
        JobType(
            code=TRANSCRIBE_JOB,
            handler=transcribe,
            payload_schema={"recording_id": "uuid"},
            run_as="system",
            owner_app=APP_LABEL,
            timeout_s=JOB_TIMEOUT,
        )
    )
    register_job_type(
        JobType(
            code=SUMMARIZE_JOB,
            handler=summarize,
            payload_schema={"summary_id": "uuid"},
            run_as="system",
            owner_app=APP_LABEL,
            # The summary is worth something only for the next minutes.
            max_attempts=3,
            backoff=15.0,
            timeout_s=JOB_TIMEOUT,
        )
    )
    register_job_type(JobType(code=RETENTION_JOB, handler=retention, run_as="system", owner_app=APP_LABEL))
    register_periodic(RETENTION_JOB, RETENTION_JOB, every=timedelta(minutes=5))
    register_usage_meter(
        RECORDING_METER, label=gettext_lazy("Assistente: consultas transcritas"), unit_label=gettext_lazy("consulta")
    )
    register_usage_meter(
        SUMMARY_METER, label=gettext_lazy("Assistente: resumos do histórico"), unit_label=gettext_lazy("resumo")
    )
