"""Tables of the Pacotes app: the book (container), its products and what each patient bought, joined or was quoted.

The book belongs to the reception and the finance; everything else derives from it
(``access_parent``). Rows of Medvita Core (the patient, the appointment, the appointment type, the
charge) are referenced by ``PROTECT`` foreign keys and read only through their services. Money is
in integer centavos. Nothing is deleted: a product leaves by ``is_active``, a package, a membership
and a quote by their status.
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SecuredRecord


class PackageBook(SecuredRecord):
    """The book of the packages, plans and quotes of the organization: one per organization, made by the setup."""

    name = models.CharField(max_length=120)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class Product(OrganizationRecord):
    """What the clinic sells: a package of sessions (#61) or a recurring plan (#62)."""

    class Kind(models.TextChoices):
        PACKAGE = "package", gettext_lazy("Pacote de sessões")
        PLAN = "plan", gettext_lazy("Plano recorrente")

    book = models.ForeignKey(PackageBook, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=7, choices=Kind.choices)
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=40, blank=True)
    amount = models.PositiveIntegerField()
    sessions = models.PositiveIntegerField(default=0)
    validity_days = models.PositiveIntegerField(default=0)
    appointment_type = models.ForeignKey(
        "med_scheduling.AppointmentType", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    interval_months = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    immutable_fields = ("book_id", "kind")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(
                condition=(Q(kind="package", sessions__gte=1, interval_months=0))
                | (Q(kind="plan", sessions=0, interval_months__gte=1, interval_months__lte=12)),
                name="med_packages_product_shape",
            ),
            models.CheckConstraint(condition=Q(amount__gte=1), name="med_packages_product_amount"),
        ]
        ordering = ("kind", "name", "sysid")


class PatientPackage(OrganizationRecord):
    """A package a patient bought: N sessions until a date, paid by its charge; each completed visit uses one."""

    class Status(models.TextChoices):
        ACTIVE = "active", gettext_lazy("Ativo")
        CANCELLED = "cancelled", gettext_lazy("Cancelado")

    book = models.ForeignKey(PackageBook, on_delete=models.PROTECT, related_name="+")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="+")
    patient = models.ForeignKey("med_patients.Patient", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=120)
    sessions_total = models.PositiveIntegerField()
    amount = models.PositiveIntegerField()
    appointment_type = models.ForeignKey(
        "med_scheduling.AppointmentType", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    purchased_on = models.DateField()
    expires_on = models.DateField(null=True, blank=True)
    charge = models.ForeignKey("med_finance.Charge", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.ACTIVE)
    immutable_fields = ("book_id", "product_id", "patient_id", "sessions_total", "amount", "purchased_on")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(condition=Q(sessions_total__gte=1), name="med_packages_package_sessions"),
        ]
        indexes = [models.Index(fields=("organization", "patient", "status"), name="med_packages_patient_open")]
        ordering = ("-purchased_on", "sysid")


class SessionUse(OrganizationRecord):
    """One session of a package used by a completed appointment; one per appointment."""

    package = models.ForeignKey(PatientPackage, on_delete=models.PROTECT, related_name="+")
    appointment = models.ForeignKey("med_scheduling.Appointment", on_delete=models.PROTECT, related_name="+")
    used_on = models.DateField()
    immutable_fields = ("package_id", "appointment_id", "used_on")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "appointment"),
                condition=Q(deleted_at__isnull=True),
                name="med_packages_one_use_per_appointment",
            ),
        ]
        ordering = ("used_on", "sysid")


class Membership(OrganizationRecord):
    """A patient in a recurring plan: a charge per cycle from the start, until cancelled (#62)."""

    class Status(models.TextChoices):
        ACTIVE = "active", gettext_lazy("Ativo")
        CANCELLED = "cancelled", gettext_lazy("Cancelado")

    book = models.ForeignKey(PackageBook, on_delete=models.PROTECT, related_name="+")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="+")
    patient = models.ForeignKey("med_patients.Patient", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=120)
    amount = models.PositiveIntegerField()
    interval_months = models.PositiveIntegerField()
    starts_on = models.DateField()
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.ACTIVE)
    cancelled_on = models.DateField(null=True, blank=True)
    immutable_fields = ("book_id", "product_id", "patient_id", "amount", "interval_months", "starts_on")

    class Meta(OrganizationRecord.Meta):
        indexes = [models.Index(fields=("organization", "patient", "status"), name="med_packages_member_open")]
        ordering = ("-starts_on", "sysid")


class Cycle(OrganizationRecord):
    """One cycle of a membership and its charge; one per membership and number."""

    membership = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="+")
    number = models.PositiveIntegerField()
    starts_on = models.DateField()
    ends_on = models.DateField()
    charge = models.ForeignKey("med_finance.Charge", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    error = models.CharField(max_length=40, blank=True)
    immutable_fields = ("membership_id", "number", "starts_on", "ends_on")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "membership", "number"),
                condition=Q(deleted_at__isnull=True),
                name="med_packages_one_cycle_per_number",
            ),
        ]
        ordering = ("number", "sysid")


class Quote(OrganizationRecord):
    """A quote of procedures for a patient, valid until a date; approved, it becomes a charge (#63)."""

    class Status(models.TextChoices):
        OPEN = "open", gettext_lazy("Em aberto")
        APPROVED = "approved", gettext_lazy("Aprovado")
        CANCELLED = "cancelled", gettext_lazy("Cancelado")

    book = models.ForeignKey(PackageBook, on_delete=models.PROTECT, related_name="+")
    patient = models.ForeignKey("med_patients.Patient", on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=20)
    issued_on = models.DateField()
    valid_until = models.DateField()
    note = models.CharField(max_length=300, blank=True)
    total = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.OPEN)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        "sk_accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    approval_via = models.CharField(max_length=120, blank=True)
    charge = models.ForeignKey("med_finance.Charge", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    immutable_fields = ("book_id", "patient_id", "code", "issued_on")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(
                condition=Q(valid_until__gte=models.F("issued_on")), name="med_packages_quote_valid"
            ),
        ]
        ordering = ("-issued_on", "-code", "sysid")


class QuoteItem(OrganizationRecord):
    """A line of a quote, priced from the price list when the quote was made."""

    quote = models.ForeignKey(Quote, on_delete=models.PROTECT, related_name="+")
    position = models.PositiveIntegerField()
    code = models.CharField(max_length=40, blank=True)
    description = models.CharField(max_length=200)
    quantity = models.PositiveIntegerField()
    unit_amount = models.PositiveIntegerField()
    discount_amount = models.PositiveIntegerField(default=0)
    immutable_fields = ("quote_id", "position", "code", "description", "quantity", "unit_amount", "discount_amount")

    class Meta(OrganizationRecord.Meta):
        ordering = ("position", "sysid")
