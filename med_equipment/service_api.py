"""Service API of the Equipamentos app: the book, the record card, the lifecycle, the plans, the orders, uses and costs.

Authorization (``docs/spec.md``): the book is the container. Reading anything asks for ``read`` on
it; registering, changing, opening or closing asks for ``update``. Another organization and who is
not shared on the book get the same ``NotFound``.

The equipment's resource in the schedule (on or off, blocked while an order is open) follows the
equipment by a job of the core that runs in the system context (``jobs.SYNC_JOB``). The schedule's
service takes the block and the switch from the system by the app's origin. No record of this app
names a patient.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from uuid import UUID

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

from . import jobs, services
from .models import (
    Cost,
    Equipment,
    EquipmentBook,
    EquipmentEvent,
    EquipmentUse,
    ExportLog,
    MaintenancePlan,
    ServiceOrder,
)

APP_LABEL = "med_equipment"
BOOK_TABLE = "med_equipment.equipmentbook"
EQUIPMENT_TABLE = "med_equipment.equipment"
ORDER_TABLE = "med_equipment.serviceorder"
EQUIPMENT_SEQUENCE = "med_equipment.equipment"
ORDER_SEQUENCE = "med_equipment.order"
USED_EVENT = "med_equipment.equipment_used"
COST_EVENT = "med_equipment.cost_recorded"
PROVIDER = "med_equipment.devices"
LIST_LIMIT = 500
# The upcoming appointments read to find the ones that use a piece of equipment: pages of 100 (#232).
BOOKING_PAGES = 5
BOARD_STATES = ("", "stopped", "overdue", "due_soon")

__all__ = [
    "BookInfo",
    "CostInfo",
    "DepreciationInfo",
    "DuePlan",
    "EquipmentDetail",
    "EquipmentInfo",
    "EquipmentInput",
    "EquipmentService",
    "EventInfo",
    "ExportFile",
    "OrderInfo",
    "PlanInfo",
    "PlanInput",
    "UseSummary",
]


# --------------------------------------------------------------------------------------- DTOs


@dataclass(frozen=True, slots=True)
class BookInfo:
    sysid: UUID
    name: str
    writable: bool
    revision: int


@dataclass(frozen=True, slots=True)
class EquipmentInput:
    """What the record card takes; money in centavos, ``None`` for what is not known."""

    name: str
    kind: str
    manufacturer: str = ""
    model: str = ""
    serial_number: str = ""
    anvisa_registration: str = ""
    risk_class: str = ""
    location: str = ""
    responsible_id: UUID | None = None
    supplier_id: UUID | None = None
    room_id: UUID | None = None
    acquired_on: date | None = None
    warranty_until: date | None = None
    acquisition_value: int | None = None
    useful_life_months: int | None = None
    residual_value: int = 0
    notes: str = ""


@dataclass(frozen=True, slots=True)
class EquipmentInfo:
    sysid: UUID
    code: str
    name: str
    kind: str
    manufacturer: str
    model: str
    serial_number: str
    anvisa_registration: str
    risk_class: str
    location: str
    responsible_id: UUID | None
    supplier_id: UUID | None
    room_id: UUID | None
    acquired_on: date | None
    warranty_until: date | None
    acquisition_value: int | None
    useful_life_months: int | None
    residual_value: int
    usage_count: int
    notes: str
    status: str
    retired_reason: str
    revision: int
    # The worst state of its active plans ("ok", "due_soon", "overdue", "suspended"; "" without one).
    plan_state: str = ""


@dataclass(frozen=True, slots=True)
class PlanInput:
    """A plan: what (``kind``), how often (``interval`` in ``unit``: days, months or uses), by whom."""

    kind: str
    interval: int
    unit: str
    starts_on: date
    executor: str = "internal"
    supplier_id: UUID | None = None
    notice: int = 30
    description: str = ""


@dataclass(frozen=True, slots=True)
class PlanInfo:
    sysid: UUID
    equipment_id: UUID
    kind: str
    description: str
    interval: int
    unit: str
    executor: str
    supplier_id: UUID | None
    notice: int
    starts_on: date
    last_done_on: date | None
    is_active: bool
    state: str
    next_due: date | None
    uses_left: int | None
    revision: int


@dataclass(frozen=True, slots=True)
class DuePlan:
    """A plan due soon or overdue, for the dashboard: the equipment by its code and name only."""

    plan_id: UUID
    equipment_id: UUID
    equipment_code: str
    equipment_name: str
    kind: str
    state: str
    next_due: date | None
    uses_left: int | None


@dataclass(frozen=True, slots=True)
class EventInfo:
    from_status: str
    to_status: str
    occurred_on: date
    reason: str
    author_id: UUID | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class OrderInfo:
    sysid: UUID
    code: str
    equipment_id: UUID
    equipment_code: str
    equipment_name: str
    plan_id: UUID | None
    kind: str
    problem: str
    executor: str
    supplier_id: UUID | None
    status: str
    opened_at: datetime
    performed_on: date | None
    closed_at: datetime | None
    result: str
    restriction: str
    report: str
    parts_cost: int
    service_cost: int
    sealed: bool
    revision: int


@dataclass(frozen=True, slots=True)
class CostInfo:
    sysid: UUID
    equipment_id: UUID
    origin: str
    order_id: UUID | None
    supplier_id: UUID
    category: str
    amount: int
    occurred_on: date
    due_date: date
    bill_id: UUID | None
    error: str
    revision: int


@dataclass(frozen=True, slots=True)
class DepreciationInfo:
    """Linear monthly depreciation in centavos; ``None`` in the detail without value, date or useful life."""

    monthly: int
    months: int
    accumulated: int
    book_value: int


@dataclass(frozen=True, slots=True)
class UseSummary:
    """The uses of an equipment in a period: how many, in how many encounters, by professional."""

    start: date
    end: date
    uses: int
    encounters: int
    by_professional: tuple[tuple[UUID | None, int], ...]


@dataclass(frozen=True, slots=True)
class EquipmentDetail:
    equipment: EquipmentInfo
    plans: tuple[PlanInfo, ...]
    timeline: tuple[EventInfo, ...]
    orders: tuple[OrderInfo, ...]
    costs: tuple[CostInfo, ...]
    depreciation: DepreciationInfo | None
    total_cost: int
    writable: bool
    transitions: tuple[str, ...] = field(default=())


@dataclass(frozen=True, slots=True)
class BoardRow:
    """A line of the list by urgency (#232): what stopped it and since when, or its next due plan.

    ``urgency`` is ``stopped``, ``overdue``, ``due_soon`` or empty. ``bookings`` counts the upcoming
    appointments that use a stopped one; ``None`` when it was not asked for or the actor reads none.
    """

    equipment: EquipmentInfo
    urgency: str
    stopped_since: date | None
    order_id: UUID | None
    order_code: str
    due_kind: str
    due_on: date | None
    uses_left: int | None
    bookings: int | None = None


@dataclass(frozen=True, slots=True)
class EquipmentBoard:
    """The list by urgency and how many are in each state, whatever the state shown."""

    rows: tuple[BoardRow, ...]
    total: int
    stopped: int
    overdue: int
    due_soon: int


@dataclass(frozen=True, slots=True)
class BookingInfo:
    """An upcoming appointment that uses the equipment, as the actor reads it in the schedule."""

    appointment_id: UUID
    starts_at: datetime
    patient_name: str
    professional_name: str
    type_name: str


@dataclass(frozen=True, slots=True)
class EquipmentBookings:
    """The upcoming appointments of an equipment; ``more`` when the schedule has others not looked at."""

    items: tuple[BookingInfo, ...]
    total: int
    more: bool


@dataclass(frozen=True, slots=True)
class ExportFile:
    """A CSV of the book; the name says the list and the date, never a person."""

    filename: str
    content: str
    rows: int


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


def _today() -> date:
    from applications.med_patients.service_api import clinic_today
    from skeleton.tenancy.context import current_context

    return clinic_today(actor=_context_actor(current_context()))


def _context_actor(context: Any) -> Any:
    """The person of the context (``None`` in the system), for the clinic's clock."""
    from django.contrib.auth import get_user_model

    if context.actor is None:
        return None
    return get_user_model().objects.filter(pk=context.actor).first()


def _zone() -> Any:
    from zoneinfo import ZoneInfo

    from applications.med_patients.service_api import clinic_timezone
    from skeleton.tenancy.context import current_context

    return ZoneInfo(clinic_timezone(actor=_context_actor(current_context())).name)


def _book(actor: Any, *, write: bool = False) -> EquipmentBook:
    """The organization's book: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        found = authorized_queryset(EquipmentBook, user=actor, action="update" if write else "read").first()
    except PermissionDenied:
        found = None
    if found is None and write and _reads_book(actor):
        raise Forbidden()
    if found is None:
        raise NotFound()
    return found


def _reads_book(actor: Any) -> bool:
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        return authorized_queryset(EquipmentBook, user=actor, action="read").exists()
    except PermissionDenied:
        return False


def _writes_book(actor: Any, book_id: object) -> bool:
    """Whether the actor changes the book; a profile without the table's update only reads."""
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        return authorized_queryset(EquipmentBook, user=actor, action="update").filter(pk=book_id).exists()
    except PermissionDenied:
        return False


def _rows(actor: Any, model: type) -> Any:
    from skeleton.access.policies import authorized_queryset

    return authorized_queryset(model, user=actor, action="read")


def _equipment(actor: Any, equipment_id: object, *, write: bool = False) -> Equipment:
    book = _book(actor, write=write)
    rows = _rows(actor, Equipment).filter(book=book)
    if write:
        rows = rows.select_for_update()
    row = rows.filter(pk=as_uuid(equipment_id, field="equipment_id")).first()
    if row is None:
        raise NotFound()
    return row


def _text(value: object, field_name: str, limit: int, *, required: bool = False) -> str:
    if not isinstance(value, str) or len(value.strip()) > limit:
        raise InvalidInput({field_name: [gettext("Use até %(limit)d caracteres.") % {"limit": limit}]})
    text = value.strip()
    if required and not text:
        raise InvalidInput({field_name: [gettext("Preencha este campo.")]})
    return text


def _cents(value: object, field_name: str, *, optional: bool = False) -> int | None:
    if value is None and optional:
        return None
    if type(value) is not int or not 0 <= value <= 10**12:
        raise InvalidInput({field_name: [gettext("Informe um valor em centavos, sem negativos.")]})
    return value


def _date(value: object, field_name: str, *, optional: bool = False) -> date | None:
    if value is None and optional:
        return None
    if not isinstance(value, date) or isinstance(value, datetime):
        raise InvalidInput({field_name: [gettext("Informe uma data.")]})
    return value


def _supplier(actor: Any, supplier_id: object, field_name: str = "supplier_id") -> UUID | None:
    """A supplier the actor reads in the finance app; ``None`` when not given."""
    if supplier_id is None:
        return None
    from applications.med_finance.service_api import FinanceService

    identifier = as_uuid(supplier_id, field=field_name)
    try:
        FinanceService().supplier(actor=actor, supplier_id=identifier)
    except (NotFound, Forbidden):
        raise InvalidInput({field_name: [gettext("Escolha um fornecedor do financeiro.")]}) from None
    return identifier


def _equipment_values(actor: Any, data: object) -> dict[str, Any]:
    """The validated columns of the record card; the other apps' rows only when the actor reads them."""
    from applications.med_scheduling.service_api import SchedulingService

    if not isinstance(data, EquipmentInput):
        raise InvalidInput({"data": [gettext("Informe os dados do equipamento.")]})
    registration = _text(data.anvisa_registration, "anvisa_registration", 11)
    if registration and (not registration.isdigit() or len(registration) != 11):
        raise InvalidInput({"anvisa_registration": [gettext("O registro na Anvisa tem 11 dígitos.")]})
    if data.risk_class not in ("", *Equipment.RiskClass.values):
        raise InvalidInput({"risk_class": [gettext("Escolha a classe de risco.")]})
    values: dict[str, Any] = {
        "name": _text(data.name, "name", 120, required=True),
        "kind": _text(data.kind, "kind", 80, required=True),
        "manufacturer": _text(data.manufacturer, "manufacturer", 120),
        "model": _text(data.model, "model", 120),
        "serial_number": _text(data.serial_number, "serial_number", 80),
        "anvisa_registration": registration,
        "risk_class": data.risk_class,
        "location": _text(data.location, "location", 120),
        "notes": _text(data.notes, "notes", 2000),
        "acquired_on": _date(data.acquired_on, "acquired_on", optional=True),
        "warranty_until": _date(data.warranty_until, "warranty_until", optional=True),
        "acquisition_value": _cents(data.acquisition_value, "acquisition_value", optional=True),
        "residual_value": _cents(data.residual_value, "residual_value"),
    }
    if values["acquired_on"] and values["warranty_until"] and values["warranty_until"] < values["acquired_on"]:
        raise InvalidInput({"warranty_until": [gettext("A garantia não termina antes da aquisição.")]})
    life = data.useful_life_months
    if life is not None and (type(life) is not int or not 1 <= life <= 600):
        raise InvalidInput({"useful_life_months": [gettext("Informe a vida útil em meses, de 1 a 600.")]})
    values["useful_life_months"] = life
    value = values["acquisition_value"]
    if value is not None and values["residual_value"] > value:
        raise InvalidInput({"residual_value": [gettext("O valor residual não passa do valor de aquisição.")]})
    scheduling = SchedulingService()
    values["responsible_id"] = None
    if data.responsible_id is not None:
        identifier = as_uuid(data.responsible_id, field="responsible_id")
        try:
            known = {item.sysid for item in scheduling.professionals(actor=actor, active_only=False)}
        except (NotFound, Forbidden):
            known = set()
        if identifier not in known:
            raise InvalidInput({"responsible_id": [gettext("Escolha um profissional do consultório.")]})
        values["responsible_id"] = identifier
    values["supplier_id"] = _supplier(actor, data.supplier_id)
    values["room_id"] = None
    if data.room_id is not None:
        identifier = as_uuid(data.room_id, field="room_id")
        try:
            rooms = {item.sysid: item for item in scheduling.rooms(actor=actor, active_only=False)}
        except (NotFound, Forbidden):
            rooms = {}
        if identifier not in rooms or rooms[identifier].kind != "equipment":
            raise InvalidInput({"room_id": [gettext("Escolha um equipamento da agenda.")]})
        values["room_id"] = identifier
    return values


def _refuse_serial_twice(row: Equipment) -> None:
    if not row.serial_number:
        return
    others = Equipment.objects.filter(book_id=row.book_id, serial_number=row.serial_number).exclude(pk=row.pk)
    if others.exists():
        raise InvalidInput({"serial_number": [gettext("Já existe um equipamento com este número de série no livro.")]})


def _refuse_room_twice(row: Equipment) -> None:
    if row.room_id is None:
        return
    others = Equipment.objects.filter(room_id=row.room_id).exclude(pk=row.pk).exclude(status=services.RETIRED)
    if others.exists():
        raise InvalidInput({"room_id": [gettext("Este equipamento da agenda já está ligado a outra ficha.")]})


def _plan_state(plan: MaintenancePlan, equipment: Equipment, today: date) -> services.PlanState:
    return services.plan_state(
        unit=plan.unit,
        interval=plan.interval,
        notice=plan.notice,
        starts_on=plan.starts_on,
        last_done_on=plan.last_done_on,
        last_done_uses=plan.last_done_uses,
        usage_count=equipment.usage_count,
        equipment_status=equipment.status,
        today=today,
    )


SEVERITY = {"": 0, services.OK: 1, services.SUSPENDED: 2, services.DUE_SOON: 3, services.OVERDUE: 4}


def _worst_states(rows: list[Equipment], today: date) -> dict[UUID, str]:
    states: dict[UUID, str] = {}
    by_id = {row.pk: row for row in rows}
    plans = MaintenancePlan.objects.filter(equipment_id__in=list(by_id), is_active=True)
    for plan in plans:
        state = _plan_state(plan, by_id[plan.equipment_id], today).state
        if SEVERITY[state] > SEVERITY[states.get(plan.equipment_id, "")]:
            states[plan.equipment_id] = state
    return states


def _upcoming(actor: Any) -> tuple[dict[UUID, list[Any]], bool]:
    """The appointments still to happen that the actor reads, by room.

    The scheduling app has no filter by room, so this reads a bounded number of pages; the second
    value says whether there were more.
    """
    from applications.med_scheduling.service_api import SchedulingService

    rooms: dict[UUID, list[Any]] = {}
    cursor, now = None, timezone.now()
    for _page in range(BOOKING_PAGES):
        try:
            page = SchedulingService().appointments(actor=actor, start=now, cursor=cursor, page_size=100)
        except (NotFound, Forbidden):
            return rooms, False
        for item in page.items:
            if item.room_id is not None and item.status in ("scheduled", "confirmed"):
                rooms.setdefault(item.room_id, []).append(item)
        cursor = page.next_cursor
        if not cursor:
            return rooms, False
    return rooms, True


def equipment_info(row: Equipment, plan_state: str = "") -> EquipmentInfo:
    return EquipmentInfo(
        row.pk,
        row.code,
        row.name,
        row.kind,
        row.manufacturer,
        row.model,
        row.serial_number,
        row.anvisa_registration,
        row.risk_class,
        row.location,
        row.responsible_id,
        row.supplier_id,
        row.room_id,
        row.acquired_on,
        row.warranty_until,
        row.acquisition_value,
        row.useful_life_months,
        row.residual_value,
        row.usage_count,
        row.notes,
        row.status,
        row.retired_reason,
        row.revision,
        plan_state,
    )


def plan_info(row: MaintenancePlan, equipment: Equipment, today: date) -> PlanInfo:
    state = _plan_state(row, equipment, today) if row.is_active else services.PlanState("", None, None)
    return PlanInfo(
        row.pk,
        row.equipment_id,
        row.kind,
        row.description,
        row.interval,
        row.unit,
        row.executor,
        row.supplier_id,
        row.notice,
        row.starts_on,
        row.last_done_on,
        row.is_active,
        state.state,
        state.next_due,
        state.uses_left,
        row.revision,
    )


def order_info(row: ServiceOrder, equipment: Equipment) -> OrderInfo:
    return OrderInfo(
        row.pk,
        row.code,
        row.equipment_id,
        equipment.code,
        equipment.name,
        row.plan_id,
        row.kind,
        row.problem,
        row.executor,
        row.supplier_id,
        row.status,
        as_utc(row.opened_at),
        row.performed_on,
        as_utc(row.closed_at) if row.closed_at else None,
        row.result,
        row.restriction,
        row.report,
        row.parts_cost,
        row.service_cost,
        row.is_sealed,
        row.revision,
    )


def cost_info(row: Cost) -> CostInfo:
    return CostInfo(
        row.pk,
        row.equipment_id,
        row.origin,
        row.order_id,
        row.supplier_id,
        row.category,
        row.amount,
        row.occurred_on,
        row.due_date,
        row.bill_id,
        row.error,
        row.revision,
    )


def _depreciation(row: Equipment, today: date) -> DepreciationInfo | None:
    if row.acquisition_value is None or row.useful_life_months is None or row.acquired_on is None:
        return None
    value = services.depreciation(
        value=row.acquisition_value,
        residual=row.residual_value,
        life_months=row.useful_life_months,
        acquired_on=row.acquired_on,
        today=today,
    )
    return DepreciationInfo(value.monthly, value.months, value.accumulated, value.book_value)


def _record_event(row: Equipment, previous: str, occurred_on: date, reason: str, author: Any) -> None:
    EquipmentEvent(
        organization_id=row.organization_id,
        equipment=row,
        from_status=previous,
        to_status=row.status,
        occurred_on=occurred_on,
        reason=reason,
        author_id=getattr(author, "pk", None),
    ).save()


def _move(row: Equipment, target: str, *, occurred_on: date, reason: str, author: Any) -> None:
    """Change the state, keep the step in the timeline and let the schedule follow (the sync job)."""
    previous = row.status
    row.status = target
    row.save(update_fields={"status", "retired_reason"})
    _record_event(row, previous, occurred_on, reason, author)
    jobs.enqueue_sync(row, author)


def _category(actor: Any, value: object) -> str:
    from applications.med_finance.service_api import FinanceService

    codes = {item.code for item in FinanceService().expense_categories(actor=actor)}
    if value not in codes:
        raise InvalidInput({"category": [gettext("Escolha uma categoria de despesa.")]})
    return str(value)


def _send_bill(actor: Any, cost: Cost, description: str) -> None:
    """Ask the finance app for the bill of the cost; a refusal stays on the cost as a code, never lost."""
    from django.db import transaction

    from applications.med_finance.service_api import FinanceService

    try:
        with transaction.atomic():
            bills = FinanceService().create_bill(
                actor=actor,
                supplier_id=cost.supplier_id,
                description=description,
                category=cost.category,
                amount=cost.amount,
                due_date=cost.due_date,
                issue_date=cost.occurred_on,
                idempotency_key=f"equipment-cost:{cost.pk}",
                origin_app=APP_LABEL,
                origin_key=str(cost.pk),
            )
    except InvalidInput as error:
        cost.error = "supplier_inactive" if "supplier_id" in error.errors else "bill_refused"
    except (Forbidden, NotFound):
        cost.error = "finance_forbidden"
    except Conflict as error:
        cost.error = f"finance:{error.code}"[:40]
    else:
        cost.bill_id, cost.error = bills[0].sysid, ""
    cost.save(update_fields={"bill_id", "error"})


def _record_cost(
    actor: Any,
    equipment: Equipment,
    *,
    origin: str,
    order: ServiceOrder | None,
    supplier_id: UUID,
    category: str,
    amount: int,
    occurred_on: date,
    due_date: date,
    description: str,
) -> Cost:
    from skeleton.service_api.events import EventService

    cost = Cost(
        organization_id=equipment.organization_id,
        equipment=equipment,
        label=f"{equipment.name} ({equipment.code})"[:160],
        origin=origin,
        order=order,
        supplier_id=supplier_id,
        category=category,
        amount=amount,
        occurred_on=occurred_on,
        due_date=due_date,
    )
    cost.save()
    EventService().publish(
        actor=actor,
        event_type=COST_EVENT,
        record_id=cost.pk,
        data=(
            ("equipment", str(equipment.pk)),
            ("label", cost.label),
            ("origin", origin),
            ("category", category),
            ("amount", amount),
        ),
    )
    _send_bill(actor, cost, description)
    return cost


def _attachments(actor: Any, table_key: str, record_id: UUID) -> int:
    from skeleton.service_api.files import FileService

    return len(FileService().list(actor=actor, table_key=table_key, record_id=record_id, page_size=10).items)


# ------------------------------------------------------------------------------------ service


class EquipmentService(ServiceAPI):
    """The equipment of the clinic: the inventory, the maintenance and calibration, the uses and the costs."""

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
        """Create the organization's book of equipment and share it with groups.

        Autorização: a capacidade ``access.manage`` e ``create`` na tabela do livro.
        Erros: Forbidden; InvalidInput para chave ou grupos inválidos; Conflict("already_set_up") se
        já existe um livro criado com outra chave.
        Efeitos: cria o livro e concede leitura (e alteração aos escritores) aos grupos. A mesma chave
        devolve o já criado.
        """
        from skeleton.access.policies import has_table_permission
        from skeleton.service_api.access import AccessService
        from skeleton.tenancy.context import current_context

        _key(idempotency_key)
        groups: dict[UUID, tuple[str, ...]] = {}
        for field_name, value, actions in (
            ("writer_group_ids", writer_group_ids, ("read", "update")),
            ("reader_group_ids", reader_group_ids, ("read",)),
        ):
            if not isinstance(value, tuple) or len(value) > 20:
                raise InvalidInput({field_name: [gettext("Informe até 20 grupos.")]})
            for item in value:
                groups.setdefault(as_uuid(item, field=field_name), actions)
        access = AccessService()
        if "access.manage" not in access.capabilities(actor=actor):
            raise Forbidden()
        if not has_table_permission(EquipmentBook, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-equipment:book:{organization}:{idempotency_key}")
        existing = EquipmentBook.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up")
            return BookInfo(existing.pk, existing.name, True, existing.revision)
        book = EquipmentBook(
            sysid=sysid,
            organization_id=organization,
            owner_id=actor.pk,
            visibility="private",
            name=gettext("Equipamentos"),
        )
        book.save()
        for group, actions in groups.items():
            for action in actions:
                access.grant_record_access(
                    actor=actor, table_key=BOOK_TABLE, record_id=book.pk, action=action, group_id=group
                )
        return BookInfo(book.pk, book.name, True, book.revision)

    @service_method(read_only=True, since="0.4.0")
    def book(self, *, actor: Any) -> BookInfo:
        """The organization's book, and whether the actor writes it.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível (inclusive antes do ``setup``).
        Efeitos: nenhum.
        """

        book = _book(actor)
        writable = _writes_book(actor, book.pk)
        return BookInfo(book.pk, book.name, writable, book.revision)

    @service_method(read_only=True, since="0.4.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has the book, for the clinic setup assistant.

        Autorização: nenhuma além do contexto (só diz se existe).
        Erros: nenhum além do contrato.
        Efeitos: nenhum.
        """
        return EquipmentBook.objects.exists()

    # ---------------------------------------------------------------- record card

    @service_method(read_only=False, since="0.4.0")
    def register(self, *, actor: Any, data: EquipmentInput, idempotency_key: str) -> EquipmentInfo:
        """Register an equipment received (#152), with its patrimonial code from the core's numbering.

        Autorização: alteração no livro; o profissional, o fornecedor e o recurso da agenda, quando
        informados, precisam ser legíveis pelo ator nas apps deles.
        Erros: NotFound; Forbidden; InvalidInput para campo inválido, número de série repetido no
        livro, registro Anvisa sem 11 dígitos ou recurso de outro tipo.
        Efeitos: grava a ficha em ``received`` e o primeiro passo da linha do tempo. A mesma chave
        devolve a já criada.
        """
        from skeleton.service_api.sequences import SequenceService
        from skeleton.tenancy.context import current_context

        book = _book(actor, write=True)
        organization = current_context().organization_id
        sysid = uuid.uuid5(
            uuid.NAMESPACE_URL, f"med-equipment:equipment:{organization}:{actor.pk}:{_key(idempotency_key)}"
        )
        existing = Equipment.objects.filter(pk=sysid).first()
        if existing is not None:
            return equipment_info(existing)
        values = _equipment_values(actor, data)
        row = Equipment(sysid=sysid, organization_id=organization, book=book, **values)
        _refuse_serial_twice(row)
        _refuse_room_twice(row)
        row.code = SequenceService().next_number(actor=actor, key=EQUIPMENT_SEQUENCE).formatted
        row.save()
        _record_event(row, "", values["acquired_on"] or _today(), gettext("Cadastro"), actor)
        return equipment_info(row)

    @service_method(read_only=False, since="0.4.0")
    def update(self, *, actor: Any, equipment_id: UUID, data: EquipmentInput, expected_revision: int) -> EquipmentInfo:
        """Change the record card, with CAS; the code and the state never change here.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput como em ``register``; Conflict("stale_revision");
        Conflict("retired") para equipamento baixado.
        Efeitos: grava os campos que mudam; trocar o recurso da agenda faz a agenda seguir o estado.
        """
        row = _equipment(actor, equipment_id, write=True)
        _check_revision(row, expected_revision)
        if row.status == services.RETIRED:
            raise Conflict("retired")
        values = _equipment_values(actor, data)
        room_before = row.room_id
        changed = {name for name, value in values.items() if getattr(row, name) != value}
        for name in changed:
            setattr(row, name, values[name])
        _refuse_serial_twice(row)
        _refuse_room_twice(row)
        if changed:
            row.save(update_fields=changed)
        if row.room_id != room_before:
            jobs.enqueue_sync(row, actor)
        return equipment_info(row)

    @service_method(read_only=False, since="0.4.0")
    def change_status(
        self,
        *,
        actor: Any,
        equipment_id: UUID,
        status: str,
        occurred_on: date,
        reason: str = "",
        retired_reason: str = "",
        expected_revision: int,
    ) -> EquipmentInfo:
        """Move the equipment in its lifecycle (#152): only the transitions of the ADR; retired is final.

        Inativar ou baixar desliga o recurso vinculado na agenda (por uma tarefa do sistema), e
        voltar ao uso o religa. Manutenção pela ordem de serviço também passa por aqui.
        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("invalid_transition"); Conflict("open_order") para sair
        da manutenção com ordem aberta; InvalidInput para data futura, motivo longo ou baixa sem
        motivo; Conflict("stale_revision").
        Efeitos: grava o estado e o passo da linha do tempo com data, motivo e autor.
        """
        row = _equipment(actor, equipment_id, write=True)
        _check_revision(row, expected_revision)
        if not services.allowed(row.status, status):
            raise Conflict("invalid_transition")
        occurred_on = _date(occurred_on, "occurred_on")
        if occurred_on > _today():
            raise InvalidInput({"occurred_on": [gettext("A data não pode estar no futuro.")]})
        reason = _text(reason, "reason", 200)
        if status == services.RETIRED:
            if retired_reason not in Equipment.RetiredReason.values:
                raise InvalidInput({"retired_reason": [gettext("Escolha o motivo da baixa.")]})
            row.retired_reason = retired_reason
        if row.status == services.MAINTENANCE and status != services.RETIRED:
            if ServiceOrder.objects.filter(equipment=row, status=ServiceOrder.Status.OPEN).exists():
                raise Conflict("open_order")
        _move(row, status, occurred_on=occurred_on, reason=reason or row.retired_reason, author=actor)
        if status in (services.RETIRED,):
            MaintenancePlan.objects.filter(equipment=row, is_active=True).update(is_active=False)
        return equipment_info(row)

    @service_method(read_only=True, since="0.4.0")
    def list(
        self,
        *,
        actor: Any,
        status: str = "",
        kind: str = "",
        location: str = "",
        plan_state: str = "",
    ) -> tuple[EquipmentInfo, ...]:
        """The equipment of the book (#157), by code, filtered by state, kind, place and plan state.

        ``plan_state`` keeps the equipment whose worst active plan is in it ("overdue", "due_soon").
        Autorização: leitura do livro.
        Erros: NotFound; InvalidInput para filtro desconhecido ou longo.
        Efeitos: nenhum.
        """
        book = _book(actor)
        if status not in ("", *Equipment.Status.values):
            raise InvalidInput({"status": [gettext("Situação desconhecida.")]})
        if plan_state not in ("", *SEVERITY):
            raise InvalidInput({"plan_state": [gettext("Situação de plano desconhecida.")]})
        rows = _rows(actor, Equipment).filter(book=book)
        if status:
            rows = rows.filter(status=status)
        if kind:
            rows = rows.filter(kind__iexact=_text(kind, "kind", 80))
        if location:
            rows = rows.filter(location__icontains=_text(location, "location", 120))
        found = list(rows.order_by("code", "sysid")[:LIST_LIMIT])
        states = _worst_states(found, _today())
        result = [equipment_info(row, states.get(row.pk, "")) for row in found]
        if plan_state:
            result = [item for item in result if item.plan_state == plan_state]
        return tuple(result)

    @service_method(read_only=True, since="0.6.0")
    def board(
        self, *, actor: Any, state: str = "", kind: str = "", query: str = "", bookings: bool = False
    ) -> EquipmentBoard:
        """The equipment by urgency (#232): the stopped first, then the overdue and the due soon.

        ``query`` is a part of the name, the code or the place. The retired are left out unless the
        search finds them. ``bookings`` also counts the upcoming appointments of the stopped ones.
        Autorização: leitura do livro; as consultas, só das agendas que o ator lê.
        Erros: NotFound; InvalidInput para filtro desconhecido ou longo.
        Efeitos: nenhum.
        """
        from django.core.exceptions import ValidationError

        from skeleton.service_api import search_queryset

        book = _book(actor)
        if state not in BOARD_STATES:
            raise InvalidInput({"state": [gettext("Situação desconhecida.")]})
        rows = _rows(actor, Equipment).filter(book=book)
        if kind:
            rows = rows.filter(kind__iexact=_text(kind, "kind", 80))
        term = _text(query, "query", 100).strip()
        if term:
            try:
                rows = search_queryset(rows, fields=("name", "code", "location"), term=term, config="simple")
            except ValidationError:
                raise InvalidInput({"query": [gettext("Busque com 2 a 100 caracteres.")]}) from None
        else:
            rows = rows.exclude(status=services.RETIRED)
        found = {row.pk: row for row in rows.order_by("code", "sysid")[:LIST_LIMIT]}
        today = _today()
        plans: dict[UUID, tuple[Any, ...]] = {}
        for plan in MaintenancePlan.objects.filter(equipment_id__in=list(found), is_active=True):
            current = _plan_state(plan, found[plan.equipment_id], today)
            entry = (-SEVERITY[current.state], current.next_due or date.max, str(plan.pk), plan.kind, current)
            plans[plan.equipment_id] = min(plans.get(plan.equipment_id, entry), entry, key=lambda item: item[:3])
        stopped = {row.pk for row in found.values() if row.status in (services.MAINTENANCE, services.INACTIVE)}
        since: dict[UUID, date] = {}
        for event in EquipmentEvent.objects.filter(equipment_id__in=stopped).order_by("occurred_on", "created_at"):
            if event.to_status == found[event.equipment_id].status:
                since[event.equipment_id] = event.occurred_on
        orders = {
            order.equipment_id: order
            for order in ServiceOrder.objects.filter(equipment_id__in=stopped, status=ServiceOrder.Status.OPEN)
        }
        rooms = _upcoming(actor)[0] if bookings and any(found[pk].room_id for pk in stopped) else {}
        board = []
        for row in found.values():
            _severity, _due, _pk, due_kind, plan = plans.get(row.pk, (0, None, "", "", None))
            plan_state = plan.state if plan else ""
            urgent = plan_state in (services.OVERDUE, services.DUE_SOON) and row.status != services.RETIRED
            order = orders.get(row.pk)
            board.append(
                BoardRow(
                    equipment_info(row, plan_state),
                    "stopped" if row.pk in stopped else plan_state if urgent else "",
                    since.get(row.pk),
                    order.pk if order else None,
                    order.code if order else "",
                    due_kind,
                    plan.next_due if plan else None,
                    plan.uses_left if plan else None,
                    len(rooms.get(row.room_id, ())) if bookings and row.pk in stopped else None,
                )
            )
        rank = {"stopped": 0, "overdue": 1, "due_soon": 2, "": 3}
        board.sort(
            key=lambda item: (
                item.equipment.status == services.RETIRED,
                rank[item.urgency],
                (item.stopped_since if item.urgency == "stopped" else item.due_on) or date.max,
                item.equipment.name.casefold(),
                item.equipment.code,
            )
        )
        counts = {name: sum(item.urgency == name for item in board) for name in BOARD_STATES if name}
        return EquipmentBoard(
            tuple(item for item in board if not state or item.urgency == state),
            len(board),
            counts["stopped"],
            counts["overdue"],
            counts["due_soon"],
        )

    @service_method(read_only=True, since="0.6.0")
    def bookings(self, *, actor: Any, equipment_id: UUID, limit: int = 50) -> EquipmentBookings:
        """The upcoming appointments that use the equipment, the next first (#232).

        Autorização: leitura do livro e de cada agenda; as consultas das agendas que o ator não lê
        ficam de fora, assim como o nome do paciente que ele não lê.
        Erros: NotFound; InvalidInput para limite fora de 1 a 200.
        Efeitos: nenhum.
        """
        from applications.med_patients.service_api import PatientService
        from applications.med_scheduling.service_api import SchedulingService

        if type(limit) is not int or not 1 <= limit <= 200:
            raise InvalidInput({"limit": [gettext("Informe um limite de 1 a 200.")]})
        row = _equipment(actor, equipment_id)
        if row.room_id is None:
            return EquipmentBookings((), 0, False)
        rooms, more = _upcoming(actor)
        found = rooms.get(row.room_id, [])
        shown = found[:limit]
        if not shown:
            return EquipmentBookings((), 0, more)
        scheduling = SchedulingService()
        patients = PatientService().summaries(
            actor=actor, patient_ids=tuple(dict.fromkeys(item.patient_id for item in shown))
        )
        names = {item.sysid: item.display_name for item in patients}
        types = {item.sysid: item.name for item in scheduling.appointment_types(actor=actor, active_only=False)}
        professionals = {
            item.sysid: item.display_name for item in scheduling.professionals(actor=actor, active_only=False)
        }
        return EquipmentBookings(
            tuple(
                BookingInfo(
                    item.sysid,
                    item.starts_at,
                    names.get(item.patient_id, ""),
                    professionals.get(item.professional_id, ""),
                    types.get(item.appointment_type_id, ""),
                )
                for item in shown
            ),
            len(found),
            more,
        )

    @service_method(read_only=True, since="0.4.0")
    def kinds(self, *, actor: Any) -> tuple[str, ...]:
        """The kinds of equipment of the book, for the filter of the list.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        book = _book(actor)
        rows = _rows(actor, Equipment).filter(book=book).values_list("kind", flat=True).distinct()
        return tuple(sorted(set(rows), key=str.casefold))

    @service_method(read_only=True, since="0.4.0")
    def detail(self, *, actor: Any, equipment_id: UUID) -> EquipmentDetail:
        """The record card with its plans, timeline, orders, costs and depreciation.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """

        row = _equipment(actor, equipment_id)
        today = _today()
        plans = tuple(plan_info(plan, row, today) for plan in MaintenancePlan.objects.filter(equipment=row))
        states = [plan.state for plan in plans if plan.is_active]
        worst = max(states, key=lambda state: SEVERITY[state], default="")
        timeline = tuple(
            EventInfo(
                item.from_status, item.to_status, item.occurred_on, item.reason, item.author_id, as_utc(item.created_at)
            )
            for item in EquipmentEvent.objects.filter(equipment=row).order_by("-occurred_on", "-created_at")[:200]
        )
        orders = tuple(order_info(item, row) for item in ServiceOrder.objects.filter(equipment=row)[:200])
        costs = tuple(cost_info(item) for item in Cost.objects.filter(equipment=row))
        writable = _writes_book(actor, row.book_id)
        return EquipmentDetail(
            equipment_info(row, worst),
            plans,
            timeline,
            orders,
            costs,
            _depreciation(row, today),
            (row.acquisition_value or 0) + sum(item.parts_cost + item.service_cost for item in orders),
            writable,
            tuple(sorted(services.TRANSITIONS[row.status])),
        )

    # ---------------------------------------------------------------- plans

    def _plan_values(self, actor: Any, data: object) -> dict[str, Any]:
        if not isinstance(data, PlanInput):
            raise InvalidInput({"data": [gettext("Informe o plano.")]})
        if data.kind not in MaintenancePlan.Kind.values:
            raise InvalidInput({"kind": [gettext("Escolha o tipo do plano.")]})
        if data.unit not in MaintenancePlan.Unit.values:
            raise InvalidInput({"unit": [gettext("Escolha a periodicidade em dias, meses ou usos.")]})
        if type(data.interval) is not int or not 1 <= data.interval <= 100000:
            raise InvalidInput({"interval": [gettext("Informe a periodicidade, de 1 a 100.000.")]})
        if type(data.notice) is not int or not 0 <= data.notice <= 10000:
            raise InvalidInput({"notice": [gettext("Informe a antecedência do aviso, de 0 a 10.000.")]})
        if data.executor not in MaintenancePlan.Executor.values:
            raise InvalidInput({"executor": [gettext("Escolha quem executa.")]})
        supplier = _supplier(actor, data.supplier_id)
        if data.executor == MaintenancePlan.Executor.SUPPLIER and supplier is None:
            raise InvalidInput({"supplier_id": [gettext("Escolha o fornecedor que executa o plano.")]})
        return {
            "kind": data.kind,
            "interval": data.interval,
            "unit": data.unit,
            "notice": data.notice,
            "executor": data.executor,
            "supplier_id": supplier,
            "starts_on": _date(data.starts_on, "starts_on"),
            "description": _text(data.description, "description", 200),
        }

    @service_method(read_only=False, since="0.4.0")
    def add_plan(self, *, actor: Any, equipment_id: UUID, data: PlanInput, idempotency_key: str) -> PlanInfo:
        """Give the equipment a plan of preventive maintenance, calibration, electrical safety or qualification (#153).

        A plan by usage counts the uses from now: the equipment's counter is its starting point.
        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("retired") para equipamento baixado; InvalidInput para
        tipo, periodicidade, antecedência ou executor inválidos.
        Efeitos: grava o plano. A mesma chave devolve o já criado.
        """
        from skeleton.tenancy.context import current_context

        row = _equipment(actor, equipment_id, write=True)
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-equipment:plan:{organization}:{actor.pk}:{_key(idempotency_key)}")
        existing = MaintenancePlan.objects.filter(pk=sysid).first()
        if existing is not None:
            return plan_info(existing, row, _today())
        if row.status == services.RETIRED:
            raise Conflict("retired")
        plan = MaintenancePlan(
            sysid=sysid,
            organization_id=organization,
            equipment=row,
            last_done_uses=row.usage_count,
            **self._plan_values(actor, data),
        )
        plan.save()
        return plan_info(plan, row, _today())

    @service_method(read_only=False, since="0.4.0")
    def update_plan(self, *, actor: Any, plan_id: UUID, data: PlanInput, expected_revision: int) -> PlanInfo:
        """Change a plan, with CAS; the executions already made stay.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("retired"); InvalidInput como em ``add_plan``;
        Conflict("stale_revision").
        Efeitos: grava os campos que mudam.
        """
        plan = self._plan(actor, plan_id, write=True)
        _check_revision(plan, expected_revision)
        equipment = Equipment.objects.get(pk=plan.equipment_id)
        if equipment.status == services.RETIRED:
            raise Conflict("retired")
        values = self._plan_values(actor, data)
        changed = {name for name, value in values.items() if getattr(plan, name) != value}
        for name in changed:
            setattr(plan, name, values[name])
        if changed:
            plan.save(update_fields=changed)
        return plan_info(plan, equipment, _today())

    @service_method(read_only=False, since="0.4.0")
    def set_plan_active(self, *, actor: Any, plan_id: UUID, active: bool, expected_revision: int) -> PlanInfo:
        """End a plan, or take it back; nothing is deleted.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("retired") para retomar plano de equipamento baixado;
        Conflict("stale_revision").
        Efeitos: grava ``is_active``.
        """
        plan = self._plan(actor, plan_id, write=True)
        _check_revision(plan, expected_revision)
        if type(active) is not bool:
            raise InvalidInput({"active": [gettext("Informe se o plano fica ativo.")]})
        equipment = Equipment.objects.get(pk=plan.equipment_id)
        if active and equipment.status == services.RETIRED:
            raise Conflict("retired")
        if plan.is_active != active:
            plan.is_active = active
            plan.save(update_fields={"is_active"})
        return plan_info(plan, equipment, _today())

    def _plan(self, actor: Any, plan_id: object, *, write: bool = False) -> MaintenancePlan:
        book = _book(actor, write=write)
        rows = _rows(actor, MaintenancePlan).filter(equipment__book=book)
        if write:
            rows = rows.select_for_update()
        plan = rows.filter(pk=as_uuid(plan_id, field="plan_id")).first()
        if plan is None:
            raise NotFound()
        return plan

    @service_method(read_only=True, since="0.4.0")
    def due_plans(self, *, actor: Any, limit: int = 20) -> tuple[DuePlan, ...]:
        """The active plans overdue or due soon of the book (#153), the overdue first, for the dashboard.

        Autorização: leitura do livro; sem livro legível, nada.
        Erros: InvalidInput para limite fora de 1 a 100.
        Efeitos: nenhum.
        """
        if type(limit) is not int or not 1 <= limit <= 100:
            raise InvalidInput({"limit": [gettext("Informe um limite de 1 a 100.")]})
        try:
            book = _book(actor)
        except NotFound:
            return ()
        today = _today()
        equipment = {
            row.pk: row
            for row in _rows(actor, Equipment)
            .filter(book=book)
            .exclude(status__in=(services.RETIRED, services.INACTIVE))
        }
        due = []
        for plan in MaintenancePlan.objects.filter(equipment_id__in=list(equipment), is_active=True):
            row = equipment[plan.equipment_id]
            state = _plan_state(plan, row, today)
            if state.state in (services.OVERDUE, services.DUE_SOON):
                due.append(
                    DuePlan(
                        plan.pk, row.pk, row.code, row.name, plan.kind, state.state, state.next_due, state.uses_left
                    )
                )
        due.sort(key=lambda item: (item.state != services.OVERDUE, item.next_due or date.max, item.equipment_code))
        return tuple(due[:limit])

    # ---------------------------------------------------------------- service orders

    def _order(self, actor: Any, order_id: object, *, write: bool = False) -> ServiceOrder:
        book = _book(actor, write=write)
        rows = _rows(actor, ServiceOrder).filter(equipment__book=book)
        if write:
            rows = rows.select_for_update()
        order = rows.filter(pk=as_uuid(order_id, field="order_id")).first()
        if order is None:
            raise NotFound()
        return order

    @service_method(read_only=False, since="0.4.0")
    def open_order(
        self,
        *,
        actor: Any,
        equipment_id: UUID,
        kind: str,
        plan_id: UUID | None = None,
        problem: str = "",
        executor: str = "internal",
        supplier_id: UUID | None = None,
        idempotency_key: str,
    ) -> OrderInfo:
        """Open a service order (#154): the equipment goes to maintenance and its resource is blocked.

        A corrective order needs the problem; an order of a plan takes its kind. The block of the
        schedule's resource is made by a task of the system, from the opening on.
        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("invalid_transition") para equipamento que não está em
        uso nem recebido; Conflict("open_order") com outra ordem aberta; InvalidInput para tipo,
        plano de outro equipamento, problema ausente ou executor sem fornecedor.
        Efeitos: grava a ordem com o número do núcleo, põe o equipamento em manutenção e registra o
        passo. A mesma chave devolve a já aberta.
        """
        from skeleton.service_api.sequences import SequenceService
        from skeleton.tenancy.context import current_context

        row = _equipment(actor, equipment_id, write=True)
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-equipment:order:{organization}:{actor.pk}:{_key(idempotency_key)}")
        existing = ServiceOrder.objects.filter(pk=sysid).first()
        if existing is not None:
            return order_info(existing, row)
        plan = None
        if plan_id is not None:
            plan = MaintenancePlan.objects.filter(pk=as_uuid(plan_id, field="plan_id"), equipment=row).first()
            if plan is None or not plan.is_active:
                raise InvalidInput({"plan_id": [gettext("Escolha um plano ativo deste equipamento.")]})
            kind = plan.kind
        if kind not in ServiceOrder.Kind.values:
            raise InvalidInput({"kind": [gettext("Escolha o tipo da ordem.")]})
        problem = _text(problem, "problem", 2000)
        if kind == ServiceOrder.Kind.CORRECTIVE and not problem:
            raise InvalidInput({"problem": [gettext("Descreva o problema relatado.")]})
        if executor not in MaintenancePlan.Executor.values:
            raise InvalidInput({"executor": [gettext("Escolha quem executa.")]})
        supplier = _supplier(actor, supplier_id)
        if executor == MaintenancePlan.Executor.SUPPLIER and supplier is None:
            raise InvalidInput({"supplier_id": [gettext("Escolha o fornecedor que executa.")]})
        if row.status not in (services.IN_SERVICE, services.RECEIVED, services.MAINTENANCE):
            raise Conflict("invalid_transition")
        if ServiceOrder.objects.filter(equipment=row, status=ServiceOrder.Status.OPEN).exists():
            raise Conflict("open_order")
        order = ServiceOrder(
            sysid=sysid,
            organization_id=organization,
            equipment=row,
            plan=plan,
            code=SequenceService().next_number(actor=actor, key=ORDER_SEQUENCE).formatted,
            kind=kind,
            problem=problem,
            executor=executor,
            supplier_id=supplier,
            opened_at=timezone.now(),
        )
        order.save()
        if row.status == services.MAINTENANCE:
            jobs.enqueue_sync(row, actor, token=str(order.pk))
        else:
            _move(row, services.MAINTENANCE, occurred_on=_today(), reason=order.code, author=actor)
        return order_info(order, row)

    @service_method(read_only=False, since="0.4.0")
    def close_order(
        self,
        *,
        actor: Any,
        order_id: UUID,
        performed_on: date,
        result: str,
        restriction: str = "",
        report: str = "",
        parts_cost: int = 0,
        service_cost: int = 0,
        category: str = "",
        due_date: date | None = None,
        expected_revision: int,
    ) -> OrderInfo:
        """Close a service order with its result and seal it (#154); reschedule its plan.

        Approved (with or without a restriction), the equipment goes back to use; failed, it stays
        inactive. Either way the block of the schedule is released. A calibration closes approved
        only with the certificate attached. With a cost, a supplier (the order's or the
        equipment's) and an expense ``category``, a bill goes to the finance app (#156); a refusal
        there stays on the cost, the close is kept.
        Autorização: alteração no livro; a conta, alteração na carteira do fornecedor.
        Erros: NotFound; Forbidden; Conflict("closed") para ordem já fechada;
        Conflict("certificate_missing"); InvalidInput para data futura ou antes da abertura,
        resultado, restrição ausente, custos ou categoria inválidos; Conflict("stale_revision").
        Efeitos: grava o fechamento, o selo, o estado do equipamento, a data do plano e o custo.
        """
        from skeleton.service_api.records import RecordSealService

        order = self._order(actor, order_id, write=True)
        _check_revision(order, expected_revision)
        if order.status != ServiceOrder.Status.OPEN:
            raise Conflict("closed")
        equipment = Equipment.objects.select_for_update().get(pk=order.equipment_id)
        performed_on = _date(performed_on, "performed_on")
        today = _today()
        if performed_on > today or performed_on < timezone.localtime(order.opened_at, _zone()).date():
            raise InvalidInput({"performed_on": [gettext("A execução fica entre a abertura e hoje.")]})
        if result not in ServiceOrder.Result.values:
            raise InvalidInput({"result": [gettext("Escolha o resultado.")]})
        restriction = _text(restriction, "restriction", 500)
        if result == ServiceOrder.Result.RESTRICTED and not restriction:
            raise InvalidInput({"restriction": [gettext("Descreva a restrição.")]})
        report = _text(report, "report", 4000)
        parts, service = _cents(parts_cost, "parts_cost"), _cents(service_cost, "service_cost")
        total = (parts or 0) + (service or 0)
        supplier = order.supplier_id or equipment.supplier_id
        if total and category:
            category = _category(actor, category)
            if supplier is None:
                raise InvalidInput({"category": [gettext("A conta pede o fornecedor da ordem ou do equipamento.")]})
            due_date = _date(due_date, "due_date")
        approved = result != ServiceOrder.Result.FAILED
        if order.kind == ServiceOrder.Kind.CALIBRATION and approved and not _attachments(actor, ORDER_TABLE, order.pk):
            raise Conflict("certificate_missing")
        order.performed_on, order.result, order.restriction, order.report = performed_on, result, restriction, report
        order.parts_cost, order.service_cost = parts, service
        order.status, order.closed_at = ServiceOrder.Status.CLOSED, timezone.now()
        order.save()
        RecordSealService().seal(
            actor=actor, table_key=ORDER_TABLE, record_id=order.pk, expected_revision=order.revision
        )
        order.refresh_from_db()
        if order.plan_id is not None:
            plan = MaintenancePlan.objects.select_for_update().get(pk=order.plan_id)
            plan.last_done_on, plan.last_done_uses = performed_on, equipment.usage_count
            plan.save(update_fields={"last_done_on", "last_done_uses"})
        if equipment.status == services.MAINTENANCE:
            target = services.IN_SERVICE if approved else services.INACTIVE
            _move(equipment, target, occurred_on=performed_on, reason=order.code, author=actor)
        else:
            jobs.enqueue_sync(equipment, actor, token=f"{order.pk}:close")
        if total and category:
            _record_cost(
                actor,
                equipment,
                origin=Cost.Origin.SERVICE_ORDER,
                order=order,
                supplier_id=supplier,
                category=category,
                amount=total,
                occurred_on=performed_on,
                due_date=due_date,
                description=gettext("%(order)s · %(equipment)s") % {"order": order.code, "equipment": equipment.code},
            )
        return order_info(order, equipment)

    @service_method(read_only=True, since="0.4.0")
    def orders(
        self,
        *,
        actor: Any,
        equipment_id: UUID | None = None,
        status: str = "",
        start: date | None = None,
        end: date | None = None,
    ) -> tuple[OrderInfo, ...]:
        """The service orders of the book, the newest first; ``start`` and ``end`` by the opening day.

        Autorização: leitura do livro.
        Erros: NotFound; InvalidInput para situação ou período inválidos.
        Efeitos: nenhum.
        """
        book = _book(actor)
        if status not in ("", *ServiceOrder.Status.values):
            raise InvalidInput({"status": [gettext("Situação desconhecida.")]})
        rows = _rows(actor, ServiceOrder).filter(equipment__book=book)
        if equipment_id is not None:
            rows = rows.filter(equipment_id=as_uuid(equipment_id, field="equipment_id"))
        if status:
            rows = rows.filter(status=status)
        rows = _in_period(rows, start, end)
        found = list(rows.order_by("-opened_at", "sysid")[:LIST_LIMIT])
        equipment = {row.pk: row for row in Equipment.objects.filter(pk__in={item.equipment_id for item in found})}
        return tuple(order_info(item, equipment[item.equipment_id]) for item in found)

    @service_method(read_only=True, since="0.4.0")
    def order(self, *, actor: Any, order_id: UUID) -> OrderInfo:
        """A service order.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        order = self._order(actor, order_id)
        return order_info(order, Equipment.objects.get(pk=order.equipment_id))

    # ---------------------------------------------------------------- uses

    @service_method(read_only=True, since="0.4.0")
    def consumable_items(self, *, actor: Any) -> tuple[Any, ...]:
        """The equipment in use the actor may record as used in an encounter (#155), unit "uso".

        Autorização: leitura do livro; sem livro legível, nada.
        Erros: nenhum além do contrato.
        Efeitos: nenhum.
        """
        from applications.med_records.service_api import ConsumableItem

        try:
            book = _book(actor)
        except NotFound:
            return ()
        rows = _rows(actor, Equipment).filter(book=book, status=services.IN_SERVICE).order_by("name", "code")[:200]
        return tuple(ConsumableItem(str(row.pk), f"{row.name} ({row.code})", "uso") for row in rows)

    @service_method(read_only=True, since="0.4.0")
    def uses(self, *, actor: Any, equipment_id: UUID, start: date, end: date) -> UseSummary:
        """The uses of an equipment between two days of the clinic (#155), by professional.

        Autorização: leitura do livro.
        Erros: NotFound; InvalidInput para período invertido ou de mais de 366 dias.
        Efeitos: nenhum.
        """
        from django.db.models import Count, Sum

        row = _equipment(actor, equipment_id)
        start, end = _date(start, "start"), _date(end, "end")
        if end < start or (end - start).days > 366:
            raise InvalidInput({"end": [gettext("Escolha um período de até um ano.")]})
        rows = _in_period(EquipmentUse.objects.filter(equipment=row), start, end, field_name="used_at")
        total = rows.aggregate(uses=Sum("quantity"), encounters=Count("encounter", distinct=True))
        by_professional = tuple(
            (item["professional"], item["uses"])
            for item in rows.values("professional").annotate(uses=Sum("quantity")).order_by("-uses")
        )
        return UseSummary(start, end, total["uses"] or 0, total["encounters"] or 0, by_professional)

    # ---------------------------------------------------------------- costs

    @service_method(read_only=False, since="0.4.0")
    def record_acquisition(
        self, *, actor: Any, equipment_id: UUID, category: str, due_date: date, idempotency_key: str
    ) -> CostInfo:
        """Send the acquisition of the equipment to the bills to pay (#156), from its value and supplier.

        Autorização: alteração no livro; a conta, alteração na carteira do fornecedor.
        Erros: NotFound; Forbidden; InvalidInput sem valor, data de aquisição ou fornecedor, ou para
        categoria inválida; Conflict("already_recorded") com a aquisição já lançada.
        Efeitos: grava o custo e publica ``cost_recorded``; pede a conta ao financeiro, e a recusa
        dele fica no custo. A mesma chave devolve o já lançado.
        """
        row = _equipment(actor, equipment_id, write=True)
        _key(idempotency_key)
        existing = Cost.objects.filter(equipment=row, origin=Cost.Origin.ACQUISITION).first()
        if existing is not None:
            return cost_info(existing)
        if not row.acquisition_value or row.acquired_on is None or row.supplier_id is None:
            raise InvalidInput({"acquisition_value": [gettext("A ficha precisa do valor, da data e do fornecedor.")]})
        return cost_info(
            _record_cost(
                actor,
                row,
                origin=Cost.Origin.ACQUISITION,
                order=None,
                supplier_id=row.supplier_id,
                category=_category(actor, category),
                amount=row.acquisition_value,
                occurred_on=row.acquired_on,
                due_date=_date(due_date, "due_date"),
                description=gettext("Aquisição · %(equipment)s") % {"equipment": row.code},
            )
        )

    @service_method(read_only=False, since="0.4.0")
    def retry_bill(self, *, actor: Any, cost_id: UUID, expected_revision: int) -> CostInfo:
        """Ask the finance app again for the bill of a cost it refused (an inactive supplier, say).

        Autorização: alteração no livro; a conta, alteração na carteira do fornecedor.
        Erros: NotFound; Forbidden; Conflict("already_billed"); Conflict("stale_revision").
        Efeitos: grava a conta, ou o novo motivo da recusa.
        """
        book = _book(actor, write=True)
        cost = _rows(actor, Cost).filter(equipment__book=book, pk=as_uuid(cost_id, field="cost_id")).first()
        if cost is None:
            raise NotFound()
        _check_revision(cost, expected_revision)
        if cost.bill_id is not None:
            raise Conflict("already_billed")
        equipment = Equipment.objects.get(pk=cost.equipment_id)
        label = cost.order.code if cost.order_id else gettext("Aquisição")
        _send_bill(actor, cost, f"{label} · {equipment.code}")
        return cost_info(cost)

    # ---------------------------------------------------------------- files

    def _target(self, actor: Any, target: str, record_id: object, *, write: bool = False) -> tuple[str, Any]:
        if target == "equipment":
            return EQUIPMENT_TABLE, _equipment(actor, record_id, write=write)
        if target == "order":
            order = self._order(actor, record_id, write=write)
            if write and order.is_sealed:
                raise Conflict("closed")
            return ORDER_TABLE, order
        raise InvalidInput({"target": [gettext("Anexo de ficha ou de ordem.")]})

    @service_method(read_only=False, since="0.4.0")
    def attach(self, *, actor: Any, target: str, record_id: UUID, extension: str, stream: Any) -> Any:
        """Attach a file to the record card (manual, invoice, contract) or to an open order (report, certificate).

        The file is named after the record's code and the time, never the name sent.
        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("closed") para ordem fechada; InvalidInput para tipo
        ou tamanho; Conflict("quota_exceeded").
        Efeitos: grava o arquivo pelos anexos do núcleo.
        """
        from skeleton.service_api.files import FileService

        table, row = self._target(actor, target, record_id, write=True)
        if extension not in ("pdf", "png", "jpg"):
            raise InvalidInput({"file": [gettext("Envie um PDF, PNG ou JPEG.")]})
        name = f"{row.code}-{timezone.now().strftime('%Y%m%d%H%M%S')}.{extension}"
        return FileService().attach(actor=actor, table_key=table, record_id=row.pk, filename=name, stream=stream)

    @service_method(read_only=True, since="0.4.0")
    def attachments(self, *, actor: Any, target: str, record_id: UUID) -> tuple[Any, ...]:
        """The files of the record card or of an order, oldest first (at most 50).

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        from skeleton.service_api.files import FileService

        table, row = self._target(actor, target, record_id)
        return tuple(FileService().list(actor=actor, table_key=table, record_id=row.pk, page_size=50).items)

    @service_method(read_only=True, since="0.4.0")
    def attachment_url(self, *, actor: Any, target: str, record_id: UUID, attachment_id: UUID) -> str:
        """The core's authorized download of a file of the record card or of an order.

        Autorização: leitura do livro.
        Erros: NotFound para arquivo de outro registro.
        Efeitos: nenhum.
        """
        from skeleton.service_api.files import FileService

        wanted = as_uuid(attachment_id, field="attachment_id")
        if wanted not in {item.sysid for item in self.attachments(actor=actor, target=target, record_id=record_id)}:
            raise NotFound()
        return FileService().download_url(actor=actor, attachment_id=wanted)

    # ---------------------------------------------------------------- export

    @service_method(read_only=False, since="0.4.0")
    def export_inventory(self, *, actor: Any) -> ExportFile:
        """The CSV of the inventory (#157): one line per equipment, with the next date of each plan.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: grava quem exportou e quantas linhas (a exportação é auditada).
        """
        book = _book(actor)
        today = _today()
        rows = list(_rows(actor, Equipment).filter(book=book).order_by("code", "sysid"))
        plans: dict[UUID, list[MaintenancePlan]] = {}
        for plan in MaintenancePlan.objects.filter(equipment_id__in=[row.pk for row in rows], is_active=True):
            plans.setdefault(plan.equipment_id, []).append(plan)
        status = dict(Equipment.Status.choices)
        kinds = dict(MaintenancePlan.Kind.choices)
        lines = []
        for row in rows:
            described = []
            for plan in plans.get(row.pk, []):
                state = _plan_state(plan, row, today)
                when = (
                    state.next_due.isoformat()
                    if state.next_due
                    else gettext("%(left)s usos") % {"left": state.uses_left}
                )
                described.append(f"{kinds[plan.kind]}: {when}")
            value = _depreciation(row, today)
            lines.append(
                (
                    row.code,
                    row.name,
                    row.kind,
                    row.manufacturer,
                    row.model,
                    row.serial_number,
                    row.anvisa_registration,
                    row.risk_class,
                    row.location,
                    status[row.status],
                    row.acquired_on.isoformat() if row.acquired_on else "",
                    services.reais(row.acquisition_value),
                    services.reais(value.book_value) if value else "",
                    row.usage_count,
                    " | ".join(described),
                )
            )
        header = (
            gettext("Código"),
            gettext("Nome"),
            gettext("Tipo"),
            gettext("Fabricante"),
            gettext("Modelo"),
            gettext("Número de série"),
            gettext("Registro Anvisa"),
            gettext("Classe de risco"),
            gettext("Local"),
            gettext("Situação"),
            gettext("Aquisição"),
            gettext("Valor de aquisição"),
            gettext("Valor contábil"),
            gettext("Usos"),
            gettext("Próximas datas dos planos"),
        )
        _log_export(actor, book, ExportLog.Kind.INVENTORY, None, None, len(lines))
        return ExportFile(
            f"equipamentos-inventario-{today.isoformat()}.csv", services.csv_text(header, lines), len(lines)
        )

    @service_method(read_only=False, since="0.4.0")
    def export_orders(self, *, actor: Any, start: date, end: date) -> ExportFile:
        """The CSV of the service orders opened in a period (#157).

        Autorização: leitura do livro.
        Erros: NotFound; InvalidInput para período invertido ou de mais de 5 anos.
        Efeitos: grava quem exportou, o período e quantas linhas (a exportação é auditada).
        """
        book = _book(actor)
        start, end = _date(start, "start"), _date(end, "end")
        if end < start or (end - start).days > 5 * 366:
            raise InvalidInput({"end": [gettext("Escolha um período de até 5 anos.")]})
        found = list(
            _in_period(_rows(actor, ServiceOrder).filter(equipment__book=book), start, end).order_by(
                "opened_at", "sysid"
            )
        )
        equipment = {row.pk: row for row in Equipment.objects.filter(pk__in={item.equipment_id for item in found})}
        zone = _zone()
        kinds, statuses, results = (
            dict(ServiceOrder.Kind.choices),
            dict(ServiceOrder.Status.choices),
            dict(ServiceOrder.Result.choices),
        )
        lines = [
            (
                item.code,
                equipment[item.equipment_id].code,
                equipment[item.equipment_id].name,
                kinds[item.kind],
                statuses[item.status],
                timezone.localtime(item.opened_at, zone).date().isoformat(),
                item.performed_on.isoformat() if item.performed_on else "",
                results.get(item.result, ""),
                item.restriction,
                services.reais(item.parts_cost),
                services.reais(item.service_cost),
            )
            for item in found
        ]
        header = (
            gettext("Ordem"),
            gettext("Código do equipamento"),
            gettext("Equipamento"),
            gettext("Tipo"),
            gettext("Situação"),
            gettext("Abertura"),
            gettext("Execução"),
            gettext("Resultado"),
            gettext("Restrição"),
            gettext("Peças"),
            gettext("Serviço"),
        )
        _log_export(actor, book, ExportLog.Kind.ORDERS, start, end, len(lines))
        return ExportFile(
            f"equipamentos-ordens-{start.isoformat()}-{end.isoformat()}.csv",
            services.csv_text(header, lines),
            len(lines),
        )


def _in_period(rows: Any, start: date | None, end: date | None, *, field_name: str = "opened_at") -> Any:
    """Rows whose instant falls between two days of the clinic, both included."""
    from datetime import time, timedelta

    zone = _zone()
    if start is not None:
        rows = rows.filter(**{f"{field_name}__gte": datetime.combine(_date(start, "start"), time.min, tzinfo=zone)})
    if end is not None:
        limit = datetime.combine(_date(end, "end") + timedelta(days=1), time.min, tzinfo=zone)
        rows = rows.filter(**{f"{field_name}__lt": limit})
    return rows


def _log_export(actor: Any, book: EquipmentBook, kind: str, start: date | None, end: date | None, rows: int) -> None:
    ExportLog(
        organization_id=book.organization_id,
        book=book,
        kind=kind,
        period_start=start,
        period_end=end,
        rows=rows,
        author_id=actor.pk,
    ).save()
