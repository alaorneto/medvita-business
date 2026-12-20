"""Tables of the online payments app: the account (container) and the payment links of the charges.

The account is the app's only container; the links derive from it (``access_parent``). The charge
and the payment of the finance app are referenced by ``PROTECT`` foreign keys for integrity and read
only through ``FinanceService``. No personal data: a link knows the charge, the amount and the
provider's ids, never the payer.
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SecuredRecord


class PaymentAccount(SecuredRecord):
    """The clinic's account at the payment provider: one per organization, made by the setup.

    The credentials are app secrets of the organization (``runtime.secret_fields``), never columns.
    """

    class Provider(models.TextChoices):
        MERCADOPAGO = "mercadopago", gettext_lazy("Mercado Pago")

    name = models.CharField(max_length=120)
    provider = models.CharField(max_length=24, choices=Provider.choices, default=Provider.MERCADOPAGO)
    # How long a link stays open, and how many installments a card payment may have.
    link_hours = models.PositiveSmallIntegerField(default=48)
    max_installments = models.PositiveSmallIntegerField(default=1)
    immutable_fields = ("provider",)

    class Meta(SecuredRecord.Meta):
        constraints = SecuredRecord.Meta.constraints + [
            models.CheckConstraint(
                condition=Q(link_hours__gte=1, link_hours__lte=720), name="med_online_payments_link_hours"
            ),
            models.CheckConstraint(
                condition=Q(max_installments__gte=1, max_installments__lte=12),
                name="med_online_payments_max_installments",
            ),
        ]
        ordering = ("created_at", "sysid")


class PaymentLink(OrganizationRecord):
    """The provider's payment page of a charge, from its creation (in a job) to the payment.

    ``status`` is the app's: ``pending`` until the job creates the page, then ``open`` until paid,
    cancelled here, failed or returned. A link past ``expires_at`` reads as expired. A payment the
    provider confirms is registered even on a cancelled or expired link: the patient paid.
    ``reason`` is a code (``not_connected``, ``charge_not_open``, ``amount_mismatch``...), never
    the provider's text.
    """

    class Status(models.TextChoices):
        PENDING = "pending", gettext_lazy("Gerando")
        OPEN = "open", gettext_lazy("Aberto")
        PAID = "paid", gettext_lazy("Pago")
        CANCELLED = "cancelled", gettext_lazy("Cancelado")
        FAILED = "failed", gettext_lazy("Não gerado")
        RETURNED = "returned", gettext_lazy("Devolvido")

    class Methods(models.TextChoices):
        ALL = "all", gettext_lazy("Pix ou cartão")
        PIX = "pix", gettext_lazy("Só Pix")
        CARD = "card", gettext_lazy("Só cartão")

    account = models.ForeignKey(PaymentAccount, on_delete=models.PROTECT, related_name="+")
    charge = models.ForeignKey("med_finance.Charge", on_delete=models.PROTECT, related_name="+")
    # What the provider's page shows: "Conta C123", the charge's code, never a name.
    title = models.CharField(max_length=120)
    amount = models.PositiveBigIntegerField()
    methods = models.CharField(max_length=8, choices=Methods.choices, default=Methods.ALL)
    max_installments = models.PositiveSmallIntegerField(default=1)
    expires_at = models.DateTimeField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    reason = models.CharField(max_length=40, blank=True)
    provider_ref = models.CharField(max_length=120, blank=True)
    url = models.URLField(max_length=500, blank=True)
    provider_payment_id = models.CharField(max_length=64, blank=True)
    payment = models.ForeignKey(
        "med_finance.Payment", on_delete=models.PROTECT, related_name="+", null=True, blank=True
    )
    paid_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = ("account_id", "charge_id", "title", "amount", "methods", "max_installments", "expires_at")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(condition=Q(amount__gte=1), name="med_online_payments_link_amount"),
            models.UniqueConstraint(
                fields=("organization", "provider_payment_id"),
                condition=~Q(provider_payment_id=""),
                name="med_online_payments_one_link_per_payment",
            ),
        ]
        ordering = ("created_at", "sysid")
