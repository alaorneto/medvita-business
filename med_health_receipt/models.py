"""Tables of the Receita Saúde app: the book (container), the issuers' settings, the payment notices and the receipts.

The book is the app's only container; everything else derives from it (``access_parent``). Data of
the other apps is referenced by ``PROTECT`` foreign keys for integrity and read only through their
services. The receipt keeps a snapshot of the payment's fiscal data, taken when someone who reads the
cash desk reviews the payment: the fiscal document is what was sent, not what the charge says later.
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SecuredRecord


class HealthReceiptBook(SecuredRecord):
    """The book of the Receita Saúde receipts of the organization: one per organization, made by the setup."""

    name = models.CharField(max_length=120)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class IssuerSettings(OrganizationRecord):
    """Whether and how the receipts of one professional are issued (#78)."""

    class Mode(models.TextChoices):
        AUTOMATIC = "automatic", gettext_lazy("Automático")
        REVIEW = "review", gettext_lazy("Com revisão")

    book = models.ForeignKey(HealthReceiptBook, on_delete=models.PROTECT, related_name="+")
    professional = models.ForeignKey("med_scheduling.Professional", on_delete=models.PROTECT, related_name="+")
    enabled = models.BooleanField(default=False)
    mode = models.CharField(max_length=16, choices=Mode.choices, default=Mode.REVIEW)
    default_description = models.CharField(max_length=200, blank=True)
    # The occupation code of the Carnê-Leão batch file (225 médico, 226 odontólogo...).
    occupation = models.CharField(max_length=3, default="225")
    # The registration of the batch file (column 16), needed only by who has more than one active (#266).
    registration = models.CharField(max_length=15, blank=True)
    starts_on = models.DateField()
    immutable_fields = ("book_id", "professional_id")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "professional"),
                condition=Q(deleted_at__isnull=True),
                name="med_health_receipt_one_setting_per_professional",
            ),
        ]
        ordering = ("created_at", "sysid")


class PaymentNotice(OrganizationRecord):
    """A payment event of the finance app, kept until someone who reads the cash desk reviews it (#79).

    The consumer runs without an actor and the event has only identifiers, so the eligibility, which
    needs the payment's fiscal data, is decided later, in ``HealthReceiptService.review_payments``.
    """

    class Status(models.TextChoices):
        NEW = "new", gettext_lazy("A conferir")
        DONE = "done", gettext_lazy("Recibo criado")
        SKIPPED = "skipped", gettext_lazy("Sem recibo")

    book = models.ForeignKey(HealthReceiptBook, on_delete=models.PROTECT, related_name="+")
    payment = models.ForeignKey("med_finance.Payment", on_delete=models.PROTECT, related_name="+")
    charge = models.ForeignKey("med_finance.Charge", on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.NEW)
    # Why no receipt was made, as a code (``payer_is_company``, ``issuance_off``...): never a name or a document.
    reason = models.CharField(max_length=60, blank=True)
    immutable_fields = ("book_id", "payment_id", "charge_id")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "payment"),
                condition=Q(deleted_at__isnull=True),
                name="med_health_receipt_one_notice_per_payment",
            ),
        ]
        indexes = [models.Index(fields=("organization", "status"), name="med_hr_notice_status")]
        ordering = ("created_at", "sysid")


class HealthReceipt(OrganizationRecord):
    """The Receita Saúde receipt of one payment, with the situation of its issuance (#77)."""

    class Status(models.TextChoices):
        PENDING = "pending", gettext_lazy("Pendente")
        IN_REVIEW = "in_review", gettext_lazy("Em revisão")
        SENT = "sent", gettext_lazy("Enviado")
        ISSUED = "issued", gettext_lazy("Emitido")
        REJECTED = "rejected", gettext_lazy("Recusado")
        CANCEL_PENDING = "cancel_pending", gettext_lazy("Cancelamento pendente")
        CANCELLED = "cancelled", gettext_lazy("Cancelado")
        DISCARDED = "discarded", gettext_lazy("Descartado")

    book = models.ForeignKey(HealthReceiptBook, on_delete=models.PROTECT, related_name="+")
    payment = models.ForeignKey("med_finance.Payment", on_delete=models.PROTECT, related_name="+")
    charge = models.ForeignKey("med_finance.Charge", on_delete=models.PROTECT, related_name="+")
    desk = models.ForeignKey("med_finance.CashDesk", on_delete=models.PROTECT, related_name="+")
    patient = models.ForeignKey("med_patients.Patient", on_delete=models.PROTECT, related_name="+")
    professional = models.ForeignKey("med_scheduling.Professional", on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=16, choices=Status.choices)
    mode = models.CharField(max_length=16, choices=IssuerSettings.Mode.choices)
    # The snapshot of the payment's fiscal data (FinanceService.fiscal_data) when it was reviewed.
    amount = models.BigIntegerField()
    paid_at = models.DateTimeField()
    method = models.CharField(max_length=20)
    charge_code = models.CharField(max_length=40)
    issuer_name = models.CharField(max_length=200)
    issuer_cpf = models.CharField(max_length=11)
    issuer_council = models.CharField(max_length=80, blank=True)
    payer_name = models.CharField(max_length=200)
    payer_cpf = models.CharField(max_length=11)
    beneficiary_name = models.CharField(max_length=200)
    beneficiary_cpf = models.CharField(max_length=11, blank=True)
    description = models.CharField(max_length=500)
    # The issuance: the channel's protocol, who registered it (assisted) and when.
    protocol = models.CharField(max_length=80, blank=True)
    issued_at = models.DateTimeField(null=True, blank=True)
    issued_by = models.UUIDField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    # The batch file the receipt went out in ("sent"), to confirm or undo the import as a whole.
    batch_key = models.CharField(max_length=40, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    # The last error as a code (``payer_without_cpf``, ``provider_rejected:<code>``): never the provider's text.
    last_error = models.CharField(max_length=80, blank=True)
    immutable_fields = (
        "book_id",
        "payment_id",
        "charge_id",
        "desk_id",
        "patient_id",
        "professional_id",
        "amount",
        "paid_at",
        "issuer_cpf",
        "payer_cpf",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "payment"),
                condition=Q(deleted_at__isnull=True),
                name="med_health_receipt_one_receipt_per_payment",
            ),
            models.CheckConstraint(condition=Q(amount__gt=0), name="med_health_receipt_amount_positive"),
        ]
        indexes = [
            models.Index(fields=("organization", "professional", "paid_at"), name="med_hr_receipt_professional"),
            models.Index(fields=("organization", "status"), name="med_hr_receipt_status"),
        ]
        ordering = ("paid_at", "sysid")
