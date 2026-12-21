"""Tables of the Indicadores app: the board (container), the facts of the appointments and the goals.

The board is the managers' container; the facts and the goals derive from it (``access_parent``).
An insurance fact is what the events of the Convênios app told about one guide: the operator, the
day and what was billed, paid and denied, without the patient nor the procedure (#28).
A fact is what the schedule's events told about one appointment, without the patient: the
schedule, the kind, when it starts, its situation and, when the events said it, when it was
booked and why it was cancelled. Rows of Medvita Core are kept by their ``sysid``, never read
here; the professional of a goal is a ``PROTECT`` foreign key read only through the schedule's
service. Money is in integer centavos. Nothing is deleted: a goal leaves by ``is_active``.
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SecuredRecord


class InsightsBoard(SecuredRecord):
    """The indicators of the organization: one per organization, made by the setup."""

    name = models.CharField(max_length=120)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class AppointmentFact(OrganizationRecord):
    """One appointment as the schedule's events told it (#26); never the patient nor a note.

    ``booked_at`` is when the booking event happened (``None`` for an appointment first seen by
    another event, or brought by the import of the history); ``last_revision`` is the revision of
    the appointment the last applied event carried, so a late or repeated event changes nothing.
    """

    class Source(models.TextChoices):
        EVENTS = "events", gettext_lazy("Eventos da agenda")
        HISTORY = "history", gettext_lazy("Histórico importado")

    board = models.ForeignKey(InsightsBoard, on_delete=models.PROTECT, related_name="+")
    appointment_id = models.UUIDField()
    schedule_id = models.UUIDField()
    appointment_type_id = models.UUIDField(null=True, blank=True)
    mode = models.CharField(max_length=10, default="booked")
    modality = models.CharField(max_length=12, default="in_person")
    status = models.CharField(max_length=12)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    booked_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=12, blank=True)
    cancelled_via = models.CharField(max_length=12, blank=True)
    source = models.CharField(max_length=8, choices=Source.choices, default=Source.EVENTS)
    last_revision = models.PositiveIntegerField(default=0)
    immutable_fields = ("board_id", "appointment_id")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "appointment_id"),
                condition=Q(deleted_at__isnull=True),
                name="med_insights_one_fact_per_appointment",
            ),
        ]
        indexes = [
            models.Index(fields=("organization", "schedule_id", "starts_at"), name="med_insights_fact_period"),
        ]
        ordering = ("starts_at", "sysid")


class InsuranceFact(OrganizationRecord):
    """One health plan guide as the Convênios app's events told it (#28); never the patient nor its number.

    Each event carries the guide's state, not a change: ``last_revision`` is the revision of the
    guide the last applied event carried, so a late or repeated event changes nothing.
    """

    board = models.ForeignKey(InsightsBoard, on_delete=models.PROTECT, related_name="+")
    guide_id = models.UUIDField()
    operator_id = models.UUIDField()
    operator_name = models.CharField(max_length=120)
    performed_on = models.DateField()
    billed = models.PositiveBigIntegerField()
    paid = models.PositiveBigIntegerField(default=0)
    denied = models.PositiveBigIntegerField(default=0)
    is_cancelled = models.BooleanField(default=False)
    last_revision = models.PositiveIntegerField(default=0)
    immutable_fields = ("board_id", "guide_id")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "guide_id"),
                condition=Q(deleted_at__isnull=True),
                name="med_insights_one_fact_per_guide",
            ),
        ]
        indexes = [
            models.Index(fields=("organization", "performed_on"), name="med_insights_insurance_day"),
        ]
        ordering = ("performed_on", "sysid")


class Goal(OrganizationRecord):
    """A goal of a professional for a month (#30): revenue received in centavos or appointments done."""

    class Metric(models.TextChoices):
        REVENUE = "revenue", gettext_lazy("Receita recebida")
        APPOINTMENTS = "appointments", gettext_lazy("Consultas realizadas")

    board = models.ForeignKey(InsightsBoard, on_delete=models.PROTECT, related_name="+")
    professional = models.ForeignKey("med_scheduling.Professional", on_delete=models.PROTECT, related_name="+")
    month = models.DateField()
    metric = models.CharField(max_length=12, choices=Metric.choices)
    target = models.PositiveBigIntegerField()
    is_active = models.BooleanField(default=True)
    immutable_fields = ("board_id", "professional_id", "month", "metric")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "professional", "month", "metric"),
                condition=Q(deleted_at__isnull=True),
                name="med_insights_one_goal_per_month",
            ),
            models.CheckConstraint(condition=Q(target__gt=0), name="med_insights_goal_target"),
            models.CheckConstraint(
                condition=Q(metric__in=("revenue", "appointments")), name="med_insights_goal_metric"
            ),
        ]
        ordering = ("month", "sysid")
