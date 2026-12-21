"""Tables of the Equipamentos app: the book (container), the equipment, its plans, its service orders, uses and costs.

The book is the app's only container; everything else derives from it (``access_parent``). Rows of
Medvita Core (the professional, the supplier, the room, the encounter, the bill) are referenced by
``PROTECT`` foreign keys for integrity and read only through their services. Nothing is ever
deleted: an equipment leaves by ``retired``, a plan by ``is_active``, a service order is sealed when
closed (ADR, ``docs/adr.md``).
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SealableMixin, SecuredRecord


class EquipmentBook(SecuredRecord):
    """The book of the organization's equipment: one per organization, made by the setup."""

    name = models.CharField(max_length=120)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class Equipment(OrganizationRecord):
    """The record card of one piece of equipment: the inventory line the RDC 509/2021 asks for (#152)."""

    class Status(models.TextChoices):
        RECEIVED = "received", gettext_lazy("Recebido")
        IN_SERVICE = "in_service", gettext_lazy("Em uso")
        MAINTENANCE = "maintenance", gettext_lazy("Em manutenção")
        INACTIVE = "inactive", gettext_lazy("Inativo")
        RETIRED = "retired", gettext_lazy("Baixado")

    class RiskClass(models.TextChoices):
        I = "I", gettext_lazy("Classe I")  # noqa: E741 - the class's official name
        II = "II", gettext_lazy("Classe II")
        III = "III", gettext_lazy("Classe III")
        IV = "IV", gettext_lazy("Classe IV")

    class RetiredReason(models.TextChoices):
        DISCARDED = "discarded", gettext_lazy("Descarte")
        DONATED = "donated", gettext_lazy("Doação")
        SOLD = "sold", gettext_lazy("Venda")
        LOST = "lost", gettext_lazy("Perda ou roubo")

    book = models.ForeignKey(EquipmentBook, on_delete=models.PROTECT, related_name="+")
    # The patrimonial code, from the core's numbering (``EQ000001``).
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=120)
    # What it is ("Ultrassom", "Autoclave"): free text, the filter of the list.
    kind = models.CharField(max_length=80)
    manufacturer = models.CharField(max_length=120, blank=True)
    model = models.CharField(max_length=120, blank=True)
    serial_number = models.CharField(max_length=80, blank=True)
    # The number of the registration or notification at Anvisa (11 digits), empty when exempt.
    anvisa_registration = models.CharField(max_length=11, blank=True)
    risk_class = models.CharField(max_length=3, choices=RiskClass.choices, blank=True)
    location = models.CharField(max_length=120, blank=True)
    responsible = models.ForeignKey(
        "med_scheduling.Professional", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    supplier = models.ForeignKey(
        "med_finance.Supplier", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    # The resource of the schedule this equipment is (kind "equipment"), when it is booked.
    room = models.ForeignKey("med_scheduling.Room", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    acquired_on = models.DateField(null=True, blank=True)
    warranty_until = models.DateField(null=True, blank=True)
    # Money in centavos; the depreciation is linear by the useful life down to the residual value.
    acquisition_value = models.BigIntegerField(null=True, blank=True)
    useful_life_months = models.PositiveIntegerField(null=True, blank=True)
    residual_value = models.BigIntegerField(default=0)
    usage_count = models.PositiveBigIntegerField(default=0)
    notes = models.TextField(max_length=2000, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.RECEIVED)
    retired_reason = models.CharField(max_length=12, choices=RetiredReason.choices, blank=True)
    immutable_fields = ("book_id", "code")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "code"), condition=Q(deleted_at__isnull=True), name="med_equipment_code"
            ),
            models.UniqueConstraint(
                fields=("organization", "book", "serial_number"),
                condition=Q(deleted_at__isnull=True) & ~Q(serial_number=""),
                name="med_equipment_serial",
            ),
            models.CheckConstraint(
                condition=Q(acquisition_value__isnull=True) | Q(acquisition_value__gte=0),
                name="med_equipment_value",
            ),
            models.CheckConstraint(condition=Q(residual_value__gte=0), name="med_equipment_residual"),
        ]
        indexes = [models.Index(fields=("organization", "status"), name="med_equipment_status")]
        ordering = ("code", "sysid")


class EquipmentEvent(OrganizationRecord):
    """One step of the lifecycle of an equipment, with its date, reason and author: its timeline (#152)."""

    equipment = models.ForeignKey(Equipment, on_delete=models.PROTECT, related_name="+")
    from_status = models.CharField(max_length=12, blank=True)
    to_status = models.CharField(max_length=12)
    occurred_on = models.DateField()
    reason = models.CharField(max_length=200, blank=True)
    author = models.ForeignKey("sk_accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    immutable_fields = ("equipment_id", "from_status", "to_status", "occurred_on", "reason", "author_id")

    class Meta(OrganizationRecord.Meta):
        ordering = ("occurred_on", "created_at", "sysid")


class MaintenancePlan(OrganizationRecord):
    """What must be done to an equipment and how often: preventive, calibration, electrical safety (#153).

    The next due date counts from the last service order closed for the plan, or from ``starts_on``
    before the first; a plan by usage counts the uses since then (``last_done_uses``).
    """

    class Kind(models.TextChoices):
        PREVENTIVE = "preventive", gettext_lazy("Manutenção preventiva")
        CALIBRATION = "calibration", gettext_lazy("Calibração")
        ELECTRICAL_SAFETY = "electrical_safety", gettext_lazy("Segurança elétrica")
        QUALIFICATION = "qualification", gettext_lazy("Qualificação")

    class Unit(models.TextChoices):
        DAYS = "days", gettext_lazy("dias")
        MONTHS = "months", gettext_lazy("meses")
        USES = "uses", gettext_lazy("usos")

    class Executor(models.TextChoices):
        INTERNAL = "internal", gettext_lazy("Equipe interna")
        SUPPLIER = "supplier", gettext_lazy("Fornecedor")

    equipment = models.ForeignKey(Equipment, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    description = models.CharField(max_length=200, blank=True)
    interval = models.PositiveIntegerField()
    unit = models.CharField(max_length=8, choices=Unit.choices)
    executor = models.CharField(max_length=10, choices=Executor.choices, default=Executor.INTERNAL)
    supplier = models.ForeignKey(
        "med_finance.Supplier", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    # How early the plan turns "A vencer": days for a plan by time, uses for a plan by usage.
    notice = models.PositiveIntegerField(default=30)
    starts_on = models.DateField()
    last_done_on = models.DateField(null=True, blank=True)
    last_done_uses = models.PositiveBigIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    immutable_fields = ("equipment_id",)

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(condition=Q(interval__gt=0), name="med_equipment_plan_interval"),
        ]
        ordering = ("created_at", "sysid")


class ServiceOrder(SealableMixin, OrganizationRecord):
    """One intervention on an equipment, from its opening to its sealed close (#154).

    Opening puts the equipment in maintenance and blocks its resource in the schedule; the close
    records the result, the costs and the report, reschedules the plan and is sealed: a closed order
    never changes, and its attachments (the certificate) freeze with it.
    """

    class Kind(models.TextChoices):
        PREVENTIVE = "preventive", gettext_lazy("Preventiva")
        CORRECTIVE = "corrective", gettext_lazy("Corretiva")
        CALIBRATION = "calibration", gettext_lazy("Calibração")
        ELECTRICAL_SAFETY = "electrical_safety", gettext_lazy("Segurança elétrica")
        QUALIFICATION = "qualification", gettext_lazy("Qualificação")

    class Status(models.TextChoices):
        OPEN = "open", gettext_lazy("Aberta")
        CLOSED = "closed", gettext_lazy("Fechada")

    class Result(models.TextChoices):
        APPROVED = "approved", gettext_lazy("Aprovado")
        RESTRICTED = "restricted", gettext_lazy("Aprovado com restrição")
        FAILED = "failed", gettext_lazy("Reprovado")

    equipment = models.ForeignKey(Equipment, on_delete=models.PROTECT, related_name="+")
    plan = models.ForeignKey(MaintenancePlan, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    # The order's number, from the core's numbering (``OS000001``).
    code = models.CharField(max_length=20)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    problem = models.TextField(max_length=2000, blank=True)
    executor = models.CharField(max_length=10, choices=MaintenancePlan.Executor.choices)
    supplier = models.ForeignKey(
        "med_finance.Supplier", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.OPEN)
    opened_at = models.DateTimeField()
    # The block of the equipment's resource in the schedule while the order is open.
    room_block = models.ForeignKey(
        "med_scheduling.RoomBlock", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    performed_on = models.DateField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    result = models.CharField(max_length=12, choices=Result.choices, blank=True)
    restriction = models.CharField(max_length=500, blank=True)
    report = models.TextField(max_length=4000, blank=True)
    parts_cost = models.BigIntegerField(default=0)
    service_cost = models.BigIntegerField(default=0)
    immutable_fields = ("equipment_id", "plan_id", "code", "kind", "opened_at")
    seal_fields = (
        "equipment",
        "plan",
        "code",
        "kind",
        "problem",
        "executor",
        "supplier",
        "status",
        "opened_at",
        "performed_on",
        "closed_at",
        "result",
        "restriction",
        "report",
        "parts_cost",
        "service_cost",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "code"), condition=Q(deleted_at__isnull=True), name="med_equipment_order_code"
            ),
            models.CheckConstraint(
                condition=Q(parts_cost__gte=0) & Q(service_cost__gte=0), name="med_equipment_order_costs"
            ),
        ]
        indexes = [models.Index(fields=("organization", "status"), name="med_equipment_order_status")]
        ordering = ("-opened_at", "sysid")


class EquipmentUse(OrganizationRecord):
    """One use of an equipment in an encounter, from the items consumed the professional signed (#155).

    Never the patient: the encounter, its professional and the time, which is what the sharing of
    the revenue by use needs.
    """

    equipment = models.ForeignKey(Equipment, on_delete=models.PROTECT, related_name="+")
    consumption = models.ForeignKey("med_records.EncounterConsumption", on_delete=models.PROTECT, related_name="+")
    encounter = models.ForeignKey("med_records.Encounter", on_delete=models.PROTECT, related_name="+")
    professional = models.ForeignKey(
        "med_scheduling.Professional", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    # The appointment of the encounter, when it came from the schedule: what ties the use to the
    # charge paid, for the sharing of the revenue by equipment (#159).
    appointment = models.ForeignKey(
        "med_scheduling.Appointment", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    # "Ultrassom (EQ000001)" when it was used: what the other apps show without reading this one.
    label = models.CharField(max_length=160, blank=True)
    used_at = models.DateTimeField()
    quantity = models.PositiveIntegerField(default=1)
    immutable_fields = (
        "equipment_id",
        "consumption_id",
        "encounter_id",
        "professional_id",
        "appointment_id",
        "label",
        "used_at",
        "quantity",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "consumption"),
                condition=Q(deleted_at__isnull=True),
                name="med_equipment_one_use_per_item",
            ),
        ]
        indexes = [models.Index(fields=("organization", "equipment", "used_at"), name="med_equipment_use_time")]
        ordering = ("used_at", "sysid")


class Cost(OrganizationRecord):
    """A cost of an equipment sent to the bills to pay of the finance app: the acquisition or an order (#156).

    ``bill`` is empty while the finance app has not taken it; ``error`` says why, as a code.
    """

    class Origin(models.TextChoices):
        ACQUISITION = "acquisition", gettext_lazy("Aquisição")
        SERVICE_ORDER = "service_order", gettext_lazy("Ordem de serviço")

    equipment = models.ForeignKey(Equipment, on_delete=models.PROTECT, related_name="+")
    # "Ultrassom (EQ000001)" when the cost was recorded, for the other apps' pages.
    label = models.CharField(max_length=160, blank=True)
    origin = models.CharField(max_length=14, choices=Origin.choices)
    order = models.ForeignKey(ServiceOrder, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    supplier = models.ForeignKey("med_finance.Supplier", on_delete=models.PROTECT, related_name="+")
    category = models.CharField(max_length=81)
    amount = models.BigIntegerField()
    occurred_on = models.DateField()
    due_date = models.DateField()
    bill = models.ForeignKey("med_finance.Bill", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    error = models.CharField(max_length=40, blank=True)
    immutable_fields = ("equipment_id", "origin", "order_id", "amount", "occurred_on")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(condition=Q(amount__gt=0), name="med_equipment_cost_amount"),
            models.UniqueConstraint(
                fields=("organization", "order"),
                condition=Q(deleted_at__isnull=True, order__isnull=False),
                name="med_equipment_one_cost_per_order",
            ),
            models.UniqueConstraint(
                fields=("organization", "equipment"),
                condition=Q(deleted_at__isnull=True, origin="acquisition"),
                name="med_equipment_one_acquisition",
            ),
        ]
        ordering = ("occurred_on", "sysid")


class ExportLog(OrganizationRecord):
    """Who exported which list of the book, and of which period (#157): the export is audited."""

    class Kind(models.TextChoices):
        INVENTORY = "inventory", gettext_lazy("Inventário")
        ORDERS = "orders", gettext_lazy("Ordens de serviço")

    book = models.ForeignKey(EquipmentBook, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    period_start = models.DateField(null=True, blank=True)
    period_end = models.DateField(null=True, blank=True)
    rows = models.PositiveIntegerField()
    author = models.ForeignKey("sk_accounts.User", on_delete=models.PROTECT, related_name="+")
    immutable_fields = ("book_id", "kind", "period_start", "period_end", "rows", "author_id")

    class Meta(OrganizationRecord.Meta):
        ordering = ("created_at", "sysid")
