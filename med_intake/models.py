"""Tables of the Pré-consulta app: the intake center (container), the forms and their versions.

The center is the app's only container; every other table derives from it (``access_parent``). A
form keeps its draft as a definition (``definition.py``: sections and questions, validated by the
service), and every publication freezes the draft in a new version: a request (#173) points to the
version it was sent with, so an answer is always read with the questions it was written for. A
version never changes and is never deleted; deactivating a form only stops new requests.

The link of an appointment type says which form the type's appointments get, and how many days
before the start (#177 sends it). Nothing here is about a patient: the answers are #173's.
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q

from skeleton.common.models import OrganizationRecord, SecuredRecord


class IntakeCenter(SecuredRecord):
    """The pre-visit forms of the organization: one center per organization, made by the setup."""

    name = models.CharField(max_length=120)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class IntakeForm(OrganizationRecord):
    """A form of the clinic: its draft and the number of its latest published version (0: none yet)."""

    center = models.ForeignKey(IntakeCenter, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=120)
    description = models.CharField(max_length=300, blank=True)
    definition = models.JSONField(default=dict, blank=True)
    published_version = models.PositiveIntegerField(default=0)
    # Whether the draft changed since the latest publication: publishing again is refused without it.
    draft_changed = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    immutable_fields = ("center_id",)

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "name"),
                condition=Q(deleted_at__isnull=True),
                name="med_intake_one_form_name",
            ),
        ]
        ordering = ("name", "sysid")


class IntakeFormVersion(OrganizationRecord):
    """A published version of a form: the name and the definition as they were, never changed."""

    form = models.ForeignKey(IntakeForm, on_delete=models.PROTECT, related_name="+")
    number = models.PositiveIntegerField()
    name = models.CharField(max_length=120)
    definition = models.JSONField(default=dict)
    immutable_fields = ("form_id", "number", "name", "definition")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(fields=("form", "number"), name="med_intake_one_version_number"),
            models.CheckConstraint(condition=Q(number__gte=1), name="med_intake_version_number_positive"),
        ]
        ordering = ("form", "-number", "sysid")


class AppointmentTypeForm(OrganizationRecord):
    """Which form the appointments of a type get, ``days_before`` the start (1 to 30)."""

    center = models.ForeignKey(IntakeCenter, on_delete=models.PROTECT, related_name="+")
    appointment_type = models.ForeignKey("med_scheduling.AppointmentType", on_delete=models.PROTECT, related_name="+")
    form = models.ForeignKey(IntakeForm, on_delete=models.PROTECT, related_name="+")
    days_before = models.PositiveSmallIntegerField()
    is_active = models.BooleanField(default=True)
    immutable_fields = ("center_id", "appointment_type_id")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "appointment_type"),
                condition=Q(deleted_at__isnull=True),
                name="med_intake_one_form_per_appointment_type",
            ),
            models.CheckConstraint(
                condition=Q(days_before__gte=1, days_before__lte=30), name="med_intake_days_before_range"
            ),
        ]
        ordering = ("appointment_type", "sysid")
