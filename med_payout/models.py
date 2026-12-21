"""Tables of the Repasse e rateio app: the book (container), its members, groups and rules, the facts and the closings.

The book is the managers' container; everything they work on derives from it (``access_parent``).
The statement of a professional is a container of its own, owned by the professional's user, so
that only that person and the clinic's administration read it: one professional never reads
another's (#58). Rows of Medvita Core (the professional, the supplier, the bill) are referenced by
``PROTECT`` foreign keys and read only through their services; the equipment of the optional
Equipamentos app is kept by its ``sysid`` and the label its events carry, never as a foreign key.
Money is in integer centavos, percentages in basis points (10000 = 100%). Nothing is deleted: a
rule or a group leaves by ``is_active``, a closing is sealed.
"""

from __future__ import annotations

from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SealableMixin, SecuredRecord


class PayoutBook(SecuredRecord):
    """The book of the sharing of the organization: one per organization, made by the setup."""

    name = models.CharField(max_length=120)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class Member(OrganizationRecord):
    """A professional who takes part in the sharing, with the supplier of the finance app that receives (#55)."""

    book = models.ForeignKey(PayoutBook, on_delete=models.PROTECT, related_name="+")
    professional = models.ForeignKey("med_scheduling.Professional", on_delete=models.PROTECT, related_name="+")
    supplier = models.ForeignKey("med_finance.Supplier", on_delete=models.PROTECT, related_name="+")
    is_active = models.BooleanField(default=True)
    immutable_fields = ("book_id", "professional_id")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "book", "professional"),
                condition=Q(deleted_at__isnull=True),
                name="med_payout_one_member_per_professional",
            ),
        ]
        ordering = ("created_at", "sysid")


class ShareGroup(OrganizationRecord):
    """A set of members that divide the expenses of a rule (a partnership, the team of a room)."""

    book = models.ForeignKey(PayoutBook, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)
    immutable_fields = ("book_id",)

    class Meta(OrganizationRecord.Meta):
        ordering = ("name", "sysid")


class GroupMember(OrganizationRecord):
    """A member in a group; leaving the group is ``is_active`` false."""

    group = models.ForeignKey(ShareGroup, on_delete=models.PROTECT, related_name="+")
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="+")
    is_active = models.BooleanField(default=True)
    immutable_fields = ("group_id", "member_id")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "group", "member"),
                condition=Q(deleted_at__isnull=True),
                name="med_payout_member_once_in_group",
            ),
        ]
        ordering = ("created_at", "sysid")


class RevenueRule(OrganizationRecord):
    """How the revenue of a professional's items is shared, in a period of validity (#55, #159).

    The rule is chosen by the executing professional and, the more specific first, by the item's
    code (a price item or the billing code of a kind of appointment) and by an equipment used in the
    appointment. Its shares go to members; what they do not take stays with the clinic.
    """

    class Basis(models.TextChoices):
        GROSS = "gross", gettext_lazy("Sobre o valor pago")
        NET = "net", gettext_lazy("Sobre o líquido de taxas")

    book = models.ForeignKey(PayoutBook, on_delete=models.PROTECT, related_name="+")
    professional = models.ForeignKey("med_scheduling.Professional", on_delete=models.PROTECT, related_name="+")
    item_code = models.CharField(max_length=40, blank=True)
    equipment_id = models.UUIDField(null=True, blank=True)
    equipment_label = models.CharField(max_length=160, blank=True)
    basis = models.CharField(max_length=5, choices=Basis.choices, default=Basis.GROSS)
    starts_on = models.DateField()
    ends_on = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    immutable_fields = ("book_id", "professional_id", "item_code", "equipment_id")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(
                condition=Q(ends_on__isnull=True) | Q(ends_on__gte=F("starts_on")), name="med_payout_revenue_window"
            ),
        ]
        indexes = [models.Index(fields=("organization", "professional", "starts_on"), name="med_payout_revenue_rule")]
        ordering = ("starts_on", "sysid")


class RevenueShare(OrganizationRecord):
    """One beneficiary of a revenue rule: a percentage of the base or a fixed amount per unit of the item."""

    class Kind(models.TextChoices):
        PERCENT = "percent", gettext_lazy("Percentual")
        FIXED = "fixed", gettext_lazy("Valor fixo por item")

    rule = models.ForeignKey(RevenueRule, on_delete=models.PROTECT, related_name="+")
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=7, choices=Kind.choices)
    value = models.PositiveIntegerField()
    immutable_fields = ("rule_id", "member_id", "kind", "value")

    class Meta(OrganizationRecord.Meta):
        ordering = ("created_at", "sysid")


class ExpenseRule(OrganizationRecord):
    """How an expense category (and optionally an equipment) is divided among a group (#158, #159)."""

    class Method(models.TextChoices):
        PERCENT = "percent", gettext_lazy("Percentual por profissional")
        EQUAL = "equal", gettext_lazy("Partes iguais")
        REVENUE = "revenue", gettext_lazy("Proporcional à receita partilhada")
        USAGE = "usage", gettext_lazy("Proporcional ao uso do equipamento")

    book = models.ForeignKey(PayoutBook, on_delete=models.PROTECT, related_name="+")
    group = models.ForeignKey(ShareGroup, on_delete=models.PROTECT, related_name="+")
    category = models.CharField(max_length=60)
    equipment_id = models.UUIDField(null=True, blank=True)
    equipment_label = models.CharField(max_length=160, blank=True)
    method = models.CharField(max_length=8, choices=Method.choices)
    starts_on = models.DateField()
    ends_on = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    immutable_fields = ("book_id", "group_id", "category", "equipment_id", "method")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(
                condition=Q(ends_on__isnull=True) | Q(ends_on__gte=F("starts_on")), name="med_payout_expense_window"
            ),
            models.CheckConstraint(
                condition=~Q(method="usage") | Q(equipment_id__isnull=False), name="med_payout_usage_needs_equipment"
            ),
        ]
        ordering = ("starts_on", "sysid")


class ExpenseShare(OrganizationRecord):
    """The percentage of a member in an expense rule divided by percentage (the shares add up to 100%)."""

    rule = models.ForeignKey(ExpenseRule, on_delete=models.PROTECT, related_name="+")
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="+")
    value = models.PositiveIntegerField()
    immutable_fields = ("rule_id", "member_id", "value")

    class Meta(OrganizationRecord.Meta):
        ordering = ("created_at", "sysid")


class PaymentNotice(OrganizationRecord):
    """A payment or its reversal, from the finance app's events: what the closing shares (#56).

    A reversal is its own notice, with the time it happened: one after a closing falls in the next
    period, as an adjustment. ``closing`` is set by the closing that took it.
    """

    class Kind(models.TextChoices):
        PAYMENT = "payment", gettext_lazy("Pagamento")
        REVERSAL = "reversal", gettext_lazy("Estorno")

    book = models.ForeignKey(PayoutBook, on_delete=models.PROTECT, related_name="+")
    payment = models.ForeignKey("med_finance.Payment", on_delete=models.PROTECT, related_name="+")
    charge = models.ForeignKey("med_finance.Charge", on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=8, choices=Kind.choices)
    amount = models.PositiveIntegerField()
    occurred_at = models.DateTimeField()
    closing = models.ForeignKey("Closing", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    immutable_fields = ("book_id", "payment_id", "charge_id", "kind", "amount", "occurred_at")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "payment", "kind"),
                condition=Q(deleted_at__isnull=True),
                name="med_payout_one_notice_per_payment",
            ),
        ]
        indexes = [models.Index(fields=("organization", "closing", "occurred_at"), name="med_payout_notice_open")]
        ordering = ("occurred_at", "sysid")


class UseFact(OrganizationRecord):
    """A use of an equipment, from ``med_equipment.equipment_used``: the event's fields, never the patient (#159)."""

    book = models.ForeignKey(PayoutBook, on_delete=models.PROTECT, related_name="+")
    use_id = models.UUIDField()
    equipment_id = models.UUIDField()
    label = models.CharField(max_length=160, blank=True)
    appointment_id = models.UUIDField(null=True, blank=True)
    professional_id = models.UUIDField(null=True, blank=True)
    quantity = models.PositiveIntegerField(default=1)
    used_at = models.DateTimeField()
    immutable_fields = ("book_id", "use_id", "equipment_id", "appointment_id", "professional_id", "quantity", "used_at")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "use_id"), condition=Q(deleted_at__isnull=True), name="med_payout_one_use_fact"
            ),
        ]
        indexes = [models.Index(fields=("organization", "equipment_id", "used_at"), name="med_payout_use_time")]
        ordering = ("used_at", "sysid")


class CostFact(OrganizationRecord):
    """A cost of an equipment, from ``med_equipment.cost_recorded``: what ties its bill to the equipment (#159)."""

    book = models.ForeignKey(PayoutBook, on_delete=models.PROTECT, related_name="+")
    cost_id = models.UUIDField()
    equipment_id = models.UUIDField()
    label = models.CharField(max_length=160, blank=True)
    category = models.CharField(max_length=60, blank=True)
    amount = models.PositiveIntegerField(default=0)
    immutable_fields = ("book_id", "cost_id", "equipment_id", "category", "amount")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "cost_id"),
                condition=Q(deleted_at__isnull=True),
                name="med_payout_one_cost_fact",
            ),
        ]
        ordering = ("created_at", "sysid")


class Closing(SealableMixin, OrganizationRecord):
    """The closing of a period: what each member received and paid, sealed when made (#56)."""

    book = models.ForeignKey(PayoutBook, on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=20)
    start = models.DateField()
    end = models.DateField()
    revenue_total = models.BigIntegerField(default=0)
    expense_total = models.BigIntegerField(default=0)
    clinic_revenue = models.BigIntegerField(default=0)
    clinic_expense = models.BigIntegerField(default=0)
    unread = models.PositiveIntegerField(default=0)
    closed_at = models.DateTimeField()
    closed_by = models.ForeignKey("sk_accounts.User", on_delete=models.PROTECT, related_name="+")
    immutable_fields = ("book_id",)
    seal_fields = (
        "book",
        "code",
        "start",
        "end",
        "revenue_total",
        "expense_total",
        "clinic_revenue",
        "clinic_expense",
        "unread",
        "closed_at",
        "closed_by",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(condition=Q(end__gte=F("start")), name="med_payout_closing_window"),
            models.UniqueConstraint(
                fields=("organization", "book", "start"),
                condition=Q(deleted_at__isnull=True),
                name="med_payout_one_closing_per_start",
            ),
        ]
        ordering = ("-start", "sysid")


class Settlement(OrganizationRecord):
    """One member in a closing: revenue, expenses, the balance carried and the bill of a positive balance (#56, #57).

    ``lines`` is the breakdown, a list of ``[kind, key, label, amount]`` with kind ``revenue``,
    ``expense`` or ``equipment``; written once with the closing.
    """

    closing = models.ForeignKey(Closing, on_delete=models.PROTECT, related_name="+")
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="+")
    revenue = models.BigIntegerField(default=0)
    expense = models.BigIntegerField(default=0)
    carried_in = models.BigIntegerField(default=0)
    balance = models.BigIntegerField(default=0)
    carried_out = models.BigIntegerField(default=0)
    lines = models.JSONField(default=list)
    bill = models.ForeignKey("med_finance.Bill", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    error = models.CharField(max_length=40, blank=True)
    immutable_fields = (
        "closing_id",
        "member_id",
        "revenue",
        "expense",
        "carried_in",
        "balance",
        "carried_out",
        "lines",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "closing", "member"),
                condition=Q(deleted_at__isnull=True),
                name="med_payout_one_settlement_per_member",
            ),
            models.CheckConstraint(condition=Q(carried_out__lte=0), name="med_payout_carried_out_not_positive"),
        ]
        ordering = ("created_at", "sysid")


class Statement(SecuredRecord):
    """The statement of one professional for one closing, owned by the professional's user (#58).

    A copy of the settlement's numbers and breakdown, written once with the sealed closing and never
    changed: the professional reads it (and prints it) without reading the book, nor anyone else's.
    """

    settlement = models.ForeignKey(Settlement, on_delete=models.PROTECT, related_name="+")
    professional = models.ForeignKey("med_scheduling.Professional", on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=20)
    start = models.DateField()
    end = models.DateField()
    revenue = models.BigIntegerField(default=0)
    expense = models.BigIntegerField(default=0)
    carried_in = models.BigIntegerField(default=0)
    balance = models.BigIntegerField(default=0)
    carried_out = models.BigIntegerField(default=0)
    lines = models.JSONField(default=list)
    immutable_fields = (
        "settlement_id",
        "professional_id",
        "code",
        "start",
        "end",
        "revenue",
        "expense",
        "carried_in",
        "balance",
        "carried_out",
        "lines",
    )

    class Meta(SecuredRecord.Meta):
        constraints = SecuredRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "settlement"),
                condition=Q(deleted_at__isnull=True),
                name="med_payout_one_statement_per_settlement",
            ),
        ]
        ordering = ("-start", "sysid")
