"""Tables of the NFS-e app: the book (container), the emitter's fiscal settings, the payment notices and the invoices.

The book is the app's only container; everything else derives from it (``access_parent``). Data of
the other apps is referenced by ``PROTECT`` foreign keys for integrity and read only through their
services. The invoice keeps a snapshot of the payment's fiscal data, taken when someone who reads the
cash desk reviews the payment, and the signed DPS that went to the national issuer: the fiscal
document is what was sent, not what the charge says later.
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SecuredRecord


class NfseBook(SecuredRecord):
    """The book of the organization's NFS-e: one per organization, made by the setup."""

    name = models.CharField(max_length=120)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class Emitter(OrganizationRecord):
    """The practice as the emitter of the national NFS-e (#11): its registration and its taxes.

    One per book. The CNPJ is the practice's (``FinanceService.fiscal_data`` tells which payments are
    its); the A1 is a reference to the vault of the Assinatura digital app, never a copy.
    """

    class Mode(models.TextChoices):
        AUTOMATIC = "automatic", gettext_lazy("Automática")
        REVIEW = "review", gettext_lazy("Com revisão")

    class Environment(models.TextChoices):
        RESTRICTED = "restricted", gettext_lazy("Produção restrita (testes, sem valor fiscal)")
        PRODUCTION = "production", gettext_lazy("Produção")

    class Simples(models.TextChoices):
        NONE = "1", gettext_lazy("Não optante")
        MEI = "2", gettext_lazy("MEI")
        ME_EPP = "3", gettext_lazy("ME ou EPP")

    book = models.ForeignKey(NfseBook, on_delete=models.PROTECT, related_name="+")
    enabled = models.BooleanField(default=False)
    mode = models.CharField(max_length=16, choices=Mode.choices, default=Mode.REVIEW)
    environment = models.CharField(max_length=16, choices=Environment.choices, default=Environment.RESTRICTED)
    cnpj = models.CharField(max_length=14)
    # The municipal registration (IM), when the municipality keeps one for the CNPJ.
    municipal_registration = models.CharField(max_length=15, blank=True)
    # The IBGE code of the municipality of the practice: where the DPS is issued and the service done.
    municipality = models.CharField(max_length=7)
    simples = models.CharField(max_length=1, choices=Simples.choices, default=Simples.NONE)
    # regApTribSN of an ME/EPP: 1 all by the Simples, 2 federal by it and ISS outside, 3 both outside.
    simples_regime = models.CharField(max_length=1, blank=True)
    # regEspTrib: 0 none; 6 a professional society (sociedade de profissionais).
    special_regime = models.CharField(max_length=1, default="0")
    # cTribNac (LC 116 item, subitem and detail): 040101 medicine, 040303 clinics, 041201 dentistry...
    service_code = models.CharField(max_length=6, default="040101")
    municipal_service_code = models.CharField(max_length=3, blank=True)
    nbs = models.CharField(max_length=9, blank=True, default="123012200")
    # The ISS rate in hundredths of a percent (200 = 2%), only when the municipality asks for it.
    iss_rate = models.PositiveIntegerField(null=True, blank=True)
    # pTotTribSN of an ME/EPP, in hundredths of a percent: the Simples' rate printed on the invoice.
    simples_rate = models.PositiveIntegerField(null=True, blank=True)
    # The tax reform (#15): CST and cClassTrib of the IBS/CBS, and the operation's indicator (cIndOp).
    ibs_cst = models.CharField(max_length=3, default="200")
    ibs_class = models.CharField(max_length=6, default="200029")
    operation_code = models.CharField(max_length=6, default="030101")
    series = models.CharField(max_length=5, default="1")
    next_number = models.BigIntegerField(default=1)
    certificate_id = models.UUIDField(null=True, blank=True)
    default_description = models.CharField(max_length=500, blank=True)
    starts_on = models.DateField()
    # Who turned the automatic mode on: the hourly review runs as this person (``run_as="actor"``).
    configured_by = models.UUIDField(null=True, blank=True)
    scan_generation = models.UUIDField(null=True, blank=True)
    immutable_fields = ("book_id",)

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "book"),
                condition=Q(deleted_at__isnull=True),
                name="med_nfse_one_emitter_per_book",
            ),
            models.CheckConstraint(condition=Q(next_number__gt=0), name="med_nfse_number_positive"),
        ]
        ordering = ("created_at", "sysid")


class PaymentNotice(OrganizationRecord):
    """A payment event of the finance app, kept until someone who reads the cash desk reviews it (#12).

    The consumer runs without an actor and the event has only identifiers, so the eligibility, which
    needs the payment's fiscal data, is decided later, in ``NfseService.review_payments``.
    """

    class Status(models.TextChoices):
        NEW = "new", gettext_lazy("A conferir")
        DONE = "done", gettext_lazy("Nota criada")
        SKIPPED = "skipped", gettext_lazy("Sem nota")

    book = models.ForeignKey(NfseBook, on_delete=models.PROTECT, related_name="+")
    payment = models.ForeignKey("med_finance.Payment", on_delete=models.PROTECT, related_name="+")
    charge = models.ForeignKey("med_finance.Charge", on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.NEW)
    # Why no invoice was made, as a code (``issuer_not_cnpj``, ``emission_off``...): never a name or a document.
    reason = models.CharField(max_length=60, blank=True)
    immutable_fields = ("book_id", "payment_id", "charge_id")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "payment"),
                condition=Q(deleted_at__isnull=True),
                name="med_nfse_one_notice_per_payment",
            ),
        ]
        indexes = [models.Index(fields=("organization", "status"), name="med_nfse_notice_status")]
        ordering = ("created_at", "sysid")


class Invoice(OrganizationRecord):
    """The NFS-e of one payment, from the review to the national issuer and its cancellation (#12, #13, #14).

    An issued NFS-e with a mistake is replaced by a new invoice of the same payment (#204): the new
    one ``replaces`` the old and carries the motive of the layout's ``subst`` group; once it is
    authorized, the old one is "replaced" and points to it (``replaced_by``).
    """

    class Status(models.TextChoices):
        IN_REVIEW = "in_review", gettext_lazy("Em revisão")
        QUEUED = "queued", gettext_lazy("Na fila")
        ISSUED = "issued", gettext_lazy("Emitida")
        REJECTED = "rejected", gettext_lazy("Recusada")
        CANCEL_PENDING = "cancel_pending", gettext_lazy("Cancelamento pendente")
        CANCELLED = "cancelled", gettext_lazy("Cancelada")
        CANCEL_REFUSED = "cancel_refused", gettext_lazy("Cancelamento recusado")
        DISCARDED = "discarded", gettext_lazy("Descartada")
        REPLACED = "replaced", gettext_lazy("Substituída")

    class ReplaceReason(models.TextChoices):
        """``cMotivo`` of the replacement (``TSCodJustSubst``); "99" asks for the text (``xMotivo``)."""

        LEAVING_SIMPLES = "01", gettext_lazy("Desenquadramento do Simples Nacional")
        JOINING_SIMPLES = "02", gettext_lazy("Enquadramento no Simples Nacional")
        IMMUNITY_ADDED = "03", gettext_lazy("Inclusão retroativa de imunidade ou isenção")
        IMMUNITY_REMOVED = "04", gettext_lazy("Exclusão retroativa de imunidade ou isenção")
        PAYER_REJECTED = "05", gettext_lazy("Rejeição da nota pelo tomador")
        OTHER = "99", gettext_lazy("Outros")

    book = models.ForeignKey(NfseBook, on_delete=models.PROTECT, related_name="+")
    emitter = models.ForeignKey(Emitter, on_delete=models.PROTECT, related_name="+")
    payment = models.ForeignKey("med_finance.Payment", on_delete=models.PROTECT, related_name="+")
    charge = models.ForeignKey("med_finance.Charge", on_delete=models.PROTECT, related_name="+")
    desk = models.ForeignKey("med_finance.CashDesk", on_delete=models.PROTECT, related_name="+")
    patient = models.ForeignKey("med_patients.Patient", on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=16, choices=Status.choices)
    environment = models.CharField(max_length=16, choices=Emitter.Environment.choices)
    # The snapshot of the payment's fiscal data (FinanceService.fiscal_data) when it was reviewed.
    amount = models.BigIntegerField()
    paid_at = models.DateTimeField()
    competence = models.DateField()
    charge_code = models.CharField(max_length=40)
    provider_cnpj = models.CharField(max_length=14)
    payer_name = models.CharField(max_length=300, blank=True)
    # The payer's CPF (11) or CNPJ (14); empty for a payer without a document (no ``toma`` in the DPS).
    payer_document = models.CharField(max_length=14, blank=True)
    description = models.CharField(max_length=2000)
    # The DPS: series and number reserved once, its ``Id``, the signed XML sent (kept for the retries).
    series = models.CharField(max_length=5, blank=True)
    number = models.BigIntegerField(null=True, blank=True)
    dps_id = models.CharField(max_length=45, blank=True)
    dps_xml = models.TextField(blank=True)
    # The NFS-e the issuer generated: its access key, number, time and the authorized XML.
    access_key = models.CharField(max_length=50, blank=True)
    nfse_number = models.CharField(max_length=13, blank=True)
    issued_at = models.DateTimeField(null=True, blank=True)
    nfse_xml = models.TextField(blank=True)
    # A reversal that came while the DPS was on its way: the invoice is cancelled once issued.
    cancel_requested = models.BooleanField(default=False)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    # The last error as a code (``rejected:E0310``, ``municipality_not_adhered``): never the issuer's text.
    last_error = models.CharField(max_length=80, blank=True)
    # The replacement (#204): the NFS-e this one replaces, with the layout's motive, and, on the
    # replaced one, the invoice that replaced it once authorized.
    replaces = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    replace_reason = models.CharField(max_length=2, choices=ReplaceReason.choices, blank=True)
    replace_text = models.CharField(max_length=255, blank=True)
    replaced_by = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    immutable_fields = (
        "book_id",
        "emitter_id",
        "payment_id",
        "charge_id",
        "desk_id",
        "patient_id",
        "amount",
        "paid_at",
        "provider_cnpj",
        "replaces_id",
        "replace_reason",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            # The payment's first invoice; a replacement is of the same payment and links to the one it replaces.
            models.UniqueConstraint(
                fields=("organization", "payment"),
                condition=Q(deleted_at__isnull=True, replaces__isnull=True),
                name="med_nfse_one_invoice_per_payment",
            ),
            # One replacement under way per NFS-e: a discarded one leaves room for another.
            models.UniqueConstraint(
                fields=("organization", "replaces"),
                condition=Q(deleted_at__isnull=True, replaces__isnull=False) & ~Q(status="discarded"),
                name="med_nfse_one_replacement",
            ),
            models.UniqueConstraint(
                fields=("organization", "emitter", "series", "number"),
                condition=Q(deleted_at__isnull=True, number__isnull=False),
                name="med_nfse_one_dps_number",
            ),
            models.CheckConstraint(condition=Q(amount__gt=0), name="med_nfse_amount_positive"),
        ]
        indexes = [
            models.Index(fields=("organization", "status"), name="med_nfse_invoice_status"),
            models.Index(fields=("organization", "competence"), name="med_nfse_invoice_competence"),
        ]
        ordering = ("paid_at", "sysid")
