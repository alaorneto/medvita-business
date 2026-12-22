"""InventoryService: the clinic's stock by location and lot, its entries, consumption, alerts and counts.

The contract of the suite: keyword-only methods with ``actor``, frozen DTOs, ``expected_revision``
on changes, ``idempotency_key`` on creations. The book (``StockBook``) holds the items and the
locations; the balance is the sum of the movements and is never written. The supplier and the bill
of a purchase are read and made through the finance's services; the item consumed in an encounter
reaches this app by the record's event and is read by ``RecordsService.consumption_notice``.

Other apps (the specialty add-ons, #37) read the items, lots and balances and record a consumption
through this service, never the tables. Quantities are decimals of up to three places; money is in
integer centavos.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from django.db.models import Sum
from django.utils import timezone
from django.utils.translation import gettext

from skeleton.service_api import (
    Conflict,
    Forbidden,
    InvalidInput,
    NotFound,
    ServiceAPI,
    as_utc,
    as_uuid,
    service_method,
)

from .models import Count, CountLine, Item, Location, Lot, Minimum, Movement, StockBook

APP_LABEL = "med_inventory"
BOOK_TABLE = "med_inventory.stockbook"
COUNT_TABLE = "med_inventory.count"
ITEM_SEQUENCE = "med_inventory.item"
COUNT_SEQUENCE = "med_inventory.count"
PROVIDER = "med_inventory.stock"
EXPIRY_DAYS = 30
MAX_QUANTITY = Decimal("99999")
BOARD_STATES = ("", "below", "expired")
# The most urgent first: what cannot be used, what is missing, what is about to expire.
URGENCY = {"negative": 0, "expired": 1, "below_minimum": 2, "expiring": 3, "ok": 4}
ZERO = Decimal("0")


# ------------------------------------------------------------------------------------ DTOs


@dataclass(frozen=True, slots=True)
class BookInfo:
    sysid: UUID
    name: str
    writable: bool
    revision: int


@dataclass(frozen=True, slots=True)
class ItemInfo:
    sysid: UUID
    code: str
    name: str
    kind: str
    unit: str
    tracks_lots: bool
    is_active: bool
    revision: int


@dataclass(frozen=True, slots=True)
class LocationInfo:
    sysid: UUID
    name: str
    is_active: bool
    revision: int


@dataclass(frozen=True, slots=True)
class LotInfo:
    sysid: UUID
    item_id: UUID
    number: str
    expires_on: date | None


@dataclass(frozen=True, slots=True)
class BalanceInfo:
    """The balance of an item in a location, by lot (``lot_id`` ``None`` for an item without lots).

    ``minimum`` is the location's minimum of the item (the same on every lot's row); ``state`` is
    ``ok``, ``below_minimum``, ``expiring`` (within 30 days), ``expired`` or ``negative``.
    """

    item_id: UUID
    item_code: str
    item_name: str
    unit: str
    location_id: UUID
    location_name: str
    lot_id: UUID | None
    lot_number: str
    expires_on: date | None
    quantity: Decimal
    minimum: Decimal | None
    state: str


@dataclass(frozen=True, slots=True)
class MovementInfo:
    sysid: UUID
    kind: str
    item_id: UUID
    location_id: UUID
    lot_id: UUID | None
    lot_number: str
    quantity: Decimal
    occurred_on: date
    reason: str
    author_id: int | None
    amount: int | None
    bill_id: UUID | None
    error: str
    origin_app: str
    created_at: datetime
    # The balance right after it, in the statement of one item (``None`` elsewhere).
    balance_after: Decimal | None = None


@dataclass(frozen=True, slots=True)
class StockBoard:
    """The balances by urgency, and how many of the location are below the minimum and expired."""

    rows: tuple[BalanceInfo, ...]
    below_minimum: int
    expired: int


@dataclass(frozen=True, slots=True)
class MinimumInfo:
    """The minimum of an item in a location, with the balance it has there."""

    item_id: UUID
    item_code: str
    item_name: str
    unit: str
    location_id: UUID
    location_name: str
    quantity: Decimal
    balance: Decimal


@dataclass(frozen=True, slots=True)
class CountDifference:
    """A counted line: what the system has now, what was counted and the adjustment of the closing."""

    line_id: UUID
    item_name: str
    lot_number: str
    unit: str
    balance: Decimal
    counted: Decimal
    difference: Decimal


@dataclass(frozen=True, slots=True)
class CountPreview:
    """What closing a count does now. ``uncounted`` lines stay as they are.

    ``digest`` stands for these numbers: given back to ``close_count``, the count is closed only if
    they are still the ones the person saw.
    """

    count: CountInfo
    lines: tuple[CountDifference, ...]
    uncounted: int
    digest: str


@dataclass(frozen=True, slots=True)
class CountLineInfo:
    sysid: UUID
    item_id: UUID
    item_name: str
    unit: str
    lot_id: UUID | None
    lot_number: str
    expected: Decimal
    counted: Decimal | None
    revision: int


@dataclass(frozen=True, slots=True)
class CountInfo:
    sysid: UUID
    code: str
    location_id: UUID
    status: str
    opened_at: datetime
    closed_at: datetime | None
    sealed: bool
    revision: int
    lines: tuple[CountLineInfo, ...] = ()


# ------------------------------------------------------------------------------------ helpers


def _key(value: object, field_name: str = "idempotency_key") -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 200:
        raise InvalidInput({field_name: [gettext("Use uma chave de 1 a 200 caracteres.")]})
    return value


def _check_revision(row: Any, expected_revision: object) -> None:
    if type(expected_revision) is not int or expected_revision < 1:
        raise InvalidInput({"expected_revision": [gettext("Informe a revisão inteira do registro.")]})
    if row.revision != expected_revision:
        raise Conflict("stale_revision")


def _context_actor() -> Any:
    from django.contrib.auth import get_user_model

    from skeleton.tenancy.context import current_context

    context = current_context()
    if context.actor is None:
        return None
    return get_user_model().objects.filter(pk=context.actor).first()


def _today() -> date:
    from applications.med_patients.service_api import clinic_today

    return clinic_today(actor=_context_actor())


def _date(value: object, field_name: str) -> date:
    if not isinstance(value, date) or isinstance(value, datetime):
        raise InvalidInput({field_name: [gettext("Informe uma data.")]})
    return value


def _sysid(actor: Any, kind: str, key: str) -> UUID:
    from skeleton.tenancy.context import current_context

    organization = current_context().organization_id
    return uuid.uuid5(uuid.NAMESPACE_URL, f"med-inventory:{kind}:{organization}:{actor.pk}:{_key(key)}")


def _queryset(model: type, actor: Any, action: str = "read") -> Any:
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        return authorized_queryset(model, user=actor, action=action)
    except PermissionDenied:
        return model.objects.none()


def _book(actor: Any, *, write: bool = False) -> StockBook:
    """The organization's book: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    found = _queryset(StockBook, actor, "update" if write else "read").first()
    if found is None and write and _queryset(StockBook, actor).exists():
        raise Forbidden()
    if found is None:
        raise NotFound()
    return found


def _row(actor: Any, model: type, sysid: object, field_name: str, *, write: bool = False, **lookup: Any) -> Any:
    book = _book(actor, write=write)
    rows = _queryset(model, actor).filter(pk=as_uuid(sysid, field=field_name), **lookup)
    row = rows.filter(book=book).first() if hasattr(model, "book_id") else rows.first()
    if row is None:
        raise NotFound()
    return row


def _text(value: object, field_name: str, limit: int, *, required: bool = True) -> str:
    if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
        raise InvalidInput({field_name: [gettext("Use até %(n)s caracteres.") % {"n": limit}]})
    return value.strip()


def to_quantity(value: object, field_name: str = "quantity", *, signed: bool = False, zero: bool = False) -> Decimal:
    """A quantity of up to three places, positive (or signed) and up to 99.999; text, ``int`` or ``Decimal``."""
    if isinstance(value, bool) or not isinstance(value, int | str | Decimal):
        raise InvalidInput({field_name: [gettext("Informe a quantidade.")]})
    try:
        number = Decimal(str(value).strip().replace(",", "."))
    except InvalidOperation:
        raise InvalidInput({field_name: [gettext("Use um número como 1 ou 0,5.")]}) from None
    if not number.is_finite() or number.as_tuple().exponent < -3:
        raise InvalidInput({field_name: [gettext("Use até três casas decimais.")]})
    low = -MAX_QUANTITY if signed else ZERO
    if not low <= number <= MAX_QUANTITY or (number == 0 and not zero) or (number < 0 and not signed):
        raise InvalidInput({field_name: [gettext("Use uma quantidade de até 99.999.")]})
    return number


def text_quantity(value: Decimal | None) -> str:
    """``1``, ``0.5``, ``-2``: the decimal without trailing zeros (empty for ``None``)."""
    if value is None:
        return ""
    return format(Decimal(value).normalize(), "f")


def item_info(row: Item) -> ItemInfo:
    return ItemInfo(row.pk, row.code, row.name, row.kind, row.unit, row.tracks_lots, row.is_active, row.revision)


def location_info(row: Location) -> LocationInfo:
    return LocationInfo(row.pk, row.name, row.is_active, row.revision)


def lot_info(row: Lot) -> LotInfo:
    return LotInfo(row.pk, row.item_id, row.number, row.expires_on)


def movement_info(row: Movement, lots: dict[UUID, Lot]) -> MovementInfo:
    lot = lots.get(row.lot_id) if row.lot_id else None
    return MovementInfo(
        row.pk,
        row.kind,
        row.item_id,
        row.location_id,
        row.lot_id,
        lot.number if lot else "",
        row.quantity,
        row.occurred_on,
        row.reason,
        row.author_id,
        row.amount,
        row.bill_id,
        row.error,
        row.origin_app,
        as_utc(row.created_at),
    )


def balance_state(quantity_: Decimal, minimum: Decimal | None, expires_on: date | None, today: date) -> str:
    if quantity_ < 0:
        return "negative"
    if expires_on is not None and quantity_ > 0:
        if expires_on < today:
            return "expired"
        if expires_on <= today + timedelta(days=EXPIRY_DAYS):
            return "expiring"
    if minimum is not None and minimum > 0:
        return "below_minimum" if quantity_ < minimum else "ok"
    return "ok"


def balances(book: StockBook, *, location_id: UUID | None = None, item_id: UUID | None = None) -> list[tuple]:
    """``(item, location, lot, quantity)`` of every (item, location, lot) with a movement, by item and expiry."""
    rows = Movement.objects.filter(book=book)
    if location_id is not None:
        rows = rows.filter(location_id=location_id)
    if item_id is not None:
        rows = rows.filter(item_id=item_id)
    sums = rows.values("item_id", "location_id", "lot_id").annotate(total=Sum("quantity")).order_by()
    return [(row["item_id"], row["location_id"], row["lot_id"], row["total"]) for row in sums]


def balance_of(item: Item, location: Location, lot: Lot | None = None, *, any_lot: bool = False) -> Decimal:
    rows = Movement.objects.filter(item=item, location=location)
    if not any_lot:
        rows = rows.filter(lot=lot)
    return rows.aggregate(total=Sum("quantity"))["total"] or ZERO


def _lot(item: Item, number: str, expires_on: date | None) -> Lot:
    """The item's lot of that number, made on its first entry; a known lot keeps its expiry."""
    found = Lot.objects.filter(item=item, number=number).first()
    if found is not None:
        if expires_on is not None and found.expires_on != expires_on:
            raise InvalidInput({"expires_on": [gettext("O lote já está cadastrado com outra validade.")]})
        return found
    row = Lot(organization_id=item.organization_id, item=item, number=number, expires_on=expires_on)
    row.save()
    return row


def pick_lot(item: Item, location: Location, number: str = "") -> Lot | None:
    """The lot an outgoing movement takes: the one named, or the one with stock that expires first."""
    if not item.tracks_lots:
        return None
    if number:
        found = Lot.objects.filter(item=item, number=number).first()
        if found is not None:
            return found
    candidates = Lot.objects.filter(item=item).order_by("expires_on", "number", "sysid")
    with_stock = [row for row in candidates if balance_of(item, location, row) > 0]
    if with_stock:
        return with_stock[0]
    return candidates.first()


def _bill(actor: Any, movement: Movement, description: str, category: str, due_date: date) -> None:
    """Ask the finance app for the payable of the purchase; a refusal stays on the movement as a code."""
    from django.db import transaction

    from applications.med_finance.service_api import FinanceService

    try:
        with transaction.atomic():
            bills = FinanceService().create_bill(
                actor=actor,
                supplier_id=movement.supplier_id,
                description=description,
                category=category,
                amount=movement.amount,
                due_date=due_date,
                issue_date=movement.occurred_on,
                idempotency_key=f"inventory-purchase:{movement.pk}",
                origin_app=APP_LABEL,
                origin_key=str(movement.pk),
            )
    except InvalidInput as error:
        movement.error = "supplier_inactive" if "supplier_id" in error.errors else "bill_refused"
    except (Forbidden, NotFound):
        movement.error = "finance_forbidden"
    except Conflict as error:
        movement.error = f"finance:{error.code}"[:40]
    else:
        movement.bill_id, movement.error = bills[0].sysid, ""
    movement.save(update_fields={"bill_id", "error"})


def _differences(row: Count) -> tuple[list[tuple[CountLine, Decimal]], int]:
    """Each counted line with the balance of its lot now, and how many lines were left uncounted."""
    lines = list(CountLine.objects.filter(count=row).order_by("created_at", "sysid"))
    now = {(item, lot): total for item, _, lot, total in balances(row.book, location_id=row.location_id)}
    counted = [(line, now.get((line.item_id, line.lot_id), ZERO)) for line in lines if line.counted is not None]
    return counted, len(lines) - len(counted)


def _digest(counted: list[tuple[CountLine, Decimal]]) -> str:
    parts = sorted(f"{line.pk}:{text_quantity(line.counted)}:{text_quantity(balance)}" for line, balance in counted)
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def _count_info(row: Count, *, lines: bool = False) -> CountInfo:
    found: tuple[CountLineInfo, ...] = ()
    if lines:
        rows = list(CountLine.objects.filter(count=row).order_by("created_at", "sysid"))
        items = {item.pk: item for item in Item.objects.filter(pk__in={line.item_id for line in rows})}
        lots = {lot.pk: lot for lot in Lot.objects.filter(pk__in={line.lot_id for line in rows if line.lot_id})}
        found = tuple(
            CountLineInfo(
                line.pk,
                line.item_id,
                items[line.item_id].name,
                items[line.item_id].unit,
                line.lot_id,
                lots[line.lot_id].number if line.lot_id else "",
                line.expected,
                line.counted,
                line.revision,
            )
            for line in rows
        )
        found = tuple(sorted(found, key=lambda line: (line.item_name, line.lot_number)))
    return CountInfo(
        row.pk,
        row.code,
        row.location_id,
        row.status,
        as_utc(row.opened_at),
        as_utc(row.closed_at) if row.closed_at else None,
        row.sealed_at is not None,
        row.revision,
        found,
    )


def _origin_app(value: object) -> str:
    import re

    if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9_]{1,63}", value):
        raise InvalidInput({"origin_app": [gettext("Informe o rótulo da app de origem.")]})
    return value


def ref_of(location_id: UUID, item_id: UUID) -> str:
    """The consumable's reference in the record: the location and the item, 65 characters."""
    return f"{location_id.hex}:{item_id.hex}"


def parse_ref(value: str) -> tuple[UUID, UUID] | None:
    try:
        location, item = str(value).split(":")
        return UUID(location), UUID(item)
    except ValueError:
        return None


def record_movement(
    *,
    book: StockBook,
    item: Item,
    location: Location,
    lot: Lot | None,
    kind: str,
    amount: Decimal,
    occurred_on: date,
    author: Any = None,
    sysid: UUID | None = None,
    **values: Any,
) -> Movement:
    row = Movement(
        organization_id=book.organization_id,
        book=book,
        item=item,
        location=location,
        lot=lot,
        kind=kind,
        quantity=amount,
        occurred_on=occurred_on,
        author_id=getattr(author, "pk", None),
        **values,
    )
    if sysid is not None:
        row.sysid = sysid
    row.save()
    return row


class InventoryService(ServiceAPI):
    """The clinic's stock: items, locations, lots, movements, minimums and counts."""

    app_label = APP_LABEL

    # ---------------------------------------------------------------- book

    @service_method(read_only=False, since="0.4.0")
    def setup(
        self,
        *,
        actor: Any,
        writer_group_ids: tuple[UUID, ...] = (),
        reader_group_ids: tuple[UUID, ...] = (),
        idempotency_key: str,
    ) -> BookInfo:
        """Create the organization's book of stock and give it to the groups chosen.

        Autorização: a capacidade ``access.manage`` e ``create`` na tabela do livro.
        Erros: Forbidden; InvalidInput para chave ou grupos inválidos; Conflict("already_set_up") se
        já existe um livro criado com outra chave.
        Efeitos: cria o livro e concede leitura (e alteração aos que alteram). A mesma chave devolve o já criado.
        """
        from skeleton.access.policies import has_table_permission
        from skeleton.service_api.access import AccessService
        from skeleton.tenancy.context import current_context

        _key(idempotency_key)
        for name, value in (("writer_group_ids", writer_group_ids), ("reader_group_ids", reader_group_ids)):
            if not isinstance(value, tuple) or len(value) > 20:
                raise InvalidInput({name: [gettext("Informe até 20 grupos.")]})
        writers = tuple(dict.fromkeys(as_uuid(item, field="writer_group_ids") for item in writer_group_ids))
        readers = tuple(
            item
            for item in dict.fromkeys(as_uuid(i, field="reader_group_ids") for i in reader_group_ids)
            if item not in writers
        )
        access = AccessService()
        if "access.manage" not in access.capabilities(actor=actor):
            raise Forbidden()
        if not has_table_permission(StockBook, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-inventory:book:{organization}:{idempotency_key}")
        existing = StockBook.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up")
            return BookInfo(existing.pk, existing.name, True, existing.revision)
        book = StockBook(
            sysid=sysid, organization_id=organization, owner_id=actor.pk, visibility="private", name=gettext("Estoque")
        )
        book.save()
        for group, actions in [(item, ("read", "update")) for item in writers] + [
            (item, ("read",)) for item in readers
        ]:
            for action in actions:
                access.grant_record_access(
                    actor=actor, table_key=BOOK_TABLE, record_id=book.pk, action=action, group_id=group
                )
        return BookInfo(book.pk, book.name, True, book.revision)

    @service_method(read_only=True, since="0.4.0")
    def book(self, *, actor: Any) -> BookInfo:
        """The organization's book, and whether the actor writes it.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        book = _book(actor)
        return BookInfo(book.pk, book.name, _queryset(StockBook, actor, "update").exists(), book.revision)

    @service_method(read_only=True, since="0.4.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has its book (the setup step).

        Autorização: vínculo ativo do ator; não revela o livro.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        return StockBook.objects.exists()

    # ---------------------------------------------------------------- items and locations

    @service_method(read_only=True, since="0.4.0")
    def items(self, *, actor: Any, active_only: bool = False) -> tuple[ItemInfo, ...]:
        """The items of the stock, by name.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        rows = _queryset(Item, actor).filter(book=_book(actor))
        if active_only:
            rows = rows.filter(is_active=True)
        return tuple(item_info(row) for row in rows[:500])

    @service_method(read_only=False, since="0.4.0")
    def add_item(
        self,
        *,
        actor: Any,
        name: str,
        unit: str,
        kind: str = "material",
        tracks_lots: bool = False,
        idempotency_key: str,
    ) -> ItemInfo:
        """A material, medication or vaccine to keep, with its unit; lots and expiry when ``tracks_lots``.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput para nome, unidade ou tipo.
        Efeitos: grava o item com o número da organização (``IT000001``). A mesma chave devolve o já criado.
        """
        from skeleton.service_api.sequences import SequenceService

        book = _book(actor, write=True)
        sysid = _sysid(actor, "item", idempotency_key)
        existing = Item.objects.filter(pk=sysid).first()
        if existing is not None:
            return item_info(existing)
        if kind not in Item.Kind.values:
            raise InvalidInput({"kind": [gettext("Escolha material, medicamento ou vacina.")]})
        row = Item(
            sysid=sysid,
            organization_id=book.organization_id,
            book=book,
            code=SequenceService().next_number(actor=actor, key=ITEM_SEQUENCE).formatted,
            name=_text(name, "name", 120),
            unit=_text(unit, "unit", 20),
            kind=kind,
            tracks_lots=bool(tracks_lots),
        )
        row.save()
        return item_info(row)

    @service_method(read_only=False, since="0.4.0")
    def set_item_active(self, *, actor: Any, item_id: UUID, active: bool, expected_revision: int) -> ItemInfo:
        """Stop offering an item (it leaves the encounter's list), or offer it again; its stock stays.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("stale_revision").
        Efeitos: grava ``is_active``.
        """
        row = _row(actor, Item, item_id, "item_id", write=True)
        _check_revision(row, expected_revision)
        row.is_active = bool(active)
        row.save(update_fields={"is_active"})
        return item_info(row)

    @service_method(read_only=True, since="0.4.0")
    def locations(self, *, actor: Any, active_only: bool = False) -> tuple[LocationInfo, ...]:
        """The locations of the stock, by name.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        rows = _queryset(Location, actor).filter(book=_book(actor))
        if active_only:
            rows = rows.filter(is_active=True)
        return tuple(location_info(row) for row in rows[:100])

    @service_method(read_only=False, since="0.4.0")
    def add_location(self, *, actor: Any, name: str, idempotency_key: str) -> LocationInfo:
        """A place where the stock is kept.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput para nome vazio ou acima de 120 caracteres, ou
        repetido entre os locais ativos.
        Efeitos: grava o local. A mesma chave devolve o já criado.
        """
        book = _book(actor, write=True)
        sysid = _sysid(actor, "location", idempotency_key)
        existing = Location.objects.filter(pk=sysid).first()
        if existing is not None:
            return location_info(existing)
        text = _text(name, "name", 120)
        if Location.objects.filter(book=book, is_active=True, name__iexact=text).exists():
            raise InvalidInput({"name": [gettext("Já existe um local com esse nome.")]})
        row = Location(sysid=sysid, organization_id=book.organization_id, book=book, name=text)
        row.save()
        return location_info(row)

    @service_method(read_only=False, since="0.4.0")
    def set_location_active(
        self, *, actor: Any, location_id: UUID, active: bool, expected_revision: int
    ) -> LocationInfo:
        """Close a location (no more entries nor consumption there) or open it again.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("stale_revision") ou Conflict("not_empty") ao fechar um
        local com saldo.
        Efeitos: grava ``is_active``.
        """
        row = _row(actor, Location, location_id, "location_id", write=True)
        _check_revision(row, expected_revision)
        if not active and any(total != 0 for *_, total in balances(row.book, location_id=row.pk)):
            raise Conflict("not_empty")
        row.is_active = bool(active)
        row.save(update_fields={"is_active"})
        return location_info(row)

    @service_method(read_only=True, since="0.4.0")
    def lots(self, *, actor: Any, item_id: UUID) -> tuple[LotInfo, ...]:
        """The lots of an item, the soonest to expire first.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        item = _row(actor, Item, item_id, "item_id")
        return tuple(lot_info(row) for row in Lot.objects.filter(item=item)[:500])

    # ---------------------------------------------------------------- balances and minimums

    @service_method(read_only=True, since="0.4.0")
    def stock(
        self, *, actor: Any, location_id: UUID | None = None, item_id: UUID | None = None, include_zero: bool = False
    ) -> tuple[BalanceInfo, ...]:
        """The balances, by item, location and lot: the sum of the movements, with the minimum and the state.

        An item with a minimum in a location and no movement there shows with zero. ``include_zero``
        keeps the lots used up.
        Autorização: leitura do livro.
        Erros: NotFound sem livro legível, ou local ou item de outro livro.
        Efeitos: nenhum.
        """
        book = _book(actor)
        if location_id is not None:
            location_id = _row(actor, Location, location_id, "location_id").pk
        if item_id is not None:
            item_id = _row(actor, Item, item_id, "item_id").pk
        found = balances(book, location_id=location_id, item_id=item_id)
        minimums = Minimum.objects.filter(item__book=book)
        if location_id is not None:
            minimums = minimums.filter(location_id=location_id)
        if item_id is not None:
            minimums = minimums.filter(item_id=item_id)
        floors = {(row.item_id, row.location_id): row.quantity for row in minimums}
        seen = {(item, location) for item, location, _, _ in found}
        found += [(item, location, None, ZERO) for item, location in floors if (item, location) not in seen]
        items = {row.pk: row for row in Item.objects.filter(book=book)}
        locations = {row.pk: row for row in Location.objects.filter(book=book)}
        lots = {row.pk: row for row in Lot.objects.filter(pk__in={lot for _, _, lot, _ in found if lot})}
        totals: dict[tuple[UUID, UUID], Decimal] = {}
        for item, location, _, total in found:
            totals[(item, location)] = totals.get((item, location), ZERO) + total
        today = _today()
        rows = []
        for item, location, lot, total in found:
            if total == 0 and not include_zero and (item, location) not in floors:
                continue
            row_lot = lots.get(lot) if lot else None
            floor = floors.get((item, location))
            state = balance_state(total, None, row_lot.expires_on if row_lot else None, today)
            if state == "ok" and floor is not None and totals[(item, location)] < floor:
                state = "below_minimum"
            rows.append(
                BalanceInfo(
                    item,
                    items[item].code,
                    items[item].name,
                    items[item].unit,
                    location,
                    locations[location].name,
                    lot,
                    row_lot.number if row_lot else "",
                    row_lot.expires_on if row_lot else None,
                    total,
                    floor,
                    state,
                )
            )
        rows.sort(key=lambda row: (row.location_name, row.item_name, row.expires_on or date.max, row.lot_number))
        return tuple(rows)

    @service_method(read_only=True, since="0.6.0")
    def board(self, *, actor: Any, state: str = "", query: str = "", location_id: UUID | None = None) -> StockBoard:
        """The balances by urgency: negative and expired first, then below the minimum and about to expire (#232).

        ``state`` is empty (all), ``below`` (below the minimum or negative) or ``expired``. ``query`` is
        looked for in the item's name and code and in the lot's number. The two counts are of the
        location, whatever the state and the query.
        Autorização: leitura do livro.
        Erros: NotFound sem livro legível ou local de outro livro; InvalidInput para situação.
        Efeitos: nenhum.
        """
        from django.core.exceptions import ValidationError

        from skeleton.service_api import match_text, parse_query

        if state not in BOARD_STATES:
            raise InvalidInput({"state": [gettext("Situação desconhecida.")]})
        term = _text(query, "query", 100, required=False)
        rows = self.stock(actor=actor, location_id=location_id)
        groups = {"below": ("below_minimum", "negative"), "expired": ("expired",)}
        sizes = {name: sum(row.state in states for row in rows) for name, states in groups.items()}
        if state:
            rows = tuple(row for row in rows if row.state in groups[state])
        if term:
            try:
                wanted = parse_query(term, config="simple")
            except (ValidationError, ValueError):
                raise InvalidInput({"query": [gettext("Busque com 2 a 100 caracteres.")]}) from None
            rows = tuple(
                row for row in rows if match_text(wanted, (row.item_name, row.item_code, row.lot_number)).score
            )
        ordered = sorted(rows, key=lambda row: URGENCY[row.state])
        return StockBoard(tuple(ordered), sizes["below"], sizes["expired"])

    @service_method(read_only=True, since="0.6.0")
    def minimums(self, *, actor: Any) -> tuple[MinimumInfo, ...]:
        """The minimums above zero, by item and location, with the balance of each (#232).

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        found: dict[tuple[UUID, UUID], MinimumInfo] = {}
        for row in self.stock(actor=actor):
            if not row.minimum:
                continue
            key = (row.item_id, row.location_id)
            total = (found[key].balance if key in found else ZERO) + row.quantity
            found[key] = MinimumInfo(
                row.item_id,
                row.item_code,
                row.item_name,
                row.unit,
                row.location_id,
                row.location_name,
                row.minimum,
                total,
            )
        return tuple(sorted(found.values(), key=lambda row: (row.item_name, row.location_name)))

    @service_method(read_only=False, since="0.4.0")
    def set_minimum(self, *, actor: Any, item_id: UUID, location_id: UUID, quantity: Any) -> Decimal:
        """The least quantity of the item the location should keep (zero takes the alert off) (#35).

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput para quantidade.
        Efeitos: grava o mínimo; ao mudar, o alerta pode sair de novo.
        """
        item = _row(actor, Item, item_id, "item_id", write=True)
        location = _row(actor, Location, location_id, "location_id")
        quantity_ = to_quantity(quantity, zero=True)
        row = Minimum.objects.select_for_update().filter(item=item, location=location).first()
        if row is None:
            row = Minimum(organization_id=item.organization_id, item=item, location=location, quantity=quantity_)
        elif row.quantity != quantity_:
            row.quantity, row.alerted_at = quantity_, None
        row.save()
        return quantity_

    # ---------------------------------------------------------------- movements

    @service_method(read_only=False, since="0.4.0")
    def record_purchase(
        self,
        *,
        actor: Any,
        item_id: UUID,
        location_id: UUID,
        quantity: Any,
        occurred_on: date,
        supplier_id: UUID,
        amount: int,
        category: str,
        due_date: date,
        lot_number: str = "",
        expires_on: date | None = None,
        idempotency_key: str,
    ) -> MovementInfo:
        """An entry by purchase, with its payable in the finance's book (#33).

        An item with lots needs the lot number and its expiry (the expiry of a known lot is kept).
        Autorização: alteração no livro; alteração na carteira do fornecedor para a conta a pagar.
        Erros: NotFound; Forbidden; InvalidInput para quantidade, data no futuro, valor, categoria,
        lote ou validade, local ou item inativo. A recusa do financeiro fica na entrada como código.
        Efeitos: grava a entrada e cria a conta a pagar com a origem da app. A mesma chave devolve a já feita.
        """
        from applications.med_finance.service_api import FinanceService

        book = _book(actor, write=True)
        sysid = _sysid(actor, "purchase", idempotency_key)
        existing = Movement.objects.filter(pk=sysid).first()
        if existing is not None:
            return movement_info(existing, {lot.pk: lot for lot in Lot.objects.filter(pk=existing.lot_id)})
        item = _row(actor, Item, item_id, "item_id", is_active=True)
        location = _row(actor, Location, location_id, "location_id", is_active=True)
        count = to_quantity(quantity)
        day = _date(occurred_on, "occurred_on")
        if day > _today():
            raise InvalidInput({"occurred_on": [gettext("A entrada não pode ficar no futuro.")]})
        if type(amount) is not int or not 1 <= amount <= 100_000_000:
            raise InvalidInput({"amount": [gettext("Informe o valor da compra.")]})
        if category not in {row.code for row in FinanceService().expense_categories(actor=actor)}:
            raise InvalidInput({"category": [gettext("Escolha uma categoria de despesa.")]})
        due = _date(due_date, "due_date")
        lot = None
        if item.tracks_lots:
            number = _text(lot_number, "lot_number", 40)
            if expires_on is not None:
                expires_on = _date(expires_on, "expires_on")
            elif not Lot.objects.filter(item=item, number=number).exists():
                raise InvalidInput({"expires_on": [gettext("Informe a validade do lote.")]})
            lot = _lot(item, number, expires_on)
        row = Movement(
            sysid=sysid,
            organization_id=book.organization_id,
            book=book,
            item=item,
            location=location,
            lot=lot,
            kind=Movement.Kind.PURCHASE,
            quantity=count,
            occurred_on=day,
            author_id=actor.pk,
            supplier_id=as_uuid(supplier_id, field="supplier_id"),
            amount=amount,
        )
        row.save()
        description = gettext("Compra de %(quantity)s %(unit)s de %(name)s") % {
            "quantity": text_quantity(count),
            "unit": item.unit,
            "name": item.name,
        }
        _bill(actor, row, description[:200], category, due)
        return movement_info(row, {lot.pk: lot} if lot else {})

    @service_method(read_only=False, since="0.4.0")
    def record_adjustment(
        self,
        *,
        actor: Any,
        item_id: UUID,
        location_id: UUID,
        quantity: Any,
        reason: str,
        occurred_on: date,
        lot_id: UUID | None = None,
        idempotency_key: str,
    ) -> MovementInfo:
        """A loss, a breakage or a correction: a signed quantity with its reason (#33).

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput para quantidade zero, motivo vazio, data no futuro
        ou item com lotes sem o lote.
        Efeitos: grava o ajuste. A mesma chave devolve o já feito.
        """
        book = _book(actor, write=True)
        sysid = _sysid(actor, "adjustment", idempotency_key)
        existing = Movement.objects.filter(pk=sysid).first()
        if existing is not None:
            return movement_info(existing, {lot.pk: lot for lot in Lot.objects.filter(pk=existing.lot_id)})
        item = _row(actor, Item, item_id, "item_id")
        location = _row(actor, Location, location_id, "location_id")
        count = to_quantity(quantity, signed=True)
        text = _text(reason, "reason", 200)
        day = _date(occurred_on, "occurred_on")
        if day > _today():
            raise InvalidInput({"occurred_on": [gettext("O ajuste não pode ficar no futuro.")]})
        lot = None
        if item.tracks_lots:
            if lot_id is None:
                raise InvalidInput({"lot_id": [gettext("Escolha o lote.")]})
            lot = Lot.objects.filter(item=item, pk=as_uuid(lot_id, field="lot_id")).first()
            if lot is None:
                raise InvalidInput({"lot_id": [gettext("Escolha um lote do item.")]})
        row = Movement(
            sysid=sysid,
            organization_id=book.organization_id,
            book=book,
            item=item,
            location=location,
            lot=lot,
            kind=Movement.Kind.ADJUSTMENT,
            quantity=count,
            occurred_on=day,
            reason=text,
            author_id=actor.pk,
        )
        row.save()
        return movement_info(row, {lot.pk: lot} if lot else {})

    @service_method(read_only=True, since="0.4.0")
    def movements(
        self, *, actor: Any, item_id: UUID | None = None, location_id: UUID | None = None, limit: int = 100
    ) -> tuple[MovementInfo, ...]:
        """The movements, the latest first: the statement of an item or a location.

        With ``item_id`` each one carries ``balance_after``, the item's balance right after it: of the
        location with ``location_id``, of all of them without it.
        Autorização: leitura do livro.
        Erros: NotFound; InvalidInput para limite fora de 1 a 500.
        Efeitos: nenhum.
        """
        book = _book(actor)
        if type(limit) is not int or not 1 <= limit <= 500:
            raise InvalidInput({"limit": [gettext("Use de 1 a 500.")]})
        rows = Movement.objects.filter(book=book)
        if item_id is not None:
            rows = rows.filter(item=_row(actor, Item, item_id, "item_id"))
        if location_id is not None:
            rows = rows.filter(location=_row(actor, Location, location_id, "location_id"))
        found = list(rows[:limit])
        lots = {lot.pk: lot for lot in Lot.objects.filter(pk__in={row.lot_id for row in found if row.lot_id})}
        infos = tuple(movement_info(row, lots) for row in found)
        if item_id is None:
            return infos
        left = rows.order_by().aggregate(total=Sum("quantity"))["total"] or ZERO
        statement = []
        for info in infos:
            statement.append(replace(info, balance_after=left))
            left -= info.quantity
        return tuple(statement)

    # ---------------------------------------------------------------- other apps (#37)

    @service_method(read_only=False, since="0.4.0")
    def consume(
        self,
        *,
        actor: Any,
        item_id: UUID,
        location_id: UUID,
        quantity: Any,
        origin_app: str,
        origin_key: str,
        lot_id: UUID | None = None,
        occurred_on: date | None = None,
    ) -> MovementInfo:
        """A consumption recorded by another app (a specialty add-on applies a vaccine, say) (#37).

        The lot is the one given or, for an item with lots, the one with stock that expires first.
        The same origin records once and returns the same movement.
        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput para quantidade, origem, data no futuro, lote de
        outro item, item ou local inativo.
        Efeitos: grava a baixa (quantidade negativa) com a origem.
        """
        book = _book(actor, write=True)
        app = _origin_app(origin_app)
        key = _text(origin_key, "origin_key", 120)
        existing = Movement.objects.filter(book=book, origin_app=app, origin_key=key).first()
        if existing is not None:
            return movement_info(existing, {lot.pk: lot for lot in Lot.objects.filter(pk=existing.lot_id)})
        item = _row(actor, Item, item_id, "item_id", is_active=True)
        location = _row(actor, Location, location_id, "location_id", is_active=True)
        count = to_quantity(quantity)
        day = _today() if occurred_on is None else _date(occurred_on, "occurred_on")
        if day > _today():
            raise InvalidInput({"occurred_on": [gettext("A baixa não pode ficar no futuro.")]})
        if lot_id is not None:
            lot = Lot.objects.filter(item=item, pk=as_uuid(lot_id, field="lot_id")).first()
            if lot is None:
                raise InvalidInput({"lot_id": [gettext("Escolha um lote do item.")]})
        else:
            lot = pick_lot(item, location)
        row = record_movement(
            book=book,
            item=item,
            location=location,
            lot=lot,
            kind=Movement.Kind.APP,
            amount=-count,
            occurred_on=day,
            author=actor,
            origin_app=app,
            origin_key=key,
        )
        return movement_info(row, {lot.pk: lot} if lot else {})

    @service_method(read_only=True, since="0.4.0")
    def consumable_items(self, *, actor: Any) -> tuple[Any, ...]:
        """The consumable provider of the record (#34): each active item in each active location.

        The reference carries the location and the item; the label says both and the balance.
        Autorização: leitura do livro (o profissional que registra o consumo); vazio para os demais.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        from applications.med_records.service_api import ConsumableItem

        try:
            book = _book(actor)
        except NotFound:
            return ()
        totals: dict[tuple[UUID, UUID], Decimal] = {}
        for item, location, _, total in balances(book):
            totals[(item, location)] = totals.get((item, location), ZERO) + total
        offered = []
        for location in Location.objects.filter(book=book, is_active=True):
            for item in Item.objects.filter(book=book, is_active=True):
                left = totals.get((item.pk, location.pk))
                if left is None or left <= 0:
                    continue
                label = f"{item.name} · {location.name} ({text_quantity(left)} {item.unit})"
                offered.append(ConsumableItem(ref_of(location.pk, item.pk), label[:200], item.unit[:20]))
        return tuple(offered[:200])

    # ---------------------------------------------------------------- counts (#36)

    @service_method(read_only=False, since="0.4.0")
    def open_count(self, *, actor: Any, location_id: UUID, idempotency_key: str) -> CountInfo:
        """Open the count of a location: one line per item and lot with stock, with what the system has.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("count_open") com outro inventário aberto no local.
        Efeitos: grava o inventário (``IN000001``) e as linhas. A mesma chave devolve o já aberto.
        """
        from skeleton.service_api.sequences import SequenceService

        book = _book(actor, write=True)
        sysid = _sysid(actor, "count", idempotency_key)
        existing = Count.objects.filter(pk=sysid).first()
        if existing is not None:
            return _count_info(existing, lines=True)
        location = _row(actor, Location, location_id, "location_id", is_active=True)
        if Count.objects.filter(location=location, status=Count.Status.OPEN).exists():
            raise Conflict("count_open")
        row = Count(
            sysid=sysid,
            organization_id=book.organization_id,
            book=book,
            location=location,
            code=SequenceService().next_number(actor=actor, key=COUNT_SEQUENCE).formatted,
            opened_by_id=actor.pk,
            opened_at=timezone.now(),
        )
        row.save()
        for item, _, lot, total in balances(book, location_id=location.pk):
            if total == 0:
                continue
            CountLine(organization_id=book.organization_id, count=row, item_id=item, lot_id=lot, expected=total).save()
        return _count_info(row, lines=True)

    @service_method(read_only=True, since="0.4.0")
    def counts(self, *, actor: Any, location_id: UUID | None = None) -> tuple[CountInfo, ...]:
        """The counts, the latest first.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        rows = Count.objects.filter(book=_book(actor))
        if location_id is not None:
            rows = rows.filter(location=_row(actor, Location, location_id, "location_id"))
        return tuple(_count_info(row) for row in rows[:100])

    @service_method(read_only=True, since="0.4.0")
    def count(self, *, actor: Any, count_id: UUID) -> CountInfo:
        """A count with its lines.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        return _count_info(_row(actor, Count, count_id, "count_id"), lines=True)

    @service_method(read_only=False, since="0.4.0")
    def record_counted(self, *, actor: Any, count_id: UUID, counted: dict[UUID, Any]) -> CountInfo:
        """What was counted on each line (empty text leaves the line uncounted).

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput para linha de outro inventário ou quantidade;
        Conflict("closed").
        Efeitos: grava as quantidades contadas.
        """
        row = _row(actor, Count, count_id, "count_id", write=True)
        if row.status != Count.Status.OPEN:
            raise Conflict("closed")
        if not isinstance(counted, dict) or len(counted) > 1000:
            raise InvalidInput({"counted": [gettext("Informe as quantidades contadas.")]})
        lines = {line.pk: line for line in CountLine.objects.select_for_update().filter(count=row)}
        for line_id, value in counted.items():
            line = lines.get(as_uuid(line_id, field="counted"))
            if line is None:
                raise InvalidInput({"counted": [gettext("Linha de outro inventário.")]})
            new = None if value in (None, "") else to_quantity(value, f"counted_{line.pk}", zero=True)
            if new != line.counted:
                line.counted = new
                line.save(update_fields={"counted"})
        return _count_info(row, lines=True)

    @service_method(read_only=True, since="0.6.0")
    def preview_close(self, *, actor: Any, count_id: UUID) -> CountPreview:
        """What closing the count does now: the adjustment of each counted line (#232).

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("closed") ou Conflict("nothing_counted").
        Efeitos: nenhum.
        """
        row = _row(actor, Count, count_id, "count_id", write=True)
        if row.status != Count.Status.OPEN:
            raise Conflict("closed")
        counted, uncounted = _differences(row)
        if not counted:
            raise Conflict("nothing_counted")
        info = _count_info(row, lines=True)
        names = {line.sysid: line for line in info.lines}
        lines = tuple(
            CountDifference(
                line.pk,
                names[line.pk].item_name,
                names[line.pk].lot_number,
                names[line.pk].unit,
                balance,
                line.counted,
                line.counted - balance,
            )
            for line, balance in counted
        )
        lines = tuple(sorted(lines, key=lambda line: (line.item_name, line.lot_number)))
        return CountPreview(info, lines, uncounted, _digest(counted))

    @service_method(read_only=False, since="0.4.0")
    def close_count(
        self, *, actor: Any, count_id: UUID, expected_revision: int, expected_digest: str | None = None
    ) -> CountInfo:
        """Close the count: each counted line's difference to the balance now becomes an adjustment; sealed.

        The difference is to the balance at closing, so a consumption while counting is not undone.
        A line left uncounted changes nothing. ``expected_digest`` (#232) is the one of the
        ``preview_close`` the person saw.
        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("stale_revision"), Conflict("closed"),
        Conflict("nothing_counted") ou Conflict("preview_changed") se a contagem ou o saldo mudou
        desde a prévia.
        Efeitos: grava um ajuste por diferença, fecha e sela o inventário.
        """
        from skeleton.service_api.records import RecordSealService

        row = _row(actor, Count, count_id, "count_id", write=True)
        row = Count.objects.select_for_update().get(pk=row.pk)
        _check_revision(row, expected_revision)
        if row.status != Count.Status.OPEN:
            raise Conflict("closed")
        counted, _ = _differences(row)
        if not counted:
            raise Conflict("nothing_counted")
        if expected_digest is not None and expected_digest != _digest(counted):
            raise Conflict("preview_changed")
        lines = [line for line, _ in counted]
        items = {item.pk: item for item in Item.objects.filter(pk__in={line.item_id for line in lines})}
        lots = {lot.pk: lot for lot in Lot.objects.filter(pk__in={line.lot_id for line in lines if line.lot_id})}
        location = Location.objects.get(pk=row.location_id)
        book = StockBook.objects.get(pk=row.book_id)
        today = _today()
        for line, balance in counted:
            lot = lots.get(line.lot_id) if line.lot_id else None
            difference = line.counted - balance
            if difference == 0:
                continue
            record_movement(
                book=book,
                item=items[line.item_id],
                location=location,
                lot=lot,
                kind=Movement.Kind.COUNT,
                amount=difference,
                occurred_on=today,
                author=actor,
                reason=row.code,
                count=row,
            )
        row.status, row.closed_by_id, row.closed_at = Count.Status.CLOSED, actor.pk, timezone.now()
        row.save()
        RecordSealService().seal(actor=actor, table_key=COUNT_TABLE, record_id=row.pk, expected_revision=row.revision)
        row.refresh_from_db()
        return _count_info(row, lines=True)
