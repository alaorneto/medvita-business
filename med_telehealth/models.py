"""Tables of the Telemedicina app: the clinic's teleconsultation (container), the rooms and the documents sent.

The teleconsultation is the app's only container; the rest derives from it (``access_parent``). The
appointment, the patient, the encounter and the documents are Medvita Core's and are referenced by
id only, read through its services. A room's name at the video provider is random and says nothing
of the patient. The patient's link is a public link of the core: the table keeps its id, never its
token; the join credential of the provider is signed when someone enters and never kept. Nothing is
ever deleted: a cancelled appointment's room is closed, a sent document stays as sent.
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SecuredRecord


class Telehealth(SecuredRecord):
    """The organization's teleconsultation: one per organization, made by the setup."""

    name = models.CharField(max_length=120)
    # Whether the patient's link goes by the Mensagens app, when it is active.
    send_link = models.BooleanField(default=True)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class Room(OrganizationRecord):
    """The video room of one teleconsultation appointment, made by the schedule's events."""

    class Status(models.TextChoices):
        OPEN = "open", gettext_lazy("Aberta")
        CLOSED = "closed", gettext_lazy("Fechada")

    telehealth = models.ForeignKey(Telehealth, on_delete=models.PROTECT, related_name="+")
    appointment_id = models.UUIDField()
    patient_id = models.UUIDField()
    schedule_id = models.UUIDField()
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    # The room's name at the provider: random, never the patient's or the clinic's.
    name = models.CharField(max_length=64)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.OPEN)
    # Why it closed: the appointment was cancelled or moved to in person.
    closed_reason = models.CharField(max_length=16, blank=True)
    # The core's public link sent to the patient (its token is never kept), and when it went.
    link_id = models.UUIDField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    # The consent of the teleconsultation (Medvita Core's) the patient gave before entering.
    consent_id = models.UUIDField(null=True, blank=True)
    consented_at = models.DateTimeField(null=True, blank=True)
    term_version = models.CharField(max_length=16, blank=True)
    professional_joined_at = models.DateTimeField(null=True, blank=True)
    patient_joined_at = models.DateTimeField(null=True, blank=True)
    professional_entries = models.PositiveSmallIntegerField(default=0)
    patient_entries = models.PositiveSmallIntegerField(default=0)
    # The encounter (Medvita Core's) where the teleconsultation was registered, and when.
    encounter_id = models.UUIDField(null=True, blank=True)
    recorded_at = models.DateTimeField(null=True, blank=True)
    last_revision = models.PositiveIntegerField(default=0)

    immutable_fields = frozenset({"telehealth_id", "appointment_id", "patient_id", "name"})

    class Meta(OrganizationRecord.Meta):
        ordering = ("starts_at", "sysid")
        constraints = (
            *OrganizationRecord.Meta.constraints,
            models.UniqueConstraint(fields=("organization", "appointment_id"), name="med_telehealth_one_room"),
            models.UniqueConstraint(fields=("name",), name="med_telehealth_room_name"),
            models.CheckConstraint(
                condition=Q(status="open", closed_reason="") | Q(status="closed"),
                name="med_telehealth_room_closed_reason",
            ),
        )
        indexes = (models.Index(fields=("organization", "starts_at"), name="med_telehealth_room_at"),)


class SentDocument(OrganizationRecord):
    """A document of the teleconsultation sent to the patient after it (#22): which, when and by whom."""

    room = models.ForeignKey(Room, on_delete=models.PROTECT, related_name="+")
    # The clinical document (Medvita Core's); a prescription is sent by the Prescrição app.
    document_id = models.UUIDField()
    # The core's public link to the PDF (its token is never kept), when this app issued it.
    link_id = models.UUIDField(null=True, blank=True)
    expires_at = models.DateTimeField()
    signed = models.BooleanField(default=False)
    sent_at = models.DateTimeField(null=True, blank=True)
    channel = models.CharField(max_length=16, blank=True)
    sent_by = models.ForeignKey("sk_accounts.User", on_delete=models.PROTECT, related_name="+")

    immutable_fields = frozenset({"room_id", "document_id"})

    class Meta(OrganizationRecord.Meta):
        ordering = ("-created_at", "sysid")
