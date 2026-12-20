"""Tables of the Pré-consulta app: the intake center (container), the forms and their versions.

The center is the app's only container; every other table derives from it (``access_parent``). A
form keeps its draft as a definition (``definition.py``: sections and questions, validated by the
service), and every publication freezes the draft in a new version: a request (#173) points to the
version it was sent with, so an answer is always read with the questions it was written for. A
version never changes and is never deleted; deactivating a form only stops new requests.

The link of an appointment type says which form the type's appointments get, and how many days
before the start (#177 sends it).

A request (#173) asks one patient to answer one version of a form before one appointment. The patient
answers by a public link of the core, after typing the birth date: the request keeps only a keyed
digest of it (``birth_check``) and the wrong attempts. What the patient typed before sending is the
request's ``draft``, which the clinic never reads; sending creates the answer, sealed at once and
never changed. A request is never deleted: cancelled, its draft is emptied and its link revoked.
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SealableMixin, SecuredRecord


class IntakeCenter(SecuredRecord):
    """The pre-visit forms of the organization: one center per organization, made by the setup."""

    name = models.CharField(max_length=120)
    automation = models.UUIDField(null=True, blank=True)
    scan_requested = models.BooleanField(default=False)
    scanned_on = models.DateField(null=True, blank=True)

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


class IntakeRequest(OrganizationRecord):
    """One patient asked to answer one version of a form before one appointment.

    ``deadline`` is the appointment's start, moved when it is rescheduled: the page refuses after it.
    ``link_id`` is the current public link (``None`` once answered, blocked or cancelled).
    """

    class Status(models.TextChoices):
        PENDING = "pending", gettext_lazy("Pendente")
        BLOCKED = "blocked", gettext_lazy("Bloqueado")
        ANSWERED = "answered", gettext_lazy("Respondido")
        REGISTRY_REVIEWED = "registry_reviewed", gettext_lazy("Cadastro revisado")
        RECORD_REVIEWED = "record_reviewed", gettext_lazy("Prontuário revisado")
        CANCELLED = "cancelled", gettext_lazy("Cancelado")

    center = models.ForeignKey(IntakeCenter, on_delete=models.PROTECT, related_name="+")
    appointment = models.ForeignKey("med_scheduling.Appointment", on_delete=models.PROTECT, related_name="+")
    patient = models.ForeignKey("med_patients.Patient", on_delete=models.PROTECT, related_name="+")
    form = models.ForeignKey(IntakeForm, on_delete=models.PROTECT, related_name="+")
    version = models.ForeignKey(IntakeFormVersion, on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    deadline = models.DateTimeField()
    link_id = models.UUIDField(null=True, blank=True)
    links_issued = models.PositiveSmallIntegerField(default=0)
    # HMAC-SHA256 of the birth date, keyed by the server's secret and the request: never the date.
    birth_check = models.CharField(max_length=64)
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    # The patient's answers before sending, by question key; read only by the public page.
    draft = models.JSONField(default=dict, blank=True)
    answered_at = models.DateTimeField(null=True, blank=True)
    registry_pending = models.BooleanField(default=False)
    registry_review = models.JSONField(default=dict, blank=True)
    imports = models.JSONField(default=dict, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = ("center_id", "appointment_id", "patient_id", "form_id", "version_id")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("appointment", "form"),
                condition=Q(deleted_at__isnull=True),
                name="med_intake_one_request_per_form",
            ),
            models.CheckConstraint(condition=Q(failed_attempts__lte=5), name="med_intake_attempts_limit"),
        ]
        ordering = ("-created_at", "sysid")


class IntakeAnswer(SealableMixin, OrganizationRecord):
    """What the patient sent, by question key, in the request's version: sealed when created."""

    request = models.OneToOneField(IntakeRequest, on_delete=models.PROTECT, related_name="+")
    answers = models.JSONField(default=dict)
    immutable_fields = ("request_id",)
    seal_fields = ("request", "answers")

    class Meta(OrganizationRecord.Meta):
        ordering = ("created_at", "sysid")
