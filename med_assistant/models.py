"""Tables of the Assistente app: the clinic's assistant (container), the recordings, their drafts and the summaries.

The assistant is the app's only container and keeps the clinic's acceptance of the terms of use
(ADR 1, "Governança da clínica"); the rest derives from it (``access_parent``), and the service
lets each physician read only their own requests. The patient, the chart and the encounter are
Medvita Core's and are referenced by id only. The texts (transcript, drafts, the excerpt of the
history and the summary) are health data: ``sensitive_fields`` keep them out of the audit, the
events and the API, and the retention empties them (``redacted_at``) when they are no longer needed.
Nothing is ever deleted.
"""

from __future__ import annotations

from django.db import models
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SecuredRecord


class Assistant(SecuredRecord):
    """The organization's assistant: one per organization, made by the setup with the terms accepted."""

    name = models.CharField(max_length=120)
    # The terms of use the administrator accepted for the clinic (ADR 1): version, risk class, the
    # technical director who answers for the use of AI (CFM 2.454/2026, art. 14), who accepted and when.
    terms_version = models.CharField(max_length=16)
    risk_class = models.CharField(max_length=16)
    technical_director_name = models.CharField(max_length=150)
    technical_director_council = models.CharField(max_length=40)
    accepted_by = models.ForeignKey("sk_accounts.User", on_delete=models.PROTECT, related_name="+")
    accepted_at = models.DateTimeField()

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class Recording(OrganizationRecord):
    """A consultation recorded by the physician in an encounter draft (#52), with the patient's consent."""

    class Status(models.TextChoices):
        QUEUED = "queued", gettext_lazy("Na fila")
        TRANSCRIBING = "transcribing", gettext_lazy("Transcrevendo")
        # The transcript is kept and the audio removed; the drafts are being written.
        DRAFTING = "drafting", gettext_lazy("Preparando os rascunhos")
        DRAFTED = "drafted", gettext_lazy("Rascunhos prontos")
        FAILED = "failed", gettext_lazy("Falhou")
        CLOSED = "closed", gettext_lazy("Concluída")

    assistant = models.ForeignKey(Assistant, on_delete=models.PROTECT, related_name="+")
    author = models.ForeignKey("sk_accounts.User", on_delete=models.PROTECT, related_name="+")
    patient_id = models.UUIDField()
    chart_id = models.UUIDField()
    encounter_id = models.UUIDField()
    # The consent (Medvita Core's) live when the recording was sent.
    consent_id = models.UUIDField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    failure = models.CharField(max_length=40, blank=True)
    # The audio, an attachment of this row until the transcription; then removed (ADR 1, "Retenção").
    attachment_id = models.UUIDField(null=True, blank=True)
    media_format = models.CharField(max_length=8)
    audio_removed_at = models.DateTimeField(null=True, blank=True)
    # How many times the job asked the provider whether the transcription was ready.
    checks = models.PositiveIntegerField(default=0)
    transcript = models.TextField(blank=True)
    transcribed_at = models.DateTimeField(null=True, blank=True)
    drafted_at = models.DateTimeField(null=True, blank=True)
    redacted_at = models.DateTimeField(null=True, blank=True)

    immutable_fields = frozenset(
        {"assistant_id", "author_id", "patient_id", "chart_id", "encounter_id", "consent_id", "media_format"}
    )

    class Meta(OrganizationRecord.Meta):
        ordering = ("-created_at", "sysid")
        indexes = (models.Index(fields=("organization", "encounter_id"), name="med_assistant_recording_enc"),)


class Draft(OrganizationRecord):
    """The draft of one field of the encounter, proposed from a recording, that the physician accepts or discards."""

    class Status(models.TextChoices):
        PROPOSED = "proposed", gettext_lazy("Para revisar")
        ACCEPTED = "accepted", gettext_lazy("Aceito")
        DISCARDED = "discarded", gettext_lazy("Descartado")
        EXPIRED = "expired", gettext_lazy("Expirado")

    recording = models.ForeignKey(Recording, on_delete=models.PROTECT, related_name="+")
    # Where it goes in the encounter: "<section type>" or "<section type>.<field>" (``prompts.TARGETS``).
    target = models.CharField(max_length=80)
    position = models.PositiveSmallIntegerField(default=0)
    text = models.TextField(blank=True)
    # What of the consultation it organizes: the excerpts of the transcript it was made from.
    source = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PROPOSED)
    decided_at = models.DateTimeField(null=True, blank=True)
    redacted_at = models.DateTimeField(null=True, blank=True)

    immutable_fields = frozenset({"recording_id", "target"})

    class Meta(OrganizationRecord.Meta):
        ordering = ("position", "sysid")
        constraints = (
            *OrganizationRecord.Meta.constraints,
            models.UniqueConstraint(fields=("recording", "target"), name="med_assistant_one_draft"),
        )


class Summary(OrganizationRecord):
    """A summary of the patient's history asked by the physician (#53), kept only until shown once."""

    class Status(models.TextChoices):
        QUEUED = "queued", gettext_lazy("Preparando")
        READY = "ready", gettext_lazy("Pronto")
        SHOWN = "shown", gettext_lazy("Mostrado")
        FAILED = "failed", gettext_lazy("Falhou")
        EXPIRED = "expired", gettext_lazy("Expirado")

    assistant = models.ForeignKey(Assistant, on_delete=models.PROTECT, related_name="+")
    author = models.ForeignKey("sk_accounts.User", on_delete=models.PROTECT, related_name="+")
    patient_id = models.UUIDField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    failure = models.CharField(max_length=40, blank=True)
    # How many encounters of the record the excerpt carries.
    encounters = models.PositiveIntegerField(default=0)
    # The history read by the physician (in the trail) and the summary: only until it is shown.
    excerpt = models.TextField(blank=True)
    summary = models.TextField(blank=True)
    ready_at = models.DateTimeField(null=True, blank=True)
    shown_at = models.DateTimeField(null=True, blank=True)
    redacted_at = models.DateTimeField(null=True, blank=True)

    immutable_fields = frozenset({"assistant_id", "author_id", "patient_id"})

    class Meta(OrganizationRecord.Meta):
        ordering = ("-created_at", "sysid")
