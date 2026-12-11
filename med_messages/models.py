"""Tables of the Messages app: the message center (container) and the messages to patients.

The center is the app's only container; a message derives from it (``access_parent``). A message
keeps who it is for (the patient, by a ``PROTECT`` foreign key read only through ``PatientService``),
what it is (``kind``) and its situation, never the phone, the e-mail or the text: the contact is read
from Medvita Core when the message is decided and again when it is sent (``docs/spec.md``).
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SecuredRecord


class MessageCenter(SecuredRecord):
    """The messages of the organization: one center per organization, made by the setup."""

    name = models.CharField(max_length=120)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class Message(OrganizationRecord):
    """One message to a patient, decided by the channel and the contact consent of Medvita Core (#87)."""

    class Status(models.TextChoices):
        QUEUED = "queued", gettext_lazy("Na fila")
        BLOCKED = "blocked", gettext_lazy("Não enviada")
        SENT = "sent", gettext_lazy("Enviada")
        DELIVERED = "delivered", gettext_lazy("Entregue")
        READ = "read", gettext_lazy("Lida")
        FAILED = "failed", gettext_lazy("Falhou")

    center = models.ForeignKey(MessageCenter, on_delete=models.PROTECT, related_name="+")
    patient = models.ForeignKey("med_patients.Patient", on_delete=models.PROTECT, related_name="+")
    # What the message is, as a code of the app's kinds (``med_messages.reminder``...).
    kind = models.CharField(max_length=60)
    # The consent purpose of Medvita Core the decision read (``med_patients.contact``).
    purpose = models.CharField(max_length=80)
    # The channel the patient prefers, when the message may go (``whatsapp``, ``email``, ``phone``).
    channel = models.CharField(max_length=20, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices)
    # Why it does not go, as a code of ``CONTACT_REASONS`` of Medvita Core: never a name or a contact.
    reason = models.CharField(max_length=40, blank=True)
    # The record of another app the message is about (an appointment), by ``sysid`` only.
    subject_id = models.UUIDField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=200)
    immutable_fields = ("center_id", "patient_id", "kind", "purpose", "subject_id", "idempotency_key")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "idempotency_key"),
                condition=Q(deleted_at__isnull=True),
                name="med_messages_one_message_per_key",
            ),
        ]
        indexes = [
            models.Index(fields=("organization", "patient", "created_at"), name="med_msg_patient"),
            models.Index(fields=("organization", "status"), name="med_msg_status"),
        ]
        ordering = ("-created_at", "sysid")
