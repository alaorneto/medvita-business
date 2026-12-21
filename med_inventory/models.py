"""Tables of the Estoque app: the book (container), its items and locations, the lots, the movements and the counts.

The book is the app's only container; everything else derives from it (``access_parent``). The
balance of an item in a location (and lot) is the sum of its movements: a movement is never
changed, a mistake is undone by another movement (ADR, ``docs/adr.md``). Rows of Medvita Core (the
supplier, the bill, the encounter's item) are referenced by ``PROTECT`` foreign keys or by id and
read only through their services. Nothing is ever deleted.
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SealableMixin, SecuredRecord


class StockBook(SecuredRecord):
    """The book of the organization's stock: one per organization, made by the setup."""

    name = models.CharField(max_length=120)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class Item(OrganizationRecord):
    """A material, medication or vaccine the clinic keeps, counted in one unit."""

    class Kind(models.TextChoices):
        MATERIAL = "material", gettext_lazy("Material")
        MEDICATION = "medication", gettext_lazy("Medicamento")
        VACCINE = "vaccine", gettext_lazy("Vacina")

    book = models.ForeignKey(StockBook, on_delete=models.PROTECT, related_name="+")
    # From the core's numbering (``IT000001``).
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=12, choices=Kind.choices, default=Kind.MATERIAL)
    # "un", "ml", "frasco": what one of the quantity is.
    unit = models.CharField(max_length=20)
    # Whether every entry names a lot with its expiry (medications and vaccines).
    tracks_lots = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    immutable_fields = frozenset({"book_id", "code", "unit", "tracks_lots"})

    class Meta(OrganizationRecord.Meta):
        ordering = ("name", "sysid")
        constraints = (
            *OrganizationRecord.Meta.constraints,
            models.UniqueConstraint(fields=("book", "code"), name="med_inventory_item_code"),
        )


class Location(OrganizationRecord):
    """Where the stock is kept: the pharmacy, the vaccine room, a consulting room's cabinet."""

    book = models.ForeignKey(StockBook, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)

    immutable_fields = frozenset({"book_id"})

    class Meta(OrganizationRecord.Meta):
        ordering = ("name", "sysid")


class Lot(OrganizationRecord):
    """A lot of an item, with its expiry; made by the first entry that names it."""

    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="+")
    number = models.CharField(max_length=40)
    expires_on = models.DateField(null=True, blank=True)
    # When the alert of its expiry went out, so that it goes once.
    expiry_alerted_at = models.DateTimeField(null=True, blank=True)

    immutable_fields = frozenset({"item_id", "number", "expires_on"})

    class Meta(OrganizationRecord.Meta):
        ordering = ("expires_on", "number", "sysid")
        constraints = (
            *OrganizationRecord.Meta.constraints,
            models.UniqueConstraint(fields=("item", "number"), name="med_inventory_lot_number"),
        )


class Minimum(OrganizationRecord):
    """The least quantity of an item a location should keep; below it, an alert goes once."""

    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="+")
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=12, decimal_places=3)
    # Set when the alert went out, cleared when the balance is back at or above the minimum.
    alerted_at = models.DateTimeField(null=True, blank=True)

    immutable_fields = frozenset({"item_id", "location_id"})

    class Meta(OrganizationRecord.Meta):
        ordering = ("created_at", "sysid")
        constraints = (
            *OrganizationRecord.Meta.constraints,
            models.UniqueConstraint(fields=("item", "location"), name="med_inventory_one_minimum"),
            models.CheckConstraint(condition=Q(quantity__gte=0), name="med_inventory_minimum_positive"),
        )


class Count(SealableMixin, OrganizationRecord):
    """A periodic count of a location: opened, counted line by line and closed (sealed) with the adjustments."""

    class Status(models.TextChoices):
        OPEN = "open", gettext_lazy("Aberto")
        CLOSED = "closed", gettext_lazy("Fechado")

    book = models.ForeignKey(StockBook, on_delete=models.PROTECT, related_name="+")
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="+")
    # From the core's numbering (``IN000001``).
    code = models.CharField(max_length=20)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.OPEN)
    opened_by = models.ForeignKey("sk_accounts.User", on_delete=models.PROTECT, related_name="+")
    opened_at = models.DateTimeField()
    closed_by = models.ForeignKey("sk_accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    closed_at = models.DateTimeField(null=True, blank=True)

    immutable_fields = frozenset({"book_id", "location_id", "code", "opened_by_id", "opened_at"})
    seal_fields = ("book", "location", "code", "status", "opened_by", "opened_at", "closed_by", "closed_at")

    class Meta(OrganizationRecord.Meta):
        ordering = ("-opened_at", "sysid")
        constraints = (
            *OrganizationRecord.Meta.constraints,
            models.UniqueConstraint(
                fields=("location",), condition=Q(status="open"), name="med_inventory_one_open_count"
            ),
        )


class CountLine(OrganizationRecord):
    """One item and lot of a count: what the system had when the count opened and what was counted."""

    count = models.ForeignKey(Count, on_delete=models.PROTECT, related_name="+")
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="+")
    lot = models.ForeignKey(Lot, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    expected = models.DecimalField(max_digits=12, decimal_places=3)
    counted = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True)

    immutable_fields = frozenset({"count_id", "item_id", "lot_id", "expected"})

    class Meta(OrganizationRecord.Meta):
        ordering = ("created_at", "sysid")
        constraints = (
            *OrganizationRecord.Meta.constraints,
            models.UniqueConstraint(fields=("count", "item", "lot"), name="med_inventory_count_line"),
            models.CheckConstraint(
                condition=Q(counted__isnull=True) | Q(counted__gte=0), name="med_inventory_counted_positive"
            ),
        )


class Movement(OrganizationRecord):
    """One change of the balance: positive comes in, negative goes out. Never changed after it is made.

    A purchase keeps the bill the finance app made for it (or the refusal, as a code); a
    consumption of an encounter keeps the item consumed, and one of another app keeps its origin,
    each once.
    """

    class Kind(models.TextChoices):
        PURCHASE = "purchase", gettext_lazy("Entrada por compra")
        ADJUSTMENT = "adjustment", gettext_lazy("Ajuste")
        CONSUMPTION = "consumption", gettext_lazy("Consumo no atendimento")
        COUNT = "count", gettext_lazy("Diferença de inventário")
        APP = "app", gettext_lazy("Baixa por aplicativo")

    book = models.ForeignKey(StockBook, on_delete=models.PROTECT, related_name="+")
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="+")
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="+")
    lot = models.ForeignKey(Lot, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    quantity = models.DecimalField(max_digits=12, decimal_places=3)
    occurred_on = models.DateField()
    reason = models.CharField(max_length=200, blank=True)
    author = models.ForeignKey("sk_accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    # Of a purchase: the supplier, the amount in centavos and the bill of the finance app.
    supplier = models.ForeignKey(
        "med_finance.Supplier", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    amount = models.BigIntegerField(null=True, blank=True)
    bill = models.ForeignKey("med_finance.Bill", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    error = models.CharField(max_length=40, blank=True)
    # Of a consumption: the item of the encounter (``EncounterConsumption``), read only by its service.
    consumption_id = models.UUIDField(null=True, blank=True)
    encounter_id = models.UUIDField(null=True, blank=True)
    # Of an app's consumption (#37): which app and its own key.
    origin_app = models.CharField(max_length=64, blank=True)
    origin_key = models.CharField(max_length=120, blank=True)
    count = models.ForeignKey(Count, on_delete=models.PROTECT, null=True, blank=True, related_name="+")

    immutable_fields = frozenset(
        {
            "book_id",
            "item_id",
            "location_id",
            "lot_id",
            "kind",
            "quantity",
            "occurred_on",
            "reason",
            "author_id",
            "supplier_id",
            "amount",
            "consumption_id",
            "encounter_id",
            "origin_app",
            "origin_key",
            "count_id",
        }
    )

    class Meta(OrganizationRecord.Meta):
        ordering = ("-occurred_on", "-created_at", "sysid")
        constraints = (
            *OrganizationRecord.Meta.constraints,
            models.UniqueConstraint(
                fields=("consumption_id",), condition=Q(consumption_id__isnull=False), name="med_inventory_one_use"
            ),
            models.UniqueConstraint(
                fields=("origin_app", "origin_key"), condition=~Q(origin_app=""), name="med_inventory_one_origin"
            ),
            models.CheckConstraint(condition=~Q(quantity=0), name="med_inventory_quantity_not_zero"),
        )
        indexes = (models.Index(fields=("item", "location", "lot"), name="med_inventory_balance"),)
