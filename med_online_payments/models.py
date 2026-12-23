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
        ASAAS = "asaas", gettext_lazy("Asaas")

    name = models.CharField(max_length=120)
    provider = models.CharField(max_length=24, choices=Provider.choices, default=Provider.MERCADOPAGO)
    # How long a link stays open, and how many installments a card payment may have.
    link_hours = models.PositiveSmallIntegerField(default=48)
    max_installments = models.PositiveSmallIntegerField(default=1)
    # The prepayment of the online booking (#49): the schedules (their ``sysid``) whose appointments
    # booked in the portal are paid before they are confirmed, and the hours the patient has to pay.
    prepaid_schedules = models.JSONField(default=list, blank=True)
    prepay_hours = models.PositiveSmallIntegerField(default=24)
    # The clinic's Mercado Pago Point terminals in PDV mode (#115): ``[{"id": ..., "name": ...}]``.
    terminals = models.JSONField(default=list, blank=True)
    # The dunning scale (#130): days after the due date of each step, increasing; empty is off. The
    # generation names the daily scan job of the scale (run as who set it); ``dunned_on`` its last day.
    dunning_days = models.JSONField(default=list, blank=True)
    dunning_generation = models.UUIDField(null=True, blank=True)
    dunned_on = models.DateField(null=True, blank=True)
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
            models.CheckConstraint(
                condition=Q(prepay_hours__gte=1, prepay_hours__lte=168), name="med_online_payments_prepay_hours"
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


class Prepayment(OrganizationRecord):
    """The prepayment of an appointment booked in the portal (#49), from the booking to the payment.

    Made by the consumer of ``appointment_booked`` for a schedule that asks it: the charge of the
    appointment (``FinanceService.create_charge_by_origin``) and its link, open until ``deadline``
    (the account's hours, never past the appointment). Paid, the app confirms the appointment for
    the patient; past the deadline unpaid, it cancels the appointment, the charge and the link.
    ``starts_at`` is the time booked: the confirmation is refused when it moved. ``reason`` is a
    code (``no_price``, ``rescheduled``...), never a text. No personal data but the patient's id.
    """

    class Status(models.TextChoices):
        WAITING = "waiting", gettext_lazy("Aguardando pagamento")
        PAID = "paid", gettext_lazy("Pago")
        EXPIRED = "expired", gettext_lazy("Prazo vencido")
        CANCELLED = "cancelled", gettext_lazy("Cancelado")
        FAILED = "failed", gettext_lazy("Não gerado")

    account = models.ForeignKey(PaymentAccount, on_delete=models.PROTECT, related_name="+")
    appointment_id = models.UUIDField()
    patient_id = models.UUIDField()
    starts_at = models.DateTimeField()
    deadline = models.DateTimeField()
    charge = models.ForeignKey("med_finance.Charge", on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    link = models.ForeignKey(PaymentLink, on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.WAITING)
    reason = models.CharField(max_length=40, blank=True)
    immutable_fields = ("account_id", "appointment_id", "patient_id", "starts_at")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "appointment_id"), name="med_online_payments_one_prepayment"
            ),
        ]
        indexes = [
            models.Index(fields=("organization", "patient_id", "status"), name="med_online_payments_prepay_pt"),
        ]
        ordering = ("created_at", "sysid")


class TerminalCharge(OrganizationRecord):
    """A charge sent to a Mercado Pago Point terminal (#115), from the request to the payment.

    ``pending`` until the job creates the provider's order, ``at_terminal`` while the patient pays
    on the terminal, then ``paid``, ``failed`` (refused card, or the order not created), ``expired``
    (nobody paid in time), ``cancelled`` (here or on the terminal; ``cancelling`` while the provider
    confirms) or ``returned`` (refunded). The payment is registered on the charge only from the
    order the provider confirms when asked. ``reason`` is a code, never the provider's text. The
    card's digits never come here.
    """

    class Status(models.TextChoices):
        PENDING = "pending", gettext_lazy("Enviando")
        AT_TERMINAL = "at_terminal", gettext_lazy("Na maquininha")
        PAID = "paid", gettext_lazy("Pago")
        CANCELLING = "cancelling", gettext_lazy("Cancelando")
        CANCELLED = "cancelled", gettext_lazy("Cancelado")
        FAILED = "failed", gettext_lazy("Recusado")
        EXPIRED = "expired", gettext_lazy("Tempo esgotado")
        RETURNED = "returned", gettext_lazy("Devolvido")

    class CardType(models.TextChoices):
        ANY = "any", gettext_lazy("O paciente escolhe")
        DEBIT = "debit_card", gettext_lazy("Débito")
        CREDIT = "credit_card", gettext_lazy("Crédito")

    account = models.ForeignKey(PaymentAccount, on_delete=models.PROTECT, related_name="+")
    charge = models.ForeignKey("med_finance.Charge", on_delete=models.PROTECT, related_name="+")
    terminal_id = models.CharField(max_length=64)
    terminal_name = models.CharField(max_length=60, blank=True)
    amount = models.PositiveBigIntegerField()
    card_type = models.CharField(max_length=12, choices=CardType.choices, default=CardType.ANY)
    installments = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    reason = models.CharField(max_length=40, blank=True)
    provider_order_id = models.CharField(max_length=64, blank=True)
    provider_payment_id = models.CharField(max_length=64, blank=True)
    payment = models.ForeignKey(
        "med_finance.Payment", on_delete=models.PROTECT, related_name="+", null=True, blank=True
    )
    paid_at = models.DateTimeField(null=True, blank=True)
    requested_by = models.UUIDField()
    immutable_fields = (
        "account_id",
        "charge_id",
        "terminal_id",
        "terminal_name",
        "amount",
        "card_type",
        "installments",
        "requested_by",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(condition=Q(amount__gte=1), name="med_online_payments_terminal_amount"),
            models.CheckConstraint(
                condition=Q(installments__gte=1, installments__lte=12), name="med_online_payments_terminal_installments"
            ),
            models.UniqueConstraint(
                fields=("organization", "provider_order_id"),
                condition=~Q(provider_order_id=""),
                name="med_online_payments_one_charge_per_order",
            ),
        ]
        ordering = ("created_at", "sysid")


class DunningNotice(OrganizationRecord):
    """One step of the dunning scale for an overdue charge (#130): its link and the message.

    ``waiting`` until the link has the provider's page, then ``sent`` (the message was asked to the
    Mensagens app) or ``skipped`` with a code: paid, cancelled, the link failed or no messages app.
    A charge gets each step once. ``channel`` is the one the message left by; it stays empty when the
    message was refused on the spot (no consent, no contact) and in the steps of before 0.6.0.
    """

    class Status(models.TextChoices):
        WAITING = "waiting", gettext_lazy("Aguardando o link")
        SENT = "sent", gettext_lazy("Enviada")
        SKIPPED = "skipped", gettext_lazy("Não enviada")

    account = models.ForeignKey(PaymentAccount, on_delete=models.PROTECT, related_name="+")
    charge = models.ForeignKey("med_finance.Charge", on_delete=models.PROTECT, related_name="+")
    patient_id = models.UUIDField()
    step = models.PositiveSmallIntegerField()
    days_overdue = models.PositiveSmallIntegerField()
    link = models.ForeignKey(PaymentLink, on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.WAITING)
    reason = models.CharField(max_length=40, blank=True)
    message_id = models.UUIDField(null=True, blank=True)
    channel = models.CharField(max_length=10, blank=True, default="")
    immutable_fields = ("account_id", "charge_id", "patient_id", "step", "days_overdue")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(fields=("organization", "charge", "step"), name="med_online_payments_one_step"),
            models.CheckConstraint(condition=Q(step__gte=1, step__lte=3), name="med_online_payments_dunning_step"),
        ]
        indexes = [
            models.Index(fields=("organization", "link", "status"), name="med_onl_dunning_link_idx"),
        ]
        ordering = ("created_at", "sysid")


class BankStatement(OrganizationRecord):
    """One imported bank statement in OFX (#116), for one account of the clinic's ledger.

    Never the file: its SHA-256 (the same file imported again is the same import), the account's
    digest and last four digits as the file names them, the period, how many lines were new and how
    many were already here, and who imported. ``ledger_account_id`` is the ledger account the
    statement is reconciled with, read only through ``LedgerService``.
    """

    account = models.ForeignKey(PaymentAccount, on_delete=models.PROTECT, related_name="+")
    ledger_account_id = models.UUIDField()
    file_digest = models.CharField(max_length=64)
    account_key = models.CharField(max_length=64)
    account_hint = models.CharField(max_length=4, blank=True)
    start = models.DateField(null=True, blank=True)
    end = models.DateField(null=True, blank=True)
    new_lines = models.PositiveIntegerField(default=0)
    repeated_lines = models.PositiveIntegerField(default=0)
    imported_by = models.UUIDField()
    immutable_fields = (
        "account_id",
        "ledger_account_id",
        "file_digest",
        "account_key",
        "account_hint",
        "start",
        "end",
        "new_lines",
        "repeated_lines",
        "imported_by",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "ledger_account_id", "file_digest"), name="med_online_payments_one_import"
            ),
        ]
        ordering = ("created_at", "sysid")


class BankLine(OrganizationRecord):
    """One transaction of a bank statement (#116), from the import to the pair the manager confirms.

    ``fitid`` is the bank's id, unique in the account (``account_key``); ``fingerprint`` (day, amount
    and text) catches the bank that changes it between exports. ``amount`` is signed centavos,
    positive for money in. ``description`` is the bank's text and may name the payer: personal
    data, shown only to who reconciles. ``open`` until the manager confirms its pair in the ledger
    (``matched``, the ledger line and entry) or sets it aside (``ignored``); a suggestion never
    matches by itself. Nothing is deleted: undoing a pair reopens the line.
    """

    class Status(models.TextChoices):
        OPEN = "open", gettext_lazy("A conciliar")
        MATCHED = "matched", gettext_lazy("Conciliada")
        IGNORED = "ignored", gettext_lazy("Sem par no livro")

    account = models.ForeignKey(PaymentAccount, on_delete=models.PROTECT, related_name="+")
    statement = models.ForeignKey(BankStatement, on_delete=models.PROTECT, related_name="+")
    ledger_account_id = models.UUIDField()
    account_key = models.CharField(max_length=64)
    fitid = models.CharField(max_length=255)
    fingerprint = models.CharField(max_length=64)
    posted_on = models.DateField()
    amount = models.BigIntegerField()
    kind = models.CharField(max_length=20, blank=True)
    description = models.CharField(max_length=512, blank=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.OPEN)
    ledger_line_id = models.UUIDField(null=True, blank=True)
    ledger_entry_id = models.UUIDField(null=True, blank=True)
    decided_by = models.UUIDField(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = (
        "account_id",
        "statement_id",
        "ledger_account_id",
        "account_key",
        "fitid",
        "fingerprint",
        "posted_on",
        "amount",
        "kind",
        "description",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "account_key", "fitid"), name="med_online_payments_one_bank_line"
            ),
            models.UniqueConstraint(
                fields=("organization", "ledger_line_id"),
                condition=Q(status="matched"),
                name="med_online_payments_one_pair",
            ),
            models.CheckConstraint(
                condition=~Q(status="matched") | Q(ledger_line_id__isnull=False, ledger_entry_id__isnull=False),
                name="med_online_payments_pair_has_line",
            ),
            models.CheckConstraint(condition=~Q(amount=0), name="med_online_payments_bank_line_amount"),
        ]
        indexes = [
            models.Index(
                fields=("organization", "ledger_account_id", "status", "posted_on"),
                name="med_online_payments_bank_open",
            ),
            models.Index(fields=("organization", "account_key", "fingerprint"), name="med_online_payments_bank_fp"),
        ]
        ordering = ("posted_on", "created_at", "sysid")
