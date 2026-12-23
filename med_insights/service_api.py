"""InsightsService: the clinic's management indicators by schedule, professional and period, and the goals.

The contract of the suite: keyword-only methods with ``actor``, frozen DTOs, ``expected_revision``
on changes, ``idempotency_key`` on creations. The managers read the board (``InsightsBoard``);
the agenda indicators come from the facts the schedule's events left here, only for the schedules
the actor reads; the occupancy, the professionals and the schedules come from the schedule's
service, and the money from the finance's reports, both as the actor. Nothing here keeps a
patient. Money is in integer centavos; rates are percentages with one decimal.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

from django.utils.translation import gettext, gettext_lazy

from skeleton.service_api import (
    Conflict,
    Forbidden,
    InvalidInput,
    NotFound,
    ServiceAPI,
    as_uuid,
    request_memo,
    service_method,
)

from .models import AppointmentFact, Goal, InsightsBoard, InsuranceFact

APP_LABEL = "med_insights"
BOARD_TABLE = "med_insights.insightsboard"
INSURANCE_APP = "io.medvita.insurance"
MAX_PERIOD_DAYS = 366
MAX_IMPORT_DAYS = 92
PLAN_DAYS = 62
IMPORT_PAGES = 200
MAX_TARGET = 10**11

# The codes of the schedule's events and of the finance's reports, as their contracts say them.
CANCEL_REASONS = {
    "patient": gettext_lazy("Pedido do paciente"),
    "professional": gettext_lazy("Pedido do profissional"),
    "clinic": gettext_lazy("Pedido da clínica"),
    "rescheduled": gettext_lazy("Remarcada para outra agenda"),
    "other": gettext_lazy("Outro"),
    "": gettext_lazy("Sem motivo informado"),
}
METHODS = {
    "cash": gettext_lazy("Dinheiro"),
    "pix": gettext_lazy("Pix"),
    "debit_card": gettext_lazy("Cartão de débito"),
    "credit_card": gettext_lazy("Cartão de crédito"),
    "bank_transfer": gettext_lazy("Transferência"),
    "other": gettext_lazy("Outro"),
}
TENTH = Decimal("0.1")


# ------------------------------------------------------------------------------------ DTOs


@dataclass(frozen=True, slots=True)
class BoardInfo:
    sysid: UUID
    name: str
    writable: bool
    revision: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ReasonCount:
    code: str
    label: str
    count: int


@dataclass(frozen=True, slots=True)
class ScheduleIndicators:
    """The agenda indicators of one schedule in a period, or of all of them (``schedule_id`` ``None``).

    ``appointments`` are those not cancelled; ``no_show_rate`` is the no-shows over the done and the
    no-shows; ``lead_days`` the mean days between the booking and the start of the appointments
    booked by hour whose booking the events told; ``occupancy`` the planned minutes over the open
    minutes of the schedule's periods by hour, and ``walk_in_taken`` over ``walk_in_capacity`` the
    periods by arrival. ``None`` where there is nothing to divide.
    """

    schedule_id: UUID | None
    schedule_name: str
    professional_id: UUID | None
    professional_name: str
    appointments: int
    completed: int
    no_show: int
    cancelled: int
    no_show_rate: Decimal | None
    lead_days: Decimal | None
    cancellations: tuple[ReasonCount, ...]
    open_minutes: int
    planned_minutes: int
    occupancy: Decimal | None
    walk_in_capacity: int
    walk_in_taken: int


@dataclass(frozen=True, slots=True)
class AgendaReport:
    start: date
    end: date
    rows: tuple[ScheduleIndicators, ...]
    total: ScheduleIndicators
    counting_since: datetime


@dataclass(frozen=True, slots=True)
class AmountRow:
    key: str
    label: str
    amount: int
    count: int


@dataclass(frozen=True, slots=True)
class FinanceReport:
    """The money indicators of a period, from the finance's reports read as the actor (#27).

    ``charged`` and ``charges_issued`` are the charges issued in the period and not cancelled;
    ``average_ticket`` their mean; ``received`` the net received (payments less reversals) broken
    down by method and by professional (the professional of the charge's appointment); ``overdue``
    the open balance of the charges past due on ``as_of``.
    """

    start: date
    end: date
    charged: int
    charges_issued: int
    average_ticket: int | None
    received: int
    reversed: int
    by_method: tuple[AmountRow, ...]
    by_professional: tuple[AmountRow, ...]
    cancelled_total: int
    overdue: int
    overdue_count: int
    as_of: date


@dataclass(frozen=True, slots=True)
class MonthAmount:
    """The net received in a month (its first day); the current one goes until today."""

    month: date
    amount: int


@dataclass(frozen=True, slots=True)
class OperatorIndicators:
    """The guides of one operator (``operator_id`` ``None`` in the total): billed, paid, denied and still open.

    ``denial_rate`` is the share of what was billed that stands denied; ``open`` is what the
    operator has neither paid nor denied yet.
    """

    operator_id: UUID | None
    operator_name: str
    guides: int
    billed: int
    paid: int
    denied: int
    open: int
    denial_rate: Decimal | None


@dataclass(frozen=True, slots=True)
class InsuranceReport:
    start: date
    end: date
    rows: tuple[OperatorIndicators, ...]
    total: OperatorIndicators


@dataclass(frozen=True, slots=True)
class GoalInfo:
    sysid: UUID
    professional_id: UUID
    professional_name: str
    month: date
    metric: str
    target: int
    achieved: int | None
    percent: Decimal | None
    is_active: bool
    revision: int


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


def _queryset(model: type, actor: Any, action: str = "read") -> Any:
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        return authorized_queryset(model, user=actor, action=action)
    except PermissionDenied:
        return model.objects.none()


def _board(actor: Any, *, write: bool = False) -> InsightsBoard:
    """The organization's board: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    if write:
        found = _queryset(InsightsBoard, actor, "update").first()
        if found is not None:
            return found
        if _queryset(InsightsBoard, actor).exists():
            raise Forbidden()
        raise NotFound()
    # A tab reads two periods of the agenda and of the money, and each asks for the board: one read per
    # request (#232). The memo keeps its values, never the model, and ends at the first write.
    names = tuple(item.attname for item in InsightsBoard._meta.concrete_fields)

    def load() -> tuple[str, tuple[Any, ...]]:
        rows = _queryset(InsightsBoard, actor)
        values = rows.values_list(*names).first()
        if values is None:
            raise NotFound()
        return rows.db, tuple(values)

    using, values = request_memo("med_insights.board_row", getattr(actor, "pk", None), load)
    return InsightsBoard.from_db(using, list(names), list(values))


def _writes(actor: Any) -> bool:
    return _queryset(InsightsBoard, actor, "update").exists()


def _board_info(actor: Any, board: InsightsBoard) -> BoardInfo:
    return BoardInfo(board.pk, board.name, _writes(actor), board.revision, board.created_at)


def _zone(actor: Any) -> Any:
    from zoneinfo import ZoneInfo

    from applications.med_patients.service_api import clinic_timezone

    return ZoneInfo(clinic_timezone(actor=actor).name)


def _period(actor: Any, start: object, end: object, limit: int = MAX_PERIOD_DAYS) -> tuple[datetime, datetime]:
    """The local days ``start``..``end`` (both included) as a range of instants in the clinic's zone."""
    for value, name in ((start, "start"), (end, "end")):
        if not isinstance(value, date) or isinstance(value, datetime):
            raise InvalidInput({name: [gettext("Informe uma data.")]})
    if end < start:  # type: ignore[operator]
        raise InvalidInput({"end": [gettext("O fim precisa ser depois do início.")]})
    if (end - start).days >= limit:  # type: ignore[operator]
        raise InvalidInput({"end": [gettext("Consulte no máximo %(days)s dias por vez.") % {"days": limit}]})
    zone = _zone(actor)
    low = datetime.combine(start, time(0), tzinfo=zone)  # type: ignore[arg-type]
    high = datetime.combine(end + timedelta(days=1), time(0), tzinfo=zone)  # type: ignore[operator]
    return low, high


def _rate(part: int, whole: int) -> Decimal | None:
    if whole <= 0:
        return None
    return (Decimal(part) * 100 / Decimal(whole)).quantize(TENTH, rounding=ROUND_HALF_UP)


def _schedules(actor: Any) -> dict[UUID, Any]:
    """The schedules the actor reads, active or not, by ``sysid``."""
    from applications.med_scheduling.service_api import SchedulingService

    try:
        return {item.sysid: item for item in SchedulingService().schedules(actor=actor, active_only=False)}
    except (NotFound, Forbidden):
        return {}


def _professional_names(actor: Any) -> dict[UUID, str]:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        found = SchedulingService().professionals(actor=actor, active_only=False)
    except (NotFound, Forbidden):
        return {}
    return {item.sysid: item.display_name for item in found}


def _plan(actor: Any, schedule_id: UUID, start: date, end: date) -> tuple[int, int, int, int]:
    """Open and planned minutes of the periods by hour, and capacity and taken of those by arrival."""
    from applications.med_scheduling.service_api import SchedulingService

    open_minutes = planned = capacity = taken = 0
    day = start
    while day <= end:
        last = min(end, day + timedelta(days=PLAN_DAYS - 1))
        try:
            periods = SchedulingService().day_plan(actor=actor, schedule_id=schedule_id, start_date=day, end_date=last)
        except (NotFound, Forbidden):
            return 0, 0, 0, 0
        for period in periods:
            if period.mode == "walk_in":
                capacity += period.capacity or 0
                taken += period.taken
            else:
                open_minutes += period.open_minutes
                planned += period.planned_minutes
        day = last + timedelta(days=1)
    return open_minutes, planned, capacity, taken


@dataclass(frozen=True, slots=True)
class _Facts:
    """What the facts of a period add up to, for one schedule or for all of them."""

    appointments: int = 0
    completed: int = 0
    no_show: int = 0
    cancelled: int = 0
    lead: timedelta = timedelta(0)
    booked: int = 0  # The appointments with a time ``lead`` adds up.
    reasons: tuple[tuple[str, int], ...] = ()

    def __add__(self, other: _Facts) -> _Facts:
        reasons = dict(self.reasons)
        for reason, count in other.reasons:
            reasons[reason] = reasons.get(reason, 0) + count
        return _Facts(
            self.appointments + other.appointments,
            self.completed + other.completed,
            self.no_show + other.no_show,
            self.cancelled + other.cancelled,
            self.lead + other.lead,
            self.booked + other.booked,
            tuple(reasons.items()),
        )


def _facts_by_schedule(rows: Any) -> dict[UUID, _Facts]:
    """The facts of each schedule in two queries, whatever the number of schedules (#232)."""
    from django.db.models import Count, F, Q, Sum

    lead = Q(mode="booked", booked_at__isnull=False) & ~Q(status="cancelled")
    reasons: dict[UUID, list[tuple[str, int]]] = {}
    cancelled = rows.filter(status="cancelled").values("schedule_id", "cancel_reason").annotate(count=Count("pk"))
    for item in cancelled.order_by():
        reasons.setdefault(item["schedule_id"], []).append((item["cancel_reason"], item["count"]))
    counts = (
        rows.values("schedule_id")
        .annotate(
            appointments=Count("pk", filter=~Q(status="cancelled")),
            completed=Count("pk", filter=Q(status="completed")),
            no_show=Count("pk", filter=Q(status="no_show")),
            cancelled=Count("pk", filter=Q(status="cancelled")),
            lead=Sum(F("starts_at") - F("booked_at"), filter=lead),
            booked=Count("pk", filter=lead),
        )
        .order_by()
    )
    return {
        item["schedule_id"]: _Facts(
            item["appointments"],
            item["completed"],
            item["no_show"],
            item["cancelled"],
            item["lead"] or timedelta(0),
            item["booked"],
            tuple(reasons.get(item["schedule_id"], ())),
        )
        for item in counts
    }


def _indicators(
    facts: _Facts,
    *,
    schedule_id: UUID | None,
    schedule_name: str,
    professional_id: UUID | None,
    professional_name: str,
    plan: tuple[int, int, int, int],
) -> ScheduleIndicators:
    lead_days = None
    if facts.booked:
        average = Decimal(facts.lead.total_seconds()) / facts.booked
        lead_days = (average / Decimal(86400)).quantize(TENTH, rounding=ROUND_HALF_UP)
    cancellations = tuple(
        ReasonCount(reason, str(CANCEL_REASONS.get(reason, CANCEL_REASONS["other"])), count)
        for reason, count in sorted(facts.reasons, key=lambda item: (-item[1], item[0]))
    )
    open_minutes, planned, capacity, taken = plan
    return ScheduleIndicators(
        schedule_id=schedule_id,
        schedule_name=schedule_name,
        professional_id=professional_id,
        professional_name=professional_name,
        appointments=facts.appointments,
        completed=facts.completed,
        no_show=facts.no_show,
        cancelled=facts.cancelled,
        no_show_rate=_rate(facts.no_show, facts.completed + facts.no_show),
        lead_days=lead_days,
        cancellations=cancellations,
        open_minutes=open_minutes,
        planned_minutes=planned,
        occupancy=_rate(planned, open_minutes),
        walk_in_capacity=capacity,
        walk_in_taken=taken,
    )


def _operator(operator_id: UUID | None, name: str, rows: list[dict[str, Any]]) -> OperatorIndicators:
    billed, paid, denied = (sum(row[key] for row in rows) for key in ("billed", "paid", "denied"))
    return OperatorIndicators(
        operator_id=operator_id,
        operator_name=name,
        guides=len(rows),
        billed=billed,
        paid=paid,
        denied=denied,
        open=sum(max(row["billed"] - row["paid"] - row["denied"], 0) for row in rows),
        denial_rate=_rate(denied, billed),
    )


def _month(value: object, field_name: str = "month") -> date:
    if not isinstance(value, date) or isinstance(value, datetime):
        raise InvalidInput({field_name: [gettext("Informe o mês.")]})
    return value.replace(day=1)


def _month_end(month: date) -> date:
    following = (month + timedelta(days=32)).replace(day=1)
    return following - timedelta(days=1)


# ------------------------------------------------------------------------------------ service


class InsightsService(ServiceAPI):
    """The management indicators of the clinic (#24): agenda, money and goals, by schedule, professional and period."""

    app_label = APP_LABEL

    # ---------------------------------------------------------------- board

    @service_method(read_only=False, since="0.4.0")
    def setup(
        self,
        *,
        actor: Any,
        reader_group_ids: tuple[UUID, ...] = (),
        writer_group_ids: tuple[UUID, ...] = (),
        idempotency_key: str,
    ) -> BoardInfo:
        """Create the organization's indicators: the readers see them, the writers also keep the goals.

        Autorização: a capacidade ``access.manage`` e ``create`` na tabela do quadro.
        Erros: Forbidden; InvalidInput para chave ou grupos inválidos; Conflict("already_set_up") se
        já existe um quadro criado com outra chave.
        Efeitos: cria o quadro, concede leitura aos leitores e leitura e alteração (as metas e a
        importação) aos que alteram. A mesma chave
        devolve o já criado. Os indicadores da agenda contam a partir daqui.
        """
        from skeleton.access.policies import has_table_permission
        from skeleton.service_api.access import AccessService
        from skeleton.tenancy.context import current_context

        _key(idempotency_key)
        grants: dict[UUID, tuple[str, ...]] = {}
        for name, values, actions in (
            ("reader_group_ids", reader_group_ids, ("read",)),
            ("writer_group_ids", writer_group_ids, ("read", "update")),
        ):
            if not isinstance(values, tuple) or len(values) > 20:
                raise InvalidInput({name: [gettext("Informe até 20 grupos.")]})
            for item in values:
                grants[as_uuid(item, field=name)] = actions
        access = AccessService()
        if "access.manage" not in access.capabilities(actor=actor):
            raise Forbidden()
        if not has_table_permission(InsightsBoard, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-insights:board:{organization}:{idempotency_key}")
        existing = InsightsBoard.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up")
            return _board_info(actor, existing)
        board = InsightsBoard(
            sysid=sysid,
            organization_id=organization,
            owner_id=actor.pk,
            visibility="private",
            name=gettext("Indicadores"),
        )
        board.save()
        for group, actions in grants.items():
            for action in actions:
                access.grant_record_access(
                    actor=actor, table_key=BOARD_TABLE, record_id=board.pk, action=action, group_id=group
                )
        return _board_info(actor, board)

    @service_method(read_only=True, since="0.4.0")
    def board(self, *, actor: Any) -> BoardInfo:
        """The organization's indicators, and whether the actor writes them (the goals, the import).

        Autorização: leitura do quadro.
        Erros: NotFound sem quadro legível.
        Efeitos: nenhum.
        """
        return _board_info(actor, _board(actor))

    @service_method(read_only=True, since="0.4.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has its indicators (the setup step).

        Autorização: vínculo ativo do ator; não revela o quadro.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        return InsightsBoard.objects.exists()

    # ---------------------------------------------------------------- agenda (#26, #29)

    @service_method(read_only=True, since="0.4.0")
    def agenda(
        self,
        *,
        actor: Any,
        start: date,
        end: date,
        schedule_id: UUID | None = None,
        professional_id: UUID | None = None,
    ) -> AgendaReport:
        """The agenda indicators of each schedule the actor reads, by the local days of the appointments' start.

        ``schedule_id`` and ``professional_id`` keep one schedule or the schedules of one professional.
        Autorização: leitura do quadro; só as agendas que o ator lê, pelo serviço da agenda.
        Erros: NotFound sem quadro legível, ou para agenda ou profissional fora do que o ator lê;
        InvalidInput para período invertido ou acima de 366 dias.
        Efeitos: nenhum.
        """
        board = _board(actor)
        low, high = _period(actor, start, end)
        schedules = _schedules(actor)
        if schedule_id is not None:
            wanted = as_uuid(schedule_id, field="schedule_id")
            if wanted not in schedules:
                raise NotFound()
            schedules = {wanted: schedules[wanted]}
        if professional_id is not None:
            person = as_uuid(professional_id, field="professional_id")
            schedules = {key: item for key, item in schedules.items() if item.professional_id == person}
            if not schedules:
                raise NotFound()
        names = _professional_names(actor)
        facts = _queryset(AppointmentFact, actor).filter(board=board, starts_at__gte=low, starts_at__lt=high)
        found = _facts_by_schedule(facts.filter(schedule_id__in=tuple(schedules)))
        rows = []
        totals = [0, 0, 0, 0]
        for key, item in sorted(schedules.items(), key=lambda pair: (pair[1].name.casefold(), str(pair[0]))):
            plan = _plan(actor, key, start, end)
            totals = [left + right for left, right in zip(totals, plan, strict=True)]
            rows.append(
                _indicators(
                    found.get(key, _Facts()),
                    schedule_id=key,
                    schedule_name=item.name,
                    professional_id=item.professional_id,
                    professional_name=names.get(item.professional_id, "") if item.professional_id else "",
                    plan=plan,
                )
            )
        total = _indicators(
            sum(found.values(), _Facts()),
            schedule_id=None,
            schedule_name=gettext("Todas as agendas"),
            professional_id=None,
            professional_name="",
            plan=(totals[0], totals[1], totals[2], totals[3]),
        )
        return AgendaReport(start, end, tuple(rows), total, board.created_at)

    @service_method(read_only=False, since="0.4.0")
    def import_history(self, *, actor: Any, start: date, end: date) -> int:
        """Bring the appointments of a past period that no event told here, from the schedule's service.

        A fact already here (from the events or an earlier import) is kept. The imported ones have
        no booking time nor cancellation reason: the events did not tell them.
        Autorização: alteração do quadro; só as agendas que o ator lê.
        Erros: NotFound sem quadro; Forbidden para quem só lê; InvalidInput para período invertido
        ou acima de 92 dias.
        Efeitos: grava um fato por consulta nova; devolve quantos.
        """
        from applications.med_scheduling.service_api import SchedulingService

        board = _board(actor, write=True)
        low, high = _period(actor, start, end, MAX_IMPORT_DAYS)
        made = 0
        scheduling = SchedulingService()
        for schedule in _schedules(actor):
            cursor = None
            for _page in range(IMPORT_PAGES):
                page = scheduling.appointments(
                    actor=actor, schedule_id=schedule, start=low, end=high, cursor=cursor, page_size=100
                )
                known = set(
                    AppointmentFact.objects.filter(appointment_id__in=[item.sysid for item in page.items]).values_list(
                        "appointment_id", flat=True
                    )
                )
                for item in page.items:
                    if item.sysid in known or not low <= item.starts_at < high:
                        continue
                    AppointmentFact(
                        organization_id=board.organization_id,
                        board=board,
                        appointment_id=item.sysid,
                        schedule_id=item.schedule_id,
                        appointment_type_id=item.appointment_type_id,
                        mode=item.mode,
                        modality=item.modality,
                        status=item.status,
                        starts_at=item.starts_at,
                        ends_at=item.ends_at,
                        source=AppointmentFact.Source.HISTORY,
                        last_revision=0,
                    ).save()
                    made += 1
                cursor = page.next_cursor
                if cursor is None:
                    break
        return made

    # ---------------------------------------------------------------- money (#27)

    @service_method(read_only=True, since="0.4.0")
    def finance(self, *, actor: Any, start: date, end: date, professional_id: UUID | None = None) -> FinanceReport:
        """The money indicators of the period, from the finance's reports read as the actor.

        ``professional_id`` keeps only that professional in the breakdown by professional.
        Autorização: leitura do quadro, e do financeiro: cada caixa (e cada agenda, para o profissional).
        Erros: NotFound sem quadro ou para quem não lê caixa nenhum; InvalidInput para período
        invertido ou acima de 366 dias.
        Efeitos: nenhum.
        """
        from applications.med_finance.service_api import FinanceService
        from applications.med_patients.service_api import clinic_today

        _board(actor)
        _period(actor, start, end)
        finance = FinanceService()
        report = finance.receipts_report(actor=actor, start=start, end=end)
        today = clinic_today(actor=actor)
        receivables = finance.receivables(actor=actor, as_of=today)
        overdue = [row for row in receivables.buckets if row.due_to is not None and row.due_to < today]
        by_professional = tuple(
            AmountRow(item.key, item.label, item.amount, item.count) for item in report.by_professional
        )
        if professional_id is not None:
            wanted = str(as_uuid(professional_id, field="professional_id"))
            by_professional = tuple(item for item in by_professional if item.key == wanted)
        return FinanceReport(
            start=start,
            end=end,
            charged=report.charged,
            charges_issued=report.charges_issued,
            average_ticket=report.charged // report.charges_issued if report.charges_issued else None,
            received=report.net,
            reversed=report.reversed,
            by_method=tuple(
                AmountRow(item.method, str(METHODS.get(item.method, item.method)), item.amount, item.count)
                for item in report.by_method
            ),
            by_professional=by_professional,
            cancelled_total=report.cancelled_total,
            overdue=sum(row.amount for row in overdue),
            overdue_count=sum(row.count for row in overdue),
            as_of=today,
        )

    @service_method(read_only=True, since="0.6.0")
    def received_by_month(self, *, actor: Any, until: date, months: int = 6) -> tuple[MonthAmount, ...]:
        """The net received in each of the last ``months`` months, the one of ``until`` last (#232).

        Autorização: leitura do quadro, e do financeiro: cada caixa.
        Erros: NotFound sem quadro ou para quem não lê caixa nenhum; InvalidInput para data inválida
        ou mais de 12 meses.
        Efeitos: nenhum.
        """
        from applications.med_finance.service_api import FinanceService

        from .periods import month_end, month_start

        _board(actor)
        if not isinstance(until, date) or isinstance(until, datetime):
            raise InvalidInput({"until": [gettext("Informe uma data.")]})
        if type(months) is not int or not 1 <= months <= 12:
            raise InvalidInput({"months": [gettext("Consulte de 1 a 12 meses.")]})
        finance = FinanceService()
        firsts = [month_start(until, back) for back in range(months - 1, -1, -1)]
        # One report for all the months; month by month only past the lines one report lists.
        report = finance.receipts_report(actor=actor, start=firsts[0], end=until)
        if report.truncated:
            return tuple(
                MonthAmount(
                    first, finance.receipts_report(actor=actor, start=first, end=min(until, month_end(first))).net
                )
                for first in firsts
            )
        zone, net = _zone(actor), dict.fromkeys(firsts, 0)
        for line in report.lines:
            if line.status == "registered":
                net[line.received_at.astimezone(zone).date().replace(day=1)] += line.amount
        return tuple(MonthAmount(first, net[first]) for first in firsts)

    # ---------------------------------------------------------------- health plans (#28)

    @service_method(read_only=True, since="0.4.0")
    def insurance(self, *, actor: Any, start: date, end: date) -> InsuranceReport | None:
        """Billed against denied per health plan operator, over the guides of the visits of the period.

        From what the events of the Convênios app told of each guide since this app was set up.
        ``None`` while the Convênios app is not active in the organization.
        Autorização: leitura do quadro e de algum caixa do Financeiro, como os outros valores em dinheiro.
        Erros: NotFound sem quadro ou para quem não lê caixa nenhum; InvalidInput para período
        invertido ou acima de 366 dias.
        Efeitos: nenhum.
        """
        from applications.med_finance.service_api import FinanceService
        from skeleton.service_api.applications import ApplicationService

        board = _board(actor)
        _period(actor, start, end)
        if not FinanceService().desks(actor=actor):
            raise NotFound()
        if not ApplicationService().is_enabled(actor=actor, app_id=INSURANCE_APP):
            return None
        found = list(
            _queryset(InsuranceFact, actor)
            .filter(board=board, performed_on__gte=start, performed_on__lte=end)
            .order_by("performed_on", "last_revision", "sysid")
            .values("operator_id", "operator_name", "billed", "paid", "denied")
        )
        operators: dict[UUID, list[dict[str, Any]]] = {}
        for row in found:
            operators.setdefault(row["operator_id"], []).append(row)
        # The name of the newest guide: an operator renamed since keeps one line.
        rows = [_operator(key, items[-1]["operator_name"], items) for key, items in operators.items()]
        rows.sort(key=lambda item: (-item.billed, item.operator_name.casefold()))
        return InsuranceReport(start, end, tuple(rows), _operator(None, gettext("Total"), found))

    # ---------------------------------------------------------------- goals (#30)

    @service_method(read_only=True, since="0.4.0")
    def goals(self, *, actor: Any, month: date, active_only: bool = True) -> tuple[GoalInfo, ...]:
        """The goals of a month with what was achieved: the revenue received by the professional
        (the finance's report, as the actor) or the appointments done in their schedules.

        Autorização: leitura do quadro; ``achieved`` é ``None`` quando o ator não lê o financeiro
        (receita) ou nenhuma agenda do profissional (consultas).
        Erros: NotFound sem quadro legível; InvalidInput para mês inválido.
        Efeitos: nenhum.
        """
        board = _board(actor)
        first = _month(month)
        last = _month_end(first)
        rows = _queryset(Goal, actor).filter(board=board, month=first)
        if active_only:
            rows = rows.filter(is_active=True)
        rows = list(rows.order_by("metric", "sysid"))
        if not rows:
            return ()
        names = _professional_names(actor)
        revenue = self._revenue(actor, first, last) if any(row.metric == "revenue" for row in rows) else {}
        done = self._done(actor, board, first, last) if any(row.metric == "appointments" for row in rows) else {}
        found = []
        for row in rows:
            achieved = (revenue if row.metric == "revenue" else done).get(row.professional_id)
            found.append(
                GoalInfo(
                    sysid=row.pk,
                    professional_id=row.professional_id,
                    professional_name=names.get(row.professional_id, ""),
                    month=row.month,
                    metric=row.metric,
                    target=row.target,
                    achieved=achieved,
                    percent=_rate(achieved, row.target) if achieved is not None else None,
                    is_active=row.is_active,
                    revision=row.revision,
                )
            )
        return tuple(sorted(found, key=lambda item: (item.professional_name.casefold(), item.metric)))

    @staticmethod
    def _revenue(actor: Any, first: date, last: date) -> dict[UUID, int]:
        from applications.med_finance.service_api import FinanceService

        try:
            report = FinanceService().receipts_report(actor=actor, start=first, end=last)
        except (NotFound, Forbidden):
            return {}
        found: dict[UUID, int] = {}
        for item in report.by_professional:
            try:
                found[UUID(item.key)] = item.amount
            except ValueError:
                continue
        # A professional with no payment in the month achieved nothing, as long as the actor reads the finance.
        return _ZeroDefault(found)

    @staticmethod
    def _done(actor: Any, board: InsightsBoard, first: date, last: date) -> dict[UUID, int]:
        low, high = _period(actor, first, last)
        by_professional: dict[UUID, list[UUID]] = {}
        for key, item in _schedules(actor).items():
            if item.professional_id is not None:
                by_professional.setdefault(item.professional_id, []).append(key)
        facts = _queryset(AppointmentFact, actor).filter(
            board=board, status="completed", starts_at__gte=low, starts_at__lt=high
        )
        return {
            person: facts.filter(schedule_id__in=schedules).count() for person, schedules in by_professional.items()
        }

    @service_method(read_only=False, since="0.4.0")
    def add_goal(
        self,
        *,
        actor: Any,
        professional_id: UUID,
        month: date,
        metric: str,
        target: int,
        idempotency_key: str,
    ) -> GoalInfo:
        """A goal of a professional for a month: revenue received in centavos, or appointments done.

        Autorização: alteração do quadro, e leitura do profissional pelo serviço da agenda.
        Erros: NotFound sem quadro ou para profissional ilegível; Forbidden para quem só lê;
        InvalidInput para mês, medida ou alvo inválidos; Conflict("duplicate_goal") se o profissional
        já tem meta dessa medida no mês.
        Efeitos: grava a meta. A mesma chave devolve a já criada.
        """
        from applications.med_scheduling.service_api import SchedulingService
        from skeleton.tenancy.context import current_context

        board = _board(actor, write=True)
        first = _month(month)
        if metric not in Goal.Metric.values:
            raise InvalidInput({"metric": [gettext("Escolha a receita ou as consultas.")]})
        if type(target) is not int or not 0 < target <= MAX_TARGET:
            raise InvalidInput({"target": [gettext("Informe um alvo maior que zero.")]})
        person = as_uuid(professional_id, field="professional_id")
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-insights:goal:{organization}:{actor.pk}:{_key(idempotency_key)}")
        existing = Goal.objects.filter(pk=sysid).first()
        if existing is None:
            try:
                SchedulingService().professional(actor=actor, professional_id=person)
            except Forbidden:
                raise NotFound() from None
            if Goal.objects.filter(professional_id=person, month=first, metric=metric).exists():
                raise Conflict("duplicate_goal", gettext("Este profissional já tem uma meta dessa medida no mês."))
            Goal(
                sysid=sysid,
                organization_id=organization,
                board=board,
                professional_id=person,
                month=first,
                metric=metric,
                target=target,
            ).save()
        return self._goal(actor, sysid)

    @service_method(read_only=False, since="0.4.0")
    def set_goal(self, *, actor: Any, goal_id: UUID, target: int, is_active: bool, expected_revision: int) -> GoalInfo:
        """Change the target of a goal, or take it out (``is_active`` false) or back.

        Autorização: alteração do quadro.
        Erros: NotFound; Forbidden para quem só lê; InvalidInput para alvo inválido;
        Conflict("stale_revision").
        Efeitos: altera a meta.
        """
        board = _board(actor, write=True)
        row = _queryset(Goal, actor).filter(pk=as_uuid(goal_id, field="goal_id"), board=board).first()
        if row is None:
            raise NotFound()
        _check_revision(row, expected_revision)
        if type(target) is not int or not 0 < target <= MAX_TARGET:
            raise InvalidInput({"target": [gettext("Informe um alvo maior que zero.")]})
        if type(is_active) is not bool:
            raise InvalidInput({"is_active": [gettext("Informe se a meta vale.")]})
        row.target, row.is_active = target, is_active
        row.save(update_fields={"target", "is_active"})
        return self._goal(actor, row.pk)

    def _goal(self, actor: Any, sysid: UUID) -> GoalInfo:
        row = Goal.objects.get(pk=sysid)
        found = next(
            (item for item in self.goals(actor=actor, month=row.month, active_only=False) if item.sysid == sysid), None
        )
        if found is None:
            raise NotFound()
        return found


class _ZeroDefault(dict):
    """A mapping in which a professional without payments achieved zero (the actor reads the finance)."""

    def get(self, key: Any, default: Any = None) -> Any:
        return super().get(key, 0)
