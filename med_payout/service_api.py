"""PayoutService: the sharing of the revenue and the expenses among the professionals, and its closings.

The contract of the suite: keyword-only methods with ``actor``, frozen DTOs, ``expected_revision``
on changes, ``idempotency_key`` on creations. The managers work on the book (``PayoutBook``); a
professional reads only the statements the closings made for them (``Statement``, owned by the
professional's user). Everything of another app goes through its service: the professional and
the appointment by the schedule's, the charge, the payments, the bills and the supplier by the
finance's. The optional Equipamentos app is only seen through the facts its events left here.
Money is in integer centavos, percentages in basis points (10000 = 100%).
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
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
    request_memo,
    service_method,
)

from . import rules
from .models import (
    Closing,
    CostFact,
    ExpenseRule,
    ExpenseShare,
    GroupMember,
    Member,
    PaymentNotice,
    PayoutBook,
    RevenueRule,
    RevenueShare,
    Settlement,
    ShareGroup,
    Statement,
    UseFact,
)

APP_LABEL = "med_payout"
BOOK_TABLE = "med_payout.payoutbook"
STATEMENT_TABLE = "med_payout.statement"
CLOSING_SEQUENCE = "med_payout.closing"
STATEMENT_TEMPLATE = "io.medvita.payout.demonstrativo"
EQUIPMENT_APP = "io.medvita.equipment"
PAYOUT_CATEGORY = "med_finance.expense_services"
MAX_SHARES = 10
MAX_PERIOD_DAYS = 366
MAX_BILL_PAGES = 10


# ------------------------------------------------------------------------------------ DTOs


@dataclass(frozen=True, slots=True)
class BookInfo:
    sysid: UUID
    name: str
    writable: bool
    revision: int


@dataclass(frozen=True, slots=True)
class MemberInfo:
    sysid: UUID
    professional_id: UUID
    professional_name: str
    supplier_id: UUID
    supplier_name: str
    is_active: bool
    revision: int


@dataclass(frozen=True, slots=True)
class GroupInfo:
    sysid: UUID
    name: str
    member_ids: tuple[UUID, ...]
    is_active: bool
    revision: int


@dataclass(frozen=True, slots=True)
class ShareInput:
    """A beneficiary of a revenue rule: ``percent`` in basis points or ``fixed`` centavos per unit of the item."""

    member_id: UUID
    kind: str
    value: int


@dataclass(frozen=True, slots=True)
class ShareInfo:
    member_id: UUID
    kind: str
    value: int


@dataclass(frozen=True, slots=True)
class RevenueRuleInfo:
    sysid: UUID
    professional_id: UUID
    item_code: str
    equipment_id: UUID | None
    equipment_label: str
    basis: str
    starts_on: date
    ends_on: date | None
    is_active: bool
    shares: tuple[ShareInfo, ...]
    revision: int


@dataclass(frozen=True, slots=True)
class ExpenseRuleInfo:
    sysid: UUID
    group_id: UUID
    category: str
    equipment_id: UUID | None
    equipment_label: str
    method: str
    starts_on: date
    ends_on: date | None
    is_active: bool
    shares: tuple[ShareInfo, ...]
    revision: int


@dataclass(frozen=True, slots=True)
class EquipmentOption:
    """An equipment seen in the facts of the Equipamentos app's events: its ``sysid`` and label."""

    equipment_id: UUID
    label: str


@dataclass(frozen=True, slots=True)
class SettlementInfo:
    sysid: UUID
    member_id: UUID
    professional_id: UUID
    revenue: int
    expense: int
    carried_in: int
    balance: int
    carried_out: int
    payout: int
    lines: tuple[tuple[str, str, str, int], ...]
    bill_id: UUID | None
    error: str
    revision: int


@dataclass(frozen=True, slots=True)
class ClosingInfo:
    sysid: UUID
    code: str
    start: date
    end: date
    revenue_total: int
    expense_total: int
    clinic_revenue: int
    clinic_expense: int
    unread: int
    closed_at: datetime
    closed_by_id: UUID
    sealed: bool
    revision: int


@dataclass(frozen=True, slots=True)
class ClosingDetail:
    closing: ClosingInfo
    settlements: tuple[SettlementInfo, ...]


@dataclass(frozen=True, slots=True)
class PreviewRow:
    """What one member would get if the period were closed now; the same amounts a ``SettlementInfo`` keeps."""

    member_id: UUID
    professional_id: UUID
    revenue: int
    expense: int
    carried_in: int
    balance: int
    payout: int


@dataclass(frozen=True, slots=True)
class ClosingPreview:
    """A period as ``close_period`` would close it now (#232); nothing is written.

    ``digest`` stands for these amounts: given back to ``close_period``, the period is closed only
    if they are still the ones the person saw.
    """

    start: date
    end: date
    rows: tuple[PreviewRow, ...]
    revenue_total: int
    expense_total: int
    clinic_revenue: int
    clinic_expense: int
    unread: int
    bill_count: int
    bill_total: int
    digest: str


@dataclass(frozen=True, slots=True)
class ClosingSummary:
    """A closing in the list (#232): what the professionals got and where their bills stand.

    ``bill_state`` is the worst of them: ``refused`` (one was not created), ``open``, ``paid``,
    ``unknown`` (created, and the actor does not read the accounts payable) or empty with no bill.
    """

    closing: ClosingInfo
    shared: int
    payable: int
    bill_state: str


@dataclass(frozen=True, slots=True)
class OpenPeriodInfo:
    """What the professional has so far in the period not closed yet (#232); it changes until the closing."""

    start: date
    end: date
    revenue: int
    expense: int
    carried_in: int
    balance: int
    lines: tuple[tuple[str, str, str, int], ...]


@dataclass(frozen=True, slots=True)
class StatementInfo:
    sysid: UUID
    code: str
    professional_id: UUID
    start: date
    end: date
    revenue: int
    expense: int
    carried_in: int
    balance: int
    carried_out: int
    payout: int
    lines: tuple[tuple[str, str, str, int], ...]


@dataclass(frozen=True, slots=True)
class SplitLine:
    """Who takes what of a charge by the rules in force today; ``member_id`` ``None`` is the clinic."""

    member_id: UUID | None
    name: str
    amount: int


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


def _zone() -> Any:
    from zoneinfo import ZoneInfo

    from applications.med_patients.service_api import clinic_timezone

    return ZoneInfo(clinic_timezone(actor=_context_actor()).name)


def _today() -> date:
    from applications.med_patients.service_api import clinic_today

    return clinic_today(actor=_context_actor())


def _date(value: object, field_name: str, *, optional: bool = False) -> date | None:
    if value is None and optional:
        return None
    if not isinstance(value, date) or isinstance(value, datetime):
        raise InvalidInput({field_name: [gettext("Informe uma data.")]})
    return value


def _sysid(actor: Any, kind: str, key: str) -> UUID:
    from skeleton.tenancy.context import current_context

    organization = current_context().organization_id
    return uuid.uuid5(uuid.NAMESPACE_URL, f"med-payout:{kind}:{organization}:{actor.pk}:{_key(key)}")


def _queryset(model: type, actor: Any, action: str = "read") -> Any:
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        return authorized_queryset(model, user=actor, action=action)
    except PermissionDenied:
        return model.objects.none()


def _book(actor: Any, *, write: bool = False) -> PayoutBook:
    """The organization's book: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    found = _queryset(PayoutBook, actor, "update" if write else "read").first()
    if found is None and write and _queryset(PayoutBook, actor).exists():
        raise Forbidden()
    if found is None:
        raise NotFound()
    return found


def _writes(actor: Any) -> bool:
    return _queryset(PayoutBook, actor, "update").exists()


def _row(actor: Any, model: type, sysid: object, field_name: str, *, write: bool = False) -> Any:
    book = _book(actor, write=write)
    row = _queryset(model, actor).filter(pk=as_uuid(sysid, field=field_name), book=book).first()
    if row is None:
        raise NotFound()
    return row


def _professional(actor: Any, professional_id: object) -> Any:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        return SchedulingService().professional(
            actor=actor, professional_id=as_uuid(professional_id, field="professional_id")
        )
    except NotFound:
        raise InvalidInput({"professional_id": [gettext("Escolha um profissional do consultório.")]}) from None


def _supplier(actor: Any, supplier_id: object) -> Any:
    from applications.med_finance.service_api import FinanceService

    try:
        found = FinanceService().supplier(actor=actor, supplier_id=as_uuid(supplier_id, field="supplier_id"))
    except NotFound:
        found = None
    if found is None or not found.is_active:
        raise InvalidInput({"supplier_id": [gettext("Ligue o profissional a um fornecedor ativo das contas a pagar.")]})
    return found


def _names(actor: Any) -> dict[UUID, str]:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        return {
            item.sysid: item.display_name for item in SchedulingService().professionals(actor=actor, active_only=False)
        }
    except NotFound:
        return {}


def _window(starts_on: object, ends_on: object) -> tuple[date, date | None]:
    start = _date(starts_on, "starts_on")
    end = _date(ends_on, "ends_on", optional=True)
    if end is not None and end < start:
        raise InvalidInput({"ends_on": [gettext("O fim da vigência fica no início ou depois.")]})
    return start, end  # type: ignore[return-value]


def _equipment(equipment_id: object, label: object) -> tuple[UUID | None, str]:
    if equipment_id is None:
        return None, ""
    value = as_uuid(equipment_id, field="equipment_id")
    fact = (
        UseFact.objects.filter(equipment_id=value).order_by("-used_at").first()
        or CostFact.objects.filter(equipment_id=value).order_by("-created_at").first()
    )
    text = (fact.label if fact else "") or (label if isinstance(label, str) else "")
    return value, text[:160]


def _members_by_id(book: PayoutBook, ids: object, field_name: str) -> list[Member]:
    if not isinstance(ids, tuple) or len(ids) > 50:
        raise InvalidInput({field_name: [gettext("Informe até 50 profissionais.")]})
    wanted = [as_uuid(item, field=field_name) for item in ids]
    if len(set(wanted)) != len(wanted):
        raise InvalidInput({field_name: [gettext("Cada profissional entra uma vez.")]})
    rows = {row.pk: row for row in Member.objects.filter(book=book, pk__in=wanted, is_active=True)}
    if len(rows) != len(wanted):
        raise InvalidInput({field_name: [gettext("Escolha profissionais ativos do repasse.")]})
    return [rows[item] for item in wanted]


def member_info(row: Member, names: dict[UUID, str], suppliers: dict[UUID, str]) -> MemberInfo:
    return MemberInfo(
        row.pk,
        row.professional_id,
        names.get(row.professional_id, ""),
        row.supplier_id,
        suppliers.get(row.supplier_id, ""),
        row.is_active,
        row.revision,
    )


def revenue_rule_info(row: RevenueRule) -> RevenueRuleInfo:
    shares = tuple(ShareInfo(item.member_id, item.kind, item.value) for item in RevenueShare.objects.filter(rule=row))
    return RevenueRuleInfo(
        row.pk,
        row.professional_id,
        row.item_code,
        row.equipment_id,
        row.equipment_label,
        row.basis,
        row.starts_on,
        row.ends_on,
        row.is_active,
        shares,
        row.revision,
    )


def expense_rule_info(row: ExpenseRule) -> ExpenseRuleInfo:
    shares = tuple(ShareInfo(item.member_id, "percent", item.value) for item in ExpenseShare.objects.filter(rule=row))
    return ExpenseRuleInfo(
        row.pk,
        row.group_id,
        row.category,
        row.equipment_id,
        row.equipment_label,
        row.method,
        row.starts_on,
        row.ends_on,
        row.is_active,
        shares,
        row.revision,
    )


def _lines(value: Any) -> tuple[tuple[str, str, str, int], ...]:
    return tuple((str(a), str(b), str(c), int(d)) for a, b, c, d in value)


def settlement_info(row: Settlement) -> SettlementInfo:
    return SettlementInfo(
        row.pk,
        row.member_id,
        row.member.professional_id,
        row.revenue,
        row.expense,
        row.carried_in,
        row.balance,
        row.carried_out,
        max(row.balance, 0),
        _lines(row.lines),
        row.bill_id,
        row.error,
        row.revision,
    )


def closing_info(row: Closing) -> ClosingInfo:
    return ClosingInfo(
        row.pk,
        row.code,
        row.start,
        row.end,
        row.revenue_total,
        row.expense_total,
        row.clinic_revenue,
        row.clinic_expense,
        row.unread,
        as_utc(row.closed_at),
        row.closed_by_id,
        row.is_sealed,
        row.revision,
    )


def statement_info(row: Statement) -> StatementInfo:
    return StatementInfo(
        row.pk,
        row.code,
        row.professional_id,
        row.start,
        row.end,
        row.revenue,
        row.expense,
        row.carried_in,
        row.balance,
        row.carried_out,
        max(row.balance, 0),
        _lines(row.lines),
    )


def _equipment_enabled(actor: Any) -> bool:
    from skeleton.service_api.applications import ApplicationService

    return ApplicationService().is_enabled(actor=actor, app_id=EQUIPMENT_APP)


# ------------------------------------------------------------------------------------ the closing


class _Account:
    """What one member takes in a closing while it is computed."""

    def __init__(self) -> None:
        self.revenue = 0
        self.expense = 0
        self.lines: dict[tuple[str, str], list[Any]] = {}

    def add(self, kind: str, key: str, label: str, amount: int) -> None:
        line = self.lines.setdefault((kind, key), [kind, key, label, 0])
        line[3] += amount


class _Computation:
    def __init__(self, members: list[Member]) -> None:
        self.members = members
        self.accounts = {member.pk: _Account() for member in members}
        self.clinic_revenue = 0
        self.clinic_expense = 0
        self.unread = 0
        self.notices: list[PaymentNotice] = []


def _bounds(start: date, end: date) -> tuple[datetime, datetime]:
    zone = _zone()
    first = datetime(start.year, start.month, start.day, tzinfo=zone)
    last = end + timedelta(days=1)
    return first, datetime(last.year, last.month, last.day, tzinfo=zone)


def _revenue(actor: Any, book: PayoutBook, work: _Computation, end_at: datetime, equipment_on: bool) -> None:
    """Share each payment and reversal not closed yet up to the end, item by item, by the rules in force."""
    from applications.med_finance.service_api import FinanceService

    finance = FinanceService()
    zone = _zone()
    by_professional: dict[UUID, list[rules.Candidate]] = {}
    shares: dict[UUID, list[rules.Share]] = {}
    for rule in RevenueRule.objects.filter(book=book, is_active=True):
        if rule.equipment_id and not equipment_on:
            continue
        by_professional.setdefault(rule.professional_id, []).append(
            rules.Candidate(rule, rule.item_code, rule.equipment_id, rule.starts_on, rule.ends_on)
        )
    for share in RevenueShare.objects.filter(rule__book=book):
        shares.setdefault(share.rule_id, []).append(rules.Share(share.member_id, share.kind, share.value))
    notices = PaymentNotice.objects.filter(book=book, closing__isnull=True, occurred_at__lt=end_at)
    read: dict[UUID, tuple[Any, Any, Any] | None] = {}  # A charge paid in parts is read once.

    def charge_of(charge_id: UUID) -> tuple[Any, Any, Any] | None:
        if charge_id not in read:
            try:
                read[charge_id] = (
                    finance.charge(actor=actor, charge_id=charge_id),
                    finance.charge_appointment(actor=actor, charge_id=charge_id),
                    finance.payments(actor=actor, charge_id=charge_id),
                )
            except NotFound:
                read[charge_id] = None
        return read[charge_id]

    for notice in notices.order_by("occurred_at", "sysid"):
        work.notices.append(notice)
        sign = -1 if notice.kind == PaymentNotice.Kind.REVERSAL else 1
        amount = sign * notice.amount
        found = charge_of(notice.charge_id)
        if found is None:
            work.unread += 1
            work.clinic_revenue += amount
            continue
        detail, appointment, payments = found
        if appointment is not None and not appointment.readable:
            work.unread += 1  # The schedule is not read by who closes: the professional is unknown.
            work.clinic_revenue += amount
            continue
        professional_id = appointment.professional_id if appointment is not None else None
        equipment = []
        if equipment_on and detail.charge.appointment_id is not None:
            equipment = list(
                UseFact.objects.filter(book=book, appointment_id=detail.charge.appointment_id).values_list(
                    "equipment_id", "label"
                )
            )
        labels = dict(equipment)
        fee = next((item.fee for item in payments if item.sysid == notice.payment_id), 0)
        items = [item for item in detail.items if item.total > 0]
        candidates = by_professional.get(professional_id, []) if professional_id else []
        if not items or not candidates:
            work.clinic_revenue += amount
            continue
        weights = [item.total for item in items]
        portions = rules.largest_remainder(amount, weights)
        fees = rules.largest_remainder(fee, weights) if fee else [0] * len(items)
        day = timezone.localtime(notice.occurred_at, zone).date()
        for item, portion, fee_part in zip(items, portions, fees, strict=True):
            rule = rules.choose(candidates, item_code=item.code, equipment_ids=list(labels), day=day)
            if rule is None:
                work.clinic_revenue += portion
                continue
            base = portion - sign * fee_part if rule.basis == RevenueRule.Basis.NET else portion
            rule_shares = shares.get(rule.pk, [])
            parts = rules.share_revenue(
                portion, base=base, item_total=item.total, quantity=item.quantity, shares=rule_shares
            )
            for share, part in zip(rule_shares, parts, strict=True):
                account = work.accounts.get(share.key)
                if account is None or not part:
                    continue
                account.revenue += part
                account.add("revenue", item.code or "-", item.description, part)
                if rule.equipment_id:
                    account.add("equipment", str(rule.equipment_id), rule.equipment_label, part)
            work.clinic_revenue += portion - sum(parts)


def _usage(book: PayoutBook, equipment_id: UUID, start_at: datetime, end_at: datetime) -> dict[UUID, int]:
    usage: dict[UUID, int] = {}
    rows = UseFact.objects.filter(book=book, equipment_id=equipment_id, used_at__gte=start_at, used_at__lt=end_at)
    for professional_id, quantity in rows.values_list("professional_id", "quantity"):
        if professional_id is not None:
            usage[professional_id] = usage.get(professional_id, 0) + quantity
    return usage


def _expenses(actor: Any, book: PayoutBook, work: _Computation, start: date, end: date, equipment_on: bool) -> None:
    """Divide each bill payment of the period by the rule of its category (and equipment), the most specific first."""
    from applications.med_finance.service_api import FinanceService

    finance = FinanceService()
    start_at, end_at = _bounds(start, end)
    by_category: dict[str, list[rules.Candidate]] = {}
    for rule in ExpenseRule.objects.filter(book=book, is_active=True):
        if rule.equipment_id and not equipment_on:
            continue
        by_category.setdefault(rule.category, []).append(
            rules.Candidate(rule, "", rule.equipment_id, rule.starts_on, rule.ends_on)
        )
    if not by_category:
        return
    try:
        report = finance.bill_payments_report(actor=actor, start=start, end=end)
    except NotFound:
        return
    groups: dict[UUID, list[Member]] = {}
    for row in (
        GroupMember.objects.filter(group__book=book, is_active=True)
        .select_related("member")
        .order_by("created_at", "sysid")
    ):
        if row.member.is_active and row.member_id in work.accounts:
            groups.setdefault(row.group_id, []).append(row.member)
    percents: dict[UUID, dict[UUID, int]] = {}
    for share in ExpenseShare.objects.filter(rule__book=book):
        percents.setdefault(share.rule_id, {})[share.member_id] = share.value
    costs = dict(CostFact.objects.filter(book=book).values_list("cost_id", "equipment_id"))
    names = {item.code: item.label for item in finance.expense_categories(actor=actor)}
    labels = dict(CostFact.objects.filter(book=book).values_list("equipment_id", "label"))
    for line in report.lines:
        if line.status == "reversed" or line.category not in by_category:
            continue
        candidates = by_category[line.category]
        equipment_ids: list[UUID] = []
        if line.category == PAYOUT_CATEGORY or any(candidate.equipment_id for candidate in candidates):
            try:
                bill = finance.bill(actor=actor, bill_id=line.bill_id).bill
            except NotFound:
                bill = None
            if bill is not None and bill.origin_app == APP_LABEL:
                continue  # The payout's own bills are never an expense to share.
            if bill is not None and bill.origin_app == "med_equipment":
                try:
                    found = costs.get(UUID(bill.origin_key))
                except ValueError:
                    found = None
                if found is not None:
                    equipment_ids.append(found)
        rule = rules.choose(candidates, item_code="", equipment_ids=equipment_ids, day=line.paid_on)
        members = groups.get(rule.group_id, []) if rule is not None else []
        amount = line.outflow
        if rule is None or amount <= 0:
            continue
        if not members:
            work.clinic_expense += amount
            continue
        if rule.method == ExpenseRule.Method.PERCENT:
            weights = [percents.get(rule.pk, {}).get(member.pk, 0) for member in members]
        elif rule.method == ExpenseRule.Method.REVENUE:
            weights = [max(work.accounts[member.pk].revenue, 0) for member in members]
            if not any(weights):
                weights = [1] * len(members)
        elif rule.method == ExpenseRule.Method.USAGE:
            usage = _usage(book, rule.equipment_id, start_at, end_at)
            weights = [usage.get(member.professional_id, 0) for member in members]
        else:
            weights = [1] * len(members)
        if not any(weights):
            work.clinic_expense += amount
            continue
        parts = rules.largest_remainder(amount, weights)
        for member, part in zip(members, parts, strict=True):
            if not part:
                continue
            account = work.accounts[member.pk]
            account.expense += part
            account.add("expense", line.category, str(names.get(line.category, line.category)), part)
            if rule.equipment_id:
                account.add(
                    "equipment", str(rule.equipment_id), labels.get(rule.equipment_id, rule.equipment_label), -part
                )


def _check_period(book: PayoutBook, start: object, end: object) -> tuple[date, date, Closing | None]:
    """The period to close, checked, and the closing before it."""
    first, last = _date(start, "start"), _date(end, "end")
    if last < first or (last - first).days + 1 > MAX_PERIOD_DAYS:  # type: ignore[operator]
        raise InvalidInput({"end": [gettext("Use um fim igual ou depois do início, em até 366 dias.")]})
    if last >= _today():  # type: ignore[operator]
        raise InvalidInput({"end": [gettext("Feche só períodos que já terminaram.")]})
    previous = Closing.objects.filter(book=book).order_by("-end").first()
    if previous is not None and first <= previous.end:  # type: ignore[operator]
        raise Conflict("period_closed")
    return first, last, previous  # type: ignore[return-value]


@dataclass(slots=True)
class _Result:
    """One member of a period being computed, with the balance the previous closing carried."""

    member: Member
    account: _Account
    carried_in: int

    @property
    def balance(self) -> int:
        return self.account.revenue - self.account.expense + self.carried_in

    @property
    def lines(self) -> list[list[Any]]:
        return sorted(self.account.lines.values(), key=lambda line: (line[0], line[2], line[1]))


def _compute(
    actor: Any, book: PayoutBook, first: date, last: date, previous: Closing | None
) -> tuple[_Computation, list[_Result]]:
    """The whole arithmetic of a period, as the actor reads it: the preview and the closing are this same one."""
    work = _Computation(list(Member.objects.filter(book=book).order_by("created_at", "sysid")))
    equipment_on = _equipment_enabled(actor)
    _, end_at = _bounds(first, last)
    _revenue(actor, book, work, end_at, equipment_on)
    _expenses(actor, book, work, first, last, equipment_on)
    carried: dict[UUID, int] = {}
    if previous is not None:
        carried = dict(Settlement.objects.filter(closing=previous).values_list("member_id", "carried_out"))
    results = []
    for member in work.members:
        result = _Result(member, work.accounts[member.pk], carried.get(member.pk, 0))
        if result.account.revenue or result.account.expense or result.carried_in:
            results.append(result)
    return work, results


def _preview(first: date, last: date, work: _Computation, results: list[_Result]) -> ClosingPreview:
    rows = tuple(
        PreviewRow(
            item.member.pk,
            item.member.professional_id,
            item.account.revenue,
            item.account.expense,
            item.carried_in,
            item.balance,
            max(item.balance, 0),
        )
        for item in results
    )
    parts = [first.isoformat(), last.isoformat(), str(work.clinic_revenue), str(work.clinic_expense), str(work.unread)]
    parts += [f"{row.member_id}:{row.revenue}:{row.expense}:{row.carried_in}" for row in rows]
    parts += [str(notice.pk) for notice in work.notices]
    return ClosingPreview(
        first,
        last,
        rows,
        work.clinic_revenue + sum(row.revenue for row in rows),
        sum(row.expense for row in rows),
        work.clinic_revenue,
        work.clinic_expense,
        work.unread,
        sum(1 for row in rows if row.payout),
        sum(row.payout for row in rows),
        hashlib.sha256("|".join(parts).encode()).hexdigest(),
    )


def _bill_states(actor: Any, rows: list[Settlement]) -> dict[UUID, str]:
    """Where the bill of each settlement stands: ``refused``, ``open``, ``paid``, ``cancelled``, ``unknown`` or empty.

    The finance is asked for the payout's bills still open and for the cancelled ones, never bill by
    bill; a bill in neither list is paid. Who does not read the accounts payable gets ``unknown``.
    """
    from applications.med_finance.service_api import FinanceService

    states: dict[UUID, str] = {}
    billed = {row.bill_id: row.pk for row in rows if row.bill_id is not None}
    for row in rows:
        states[row.pk] = "refused" if row.bill_id is None and row.balance > 0 else ""
    if not billed:
        return states
    finance = FinanceService()
    if not finance.wallets(actor=actor):
        return states | dict.fromkeys(billed.values(), "unknown")
    states |= dict.fromkeys(billed.values(), "paid")
    for state, wanted in (("open", {"outstanding": True}), ("cancelled", {"status": "cancelled"})):
        cursor = None
        for _ in range(MAX_BILL_PAGES):
            page = finance.bills(actor=actor, category=PAYOUT_CATEGORY, cursor=cursor, page_size=100, **wanted)
            for bill in page.items:
                if bill.sysid in billed:
                    states[billed[bill.sysid]] = state
            cursor = page.next_cursor
            if not cursor:
                break
        else:
            # Too many bills of the category to be sure: the ones not found are not said to be paid.
            for pk, found in states.items():
                states[pk] = "unknown" if found == "paid" else found
    return states


def _send_bill(actor: Any, settlement: Settlement, closing: Closing, due_date: date) -> None:
    """Ask the finance app for the bill of a positive balance; a refusal stays on the settlement as a code."""
    from django.db import transaction

    from applications.med_finance.service_api import FinanceService

    try:
        with transaction.atomic():
            bills = FinanceService().create_bill(
                actor=actor,
                supplier_id=settlement.member.supplier_id,
                description=gettext("Repasse %(code)s") % {"code": closing.code},
                category=PAYOUT_CATEGORY,
                amount=settlement.balance,
                due_date=due_date,
                issue_date=closing.end,
                idempotency_key=f"payout:{settlement.pk}",
                origin_app=APP_LABEL,
                origin_key=str(settlement.pk),
            )
    except InvalidInput as error:
        settlement.error = "supplier_inactive" if "supplier_id" in error.errors else "bill_refused"
    except (Forbidden, NotFound):
        settlement.error = "finance_forbidden"
    except Conflict as error:
        settlement.error = f"finance:{error.code}"[:40]
    else:
        settlement.bill_id, settlement.error = bills[0].sysid, ""
    settlement.save(update_fields={"bill_id", "error"})


# ------------------------------------------------------------------------------------ service


class PayoutService(ServiceAPI):
    """The sharing of the revenue and the expenses among the clinic's professionals, closed by period."""

    app_label = APP_LABEL

    # ---------------------------------------------------------------- book

    @service_method(read_only=False, since="0.4.0")
    def setup(self, *, actor: Any, writer_group_ids: tuple[UUID, ...] = (), idempotency_key: str) -> BookInfo:
        """Create the organization's book of the sharing and give it to the managers' groups.

        Autorização: a capacidade ``access.manage`` e ``create`` na tabela do livro.
        Erros: Forbidden; InvalidInput para chave ou grupos inválidos; Conflict("already_set_up") se
        já existe um livro criado com outra chave.
        Efeitos: cria o livro e concede leitura e alteração aos grupos. A mesma chave devolve o já criado.
        """
        from skeleton.access.policies import has_table_permission
        from skeleton.service_api.access import AccessService
        from skeleton.tenancy.context import current_context

        _key(idempotency_key)
        if not isinstance(writer_group_ids, tuple) or len(writer_group_ids) > 20:
            raise InvalidInput({"writer_group_ids": [gettext("Informe até 20 grupos.")]})
        groups = tuple(dict.fromkeys(as_uuid(item, field="writer_group_ids") for item in writer_group_ids))
        access = AccessService()
        if "access.manage" not in access.capabilities(actor=actor):
            raise Forbidden()
        if not has_table_permission(PayoutBook, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-payout:book:{organization}:{idempotency_key}")
        existing = PayoutBook.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up")
            return BookInfo(existing.pk, existing.name, True, existing.revision)
        book = PayoutBook(
            sysid=sysid, organization_id=organization, owner_id=actor.pk, visibility="private", name=gettext("Repasse")
        )
        book.save()
        for group in groups:
            for action in ("read", "update"):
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
        return BookInfo(book.pk, book.name, _writes(actor), book.revision)

    @service_method(read_only=True, since="0.4.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has its book (the setup step).

        Autorização: vínculo ativo do ator; não revela o livro.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        return PayoutBook.objects.exists()

    # ---------------------------------------------------------------- members and groups

    @service_method(read_only=True, since="0.4.0")
    def members(self, *, actor: Any) -> tuple[MemberInfo, ...]:
        """The professionals of the sharing, with the supplier that receives.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        from applications.med_finance.service_api import FinanceService

        book = _book(actor)
        rows = list(_queryset(Member, actor).filter(book=book))
        try:
            suppliers = {
                item.sysid: item.name
                for item in FinanceService().suppliers_by_id(
                    actor=actor, supplier_ids=tuple(dict.fromkeys(row.supplier_id for row in rows))[:50]
                )
            }
        except (NotFound, InvalidInput):
            suppliers = {}
        names = _names(actor)
        return tuple(member_info(row, names, suppliers) for row in rows)

    @service_method(read_only=False, since="0.4.0")
    def add_member(self, *, actor: Any, professional_id: UUID, supplier_id: UUID, idempotency_key: str) -> MemberInfo:
        """Put a professional in the sharing, tied to the supplier of the accounts payable that receives (#55).

        Autorização: alteração no livro; leitura do profissional e do fornecedor.
        Erros: NotFound; Forbidden; InvalidInput para profissional ilegível, fornecedor ilegível ou
        inativo, ou profissional já no repasse.
        Efeitos: grava o membro. A mesma chave devolve o já criado.
        """
        book = _book(actor, write=True)
        sysid = _sysid(actor, "member", idempotency_key)
        existing = Member.objects.filter(pk=sysid).first()
        if existing is not None:
            return member_info(existing, _names(actor), {})
        professional = _professional(actor, professional_id)
        supplier = _supplier(actor, supplier_id)
        if Member.objects.filter(book=book, professional_id=professional.sysid).exists():
            raise InvalidInput({"professional_id": [gettext("O profissional já está no repasse.")]})
        row = Member(
            sysid=sysid,
            organization_id=book.organization_id,
            book=book,
            professional_id=professional.sysid,
            supplier_id=supplier.sysid,
        )
        row.save()
        return member_info(row, {professional.sysid: professional.display_name}, {supplier.sysid: supplier.name})

    @service_method(read_only=False, since="0.4.0")
    def update_member(
        self, *, actor: Any, member_id: UUID, supplier_id: UUID, is_active: bool, expected_revision: int
    ) -> MemberInfo:
        """Change the supplier that receives, or take the professional out of the sharing (``is_active`` false).

        Autorização: alteração no livro; leitura do fornecedor.
        Erros: NotFound; Forbidden; InvalidInput para fornecedor ilegível ou inativo;
        Conflict("stale_revision").
        Efeitos: grava o membro; os fechamentos já feitos não mudam.
        """
        row = _row(actor, Member, member_id, "member_id", write=True)
        _check_revision(row, expected_revision)
        supplier = _supplier(actor, supplier_id)
        row.supplier_id, row.is_active = supplier.sysid, bool(is_active)
        row.save(update_fields={"supplier_id", "is_active"})
        return member_info(row, _names(actor), {supplier.sysid: supplier.name})

    @service_method(read_only=True, since="0.4.0")
    def groups(self, *, actor: Any) -> tuple[GroupInfo, ...]:
        """The groups that divide expenses, with their members.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        book = _book(actor)
        members: dict[UUID, list[UUID]] = {}
        for row in GroupMember.objects.filter(group__book=book, is_active=True).order_by("created_at", "sysid"):
            members.setdefault(row.group_id, []).append(row.member_id)
        return tuple(
            GroupInfo(row.pk, row.name, tuple(members.get(row.pk, ())), row.is_active, row.revision)
            for row in _queryset(ShareGroup, actor).filter(book=book)
        )

    @service_method(read_only=False, since="0.4.0")
    def save_group(
        self,
        *,
        actor: Any,
        name: str,
        member_ids: tuple[UUID, ...],
        group_id: UUID | None = None,
        expected_revision: int | None = None,
        idempotency_key: str | None = None,
    ) -> GroupInfo:
        """Create a group (``idempotency_key``) or change one (``group_id`` and ``expected_revision``).

        The members are set as given, in order: the order decides who takes the centavo of a tie.
        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput para nome, membros inativos ou repetidos, ou grupo sem
        membro; Conflict("stale_revision").
        Efeitos: grava o grupo e os vínculos; quem sai do grupo sai por ``is_active``.
        """
        book = _book(actor, write=True)
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
            raise InvalidInput({"name": [gettext("Informe o nome do grupo (até 120 caracteres).")]})
        wanted = _members_by_id(book, member_ids, "member_ids")
        if not wanted:
            raise InvalidInput({"member_ids": [gettext("Escolha ao menos um profissional.")]})
        if group_id is None:
            sysid = _sysid(actor, "group", idempotency_key or "")
            group = ShareGroup.objects.filter(pk=sysid).first()
            if group is not None:
                current = GroupMember.objects.filter(group=group, is_active=True).order_by("created_at", "sysid")
                return GroupInfo(
                    group.pk,
                    group.name,
                    tuple(current.values_list("member_id", flat=True)),
                    group.is_active,
                    group.revision,
                )
            group = ShareGroup(sysid=sysid, organization_id=book.organization_id, book=book, name=name.strip())
            group.save()
        else:
            group = _row(actor, ShareGroup, group_id, "group_id", write=True)
            _check_revision(group, expected_revision)
            group.name = name.strip()
            group.save(update_fields={"name"})
        links = {row.member_id: row for row in GroupMember.objects.filter(group=group)}
        for member in wanted:
            link = links.get(member.pk)
            if link is None:
                GroupMember(organization_id=book.organization_id, group=group, member=member).save()
            elif not link.is_active:
                link.is_active = True
                link.save(update_fields={"is_active"})
        keep = {member.pk for member in wanted}
        for member_id, link in links.items():
            if member_id not in keep and link.is_active:
                link.is_active = False
                link.save(update_fields={"is_active"})
        group.refresh_from_db()
        return GroupInfo(group.pk, group.name, tuple(member.pk for member in wanted), group.is_active, group.revision)

    # ---------------------------------------------------------------- revenue rules

    @service_method(read_only=True, since="0.4.0")
    def revenue_rules(self, *, actor: Any) -> tuple[RevenueRuleInfo, ...]:
        """The revenue rules, active and ended.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        book = _book(actor)
        return tuple(revenue_rule_info(row) for row in _queryset(RevenueRule, actor).filter(book=book))

    @service_method(read_only=False, since="0.4.0")
    def add_revenue_rule(
        self,
        *,
        actor: Any,
        professional_id: UUID,
        shares: tuple[ShareInput, ...],
        starts_on: date,
        ends_on: date | None = None,
        item_code: str = "",
        equipment_id: UUID | None = None,
        basis: str = "gross",
        idempotency_key: str,
    ) -> RevenueRuleInfo:
        """A rule of how the revenue of a professional's items is shared (#55).

        The rule with the item's code wins over the professional's general rule; with an equipment
        (#159), over the rule without it. Two active rules of the same professional, item and
        equipment never share a day. Percentages add up to at most 100%: the rest is the clinic's.
        Autorização: alteração no livro; leitura do profissional.
        Erros: NotFound; Forbidden; InvalidInput para profissional, beneficiário fora do repasse ou
        repetido, valor, soma acima de 100%, base, código, vigência sobreposta ou invertida.
        Efeitos: grava a regra e os beneficiários. A mesma chave devolve a já criada.
        """
        book = _book(actor, write=True)
        sysid = _sysid(actor, "revenue", idempotency_key)
        existing = RevenueRule.objects.filter(pk=sysid).first()
        if existing is not None:
            return revenue_rule_info(existing)
        professional = _professional(actor, professional_id)
        start, end = _window(starts_on, ends_on)
        if not isinstance(item_code, str) or len(item_code.strip()) > 40:
            raise InvalidInput({"item_code": [gettext("Use um código de até 40 caracteres.")]})
        code = item_code.strip()
        if basis not in RevenueRule.Basis.values:
            raise InvalidInput({"basis": [gettext("Escolha a base do repasse.")]})
        equipment, label = _equipment(equipment_id, "")
        if not isinstance(shares, tuple) or not 1 <= len(shares) <= MAX_SHARES:
            raise InvalidInput({"shares": [gettext("Informe de 1 a 10 beneficiários.")]})
        for share in shares:
            if not isinstance(share, ShareInput) or share.kind not in RevenueShare.Kind.values:
                raise InvalidInput({"shares": [gettext("Informe o beneficiário, o tipo e o valor.")]})
            if (
                type(share.value) is not int
                or share.value < 1
                or (share.kind == "percent" and share.value > rules.FULL)
            ):
                raise InvalidInput({"shares": [gettext("Use um valor positivo; o percentual vai até 100%.")]})
        members = _members_by_id(book, tuple(share.member_id for share in shares), "shares")
        if not rules.check_percentages([share.value for share in shares if share.kind == "percent"], exact=False):
            raise InvalidInput({"shares": [gettext("Os percentuais somam mais de 100%.")]})
        same = RevenueRule.objects.filter(
            book=book, is_active=True, professional_id=professional.sysid, item_code=code, equipment_id=equipment
        )
        if any(rules.overlaps(start, end, row.starts_on, row.ends_on) for row in same):
            raise InvalidInput({"starts_on": [gettext("Já existe uma regra igual nesta vigência.")]})
        rule = RevenueRule(
            sysid=sysid,
            organization_id=book.organization_id,
            book=book,
            professional_id=professional.sysid,
            item_code=code,
            equipment_id=equipment,
            equipment_label=label,
            basis=basis,
            starts_on=start,
            ends_on=end,
        )
        rule.save()
        for share, member in zip(shares, members, strict=True):
            RevenueShare(
                organization_id=book.organization_id, rule=rule, member=member, kind=share.kind, value=share.value
            ).save()
        return revenue_rule_info(rule)

    @service_method(read_only=False, since="0.4.0")
    def end_rule(self, *, actor: Any, rule_id: UUID, ends_on: date | None, expected_revision: int) -> Any:
        """End a revenue or expense rule on a day (or take it out with ``ends_on`` ``None``).

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput para fim antes do início; Conflict("stale_revision").
        Efeitos: grava o fim da vigência; sem data, a regra sai (``is_active`` falso) e não volta.
        """
        book = _book(actor, write=True)
        value = as_uuid(rule_id, field="rule_id")
        row = (
            RevenueRule.objects.filter(book=book, pk=value).first()
            or ExpenseRule.objects.filter(book=book, pk=value).first()
        )
        if row is None:
            raise NotFound()
        _check_revision(row, expected_revision)
        if ends_on is None:
            row.is_active = False
            row.save(update_fields={"is_active"})
        else:
            end = _date(ends_on, "ends_on")
            if end < row.starts_on:
                raise InvalidInput({"ends_on": [gettext("O fim da vigência fica no início ou depois.")]})
            row.ends_on = end
            row.save(update_fields={"ends_on"})
        return revenue_rule_info(row) if isinstance(row, RevenueRule) else expense_rule_info(row)

    # ---------------------------------------------------------------- expense rules

    @service_method(read_only=True, since="0.4.0")
    def expense_rules(self, *, actor: Any) -> tuple[ExpenseRuleInfo, ...]:
        """The expense rules, active and ended.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        book = _book(actor)
        return tuple(expense_rule_info(row) for row in _queryset(ExpenseRule, actor).filter(book=book))

    @service_method(read_only=False, since="0.4.0")
    def add_expense_rule(
        self,
        *,
        actor: Any,
        group_id: UUID,
        category: str,
        method: str,
        starts_on: date,
        ends_on: date | None = None,
        equipment_id: UUID | None = None,
        shares: tuple[tuple[UUID, int], ...] = (),
        idempotency_key: str,
    ) -> ExpenseRuleInfo:
        """A rule of how an expense category, and optionally an equipment, is divided among a group (#158).

        By percentage (the members' basis points add up to exactly 100%), in equal parts, in the
        proportion of each one's shared revenue in the period, or (with an equipment, #159) of each
        one's use of it. The rule with the equipment wins over the category's.
        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput para grupo, categoria inexistente, forma, uso sem
        equipamento, percentuais que não somam 100% ou de quem não é do grupo, vigência sobreposta
        ou invertida.
        Efeitos: grava a regra. A mesma chave devolve a já criada.
        """
        from applications.med_finance.service_api import FinanceService

        book = _book(actor, write=True)
        sysid = _sysid(actor, "expense", idempotency_key)
        existing = ExpenseRule.objects.filter(pk=sysid).first()
        if existing is not None:
            return expense_rule_info(existing)
        group = _row(actor, ShareGroup, group_id, "group_id")
        if category not in {item.code for item in FinanceService().expense_categories(actor=actor)}:
            raise InvalidInput({"category": [gettext("Escolha uma categoria de despesa.")]})
        if method not in ExpenseRule.Method.values:
            raise InvalidInput({"method": [gettext("Escolha a forma do rateio.")]})
        start, end = _window(starts_on, ends_on)
        equipment, label = _equipment(equipment_id, "")
        if method == ExpenseRule.Method.USAGE and equipment is None:
            raise InvalidInput({"equipment_id": [gettext("O rateio pelo uso pede o equipamento.")]})
        values: list[tuple[UUID, int]] = []
        if method == ExpenseRule.Method.PERCENT:
            if not isinstance(shares, tuple) or not shares:
                raise InvalidInput({"shares": [gettext("Informe o percentual de cada profissional.")]})
            in_group = set(GroupMember.objects.filter(group=group, is_active=True).values_list("member_id", flat=True))
            for item in shares:
                if not isinstance(item, tuple) or len(item) != 2 or type(item[1]) is not int or item[1] < 0:
                    raise InvalidInput({"shares": [gettext("Informe o percentual de cada profissional.")]})
                member = as_uuid(item[0], field="shares")
                if member not in in_group:
                    raise InvalidInput({"shares": [gettext("Os percentuais são dos profissionais do grupo.")]})
                values.append((member, item[1]))
            if len({member for member, _ in values}) != len(values) or not rules.check_percentages(
                [value for _, value in values], exact=True
            ):
                raise InvalidInput({"shares": [gettext("Os percentuais somam exatamente 100%.")]})
        same = ExpenseRule.objects.filter(book=book, is_active=True, category=category, equipment_id=equipment)
        if any(rules.overlaps(start, end, row.starts_on, row.ends_on) for row in same):
            raise InvalidInput({"starts_on": [gettext("Já existe uma regra desta categoria nesta vigência.")]})
        rule = ExpenseRule(
            sysid=sysid,
            organization_id=book.organization_id,
            book=book,
            group=group,
            category=category,
            equipment_id=equipment,
            equipment_label=label,
            method=method,
            starts_on=start,
            ends_on=end,
        )
        rule.save()
        for member, value in values:
            ExpenseShare(organization_id=book.organization_id, rule=rule, member_id=member, value=value).save()
        return expense_rule_info(rule)

    @service_method(read_only=True, since="0.4.0")
    def equipment_options(self, *, actor: Any) -> tuple[EquipmentOption, ...]:
        """The equipment the Equipamentos app's events told about; none while that app is off (#159).

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        book = _book(actor)
        if not _equipment_enabled(actor):
            return ()
        labels: dict[UUID, str] = {}
        for equipment_id, label in CostFact.objects.filter(book=book).values_list("equipment_id", "label"):
            labels[equipment_id] = label
        for equipment_id, label in (
            UseFact.objects.filter(book=book).order_by("used_at").values_list("equipment_id", "label")
        ):
            labels[equipment_id] = label
        return tuple(
            sorted((EquipmentOption(key, value) for key, value in labels.items()), key=lambda item: item.label)
        )

    @service_method(read_only=True, since="0.4.0")
    def equipment_enabled(self, *, actor: Any) -> bool:
        """Whether the Equipamentos app is on: the equipment dimension shows only then.

        Autorização: vínculo ativo do ator.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        return _equipment_enabled(actor)

    # ---------------------------------------------------------------- closings

    @service_method(read_only=True, since="0.6.0")
    def preview_period(self, *, actor: Any, start: date, end: date) -> ClosingPreview:
        """What closing a period would share, carry and bill now, without writing anything (#232).

        The amounts are the ones ``close_period`` would keep, the balance carried from the previous
        closing included; ``digest`` ties the confirmation to them.
        Autorização: alteração no livro; leitura dos caixas, das carteiras e das agendas, como em
        ``close_period``.
        Erros: NotFound; Forbidden; InvalidInput para datas, período acima de 366 dias ou fim no
        futuro; Conflict("period_closed") para período já fechado.
        Efeitos: nenhum.
        """
        book = _book(actor, write=True)
        first, last, previous = _check_period(book, start, end)
        work, results = _compute(actor, book, first, last, previous)
        return _preview(first, last, work, results)

    @service_method(read_only=False, since="0.4.0")
    def close_period(
        self,
        *,
        actor: Any,
        start: date,
        end: date,
        due_date: date,
        idempotency_key: str,
        expected_digest: str | None = None,
    ) -> ClosingDetail:
        """Close a period: share its revenue and expenses, carry the balances and bill the positive ones (#56, #57).

        The revenue is every payment and reversal not closed yet up to the end (a reversal after a
        closing is an adjustment of the next one); the expenses are the bill payments of the
        period by the day paid. Each member's balance is the shared revenue less the expenses that
        fall to them plus the negative balance carried from the previous closing; a positive balance
        becomes a bill to pay to the member's supplier, a negative one is carried to the next
        closing without a bill. The closing is sealed; each professional with a user gets the
        statement. ``expected_digest`` (#232) is the one of the ``preview_period`` the person saw.
        A balance written off in the finance was not received: it is no payment and is never shared.
        Autorização: alteração no livro; leitura dos caixas, das carteiras e das agendas (a conta
        cujo caixa ou agenda o ator não lê fica com a clínica e é contada em ``unread``); a conta a
        pagar, alteração na carteira do fornecedor.
        Erros: NotFound; Forbidden; InvalidInput para datas, período acima de 366 dias, fim no
        futuro ou início antes do fim do último fechamento; Conflict("period_closed") para período
        já fechado; Conflict("preview_changed") quando os valores não são mais os da conferência.
        Efeitos: grava o fechamento selado, um acerto por membro, o demonstrativo de cada um e as
        contas a pagar. A mesma chave devolve o já feito.
        """
        from skeleton.service_api.records import RecordSealService
        from skeleton.service_api.sequences import SequenceService

        book = _book(actor, write=True)
        sysid = _sysid(actor, "closing", idempotency_key)
        # One closing at a time: a second click waits here and finds the first one done.
        PayoutBook.objects.select_for_update().get(pk=book.pk)
        existing = Closing.objects.filter(pk=sysid).first()
        if existing is not None:
            return self.closing(actor=actor, closing_id=existing.pk)
        due = _date(due_date, "due_date")
        first, last, previous = _check_period(book, start, end)
        work, results = _compute(actor, book, first, last, previous)
        preview = _preview(first, last, work, results)
        if expected_digest is not None and expected_digest != preview.digest:
            raise Conflict("preview_changed")
        closing = Closing(
            sysid=sysid,
            organization_id=book.organization_id,
            book=book,
            code=SequenceService().next_number(actor=actor, key=CLOSING_SEQUENCE).formatted,
            start=first,
            end=last,
            revenue_total=preview.revenue_total,
            expense_total=preview.expense_total,
            clinic_revenue=work.clinic_revenue,
            clinic_expense=work.clinic_expense,
            unread=work.unread,
            closed_at=timezone.now(),
            closed_by_id=actor.pk,
        )
        settlements = [
            Settlement(
                organization_id=book.organization_id,
                closing=closing,
                member=item.member,
                revenue=item.account.revenue,
                expense=item.account.expense,
                carried_in=item.carried_in,
                balance=item.balance,
                carried_out=min(item.balance, 0),
                lines=item.lines,
            )
            for item in results
        ]
        closing.save()
        for notice in work.notices:
            notice.closing = closing
            notice.save(update_fields={"closing"})
        users = _users(actor, [row.member.professional_id for row in settlements])
        for row in settlements:
            row.save()
            user = users.get(row.member.professional_id)
            if user is not None:
                Statement(
                    organization_id=book.organization_id,
                    owner_id=user,
                    visibility="private",
                    settlement=row,
                    professional_id=row.member.professional_id,
                    code=closing.code,
                    start=first,
                    end=last,
                    revenue=row.revenue,
                    expense=row.expense,
                    carried_in=row.carried_in,
                    balance=row.balance,
                    carried_out=row.carried_out,
                    lines=row.lines,
                ).save()
        RecordSealService().seal(
            actor=actor, table_key="med_payout.closing", record_id=closing.pk, expected_revision=closing.revision
        )
        for row in settlements:
            if row.balance > 0:
                _send_bill(actor, row, closing, due)
        return self.closing(actor=actor, closing_id=closing.pk)

    @service_method(read_only=True, since="0.4.0")
    def closings(self, *, actor: Any) -> tuple[ClosingInfo, ...]:
        """The closings of the book, the latest first.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        book = _book(actor)
        return tuple(closing_info(row) for row in _queryset(Closing, actor).filter(book=book)[:200])

    @service_method(read_only=True, since="0.6.0")
    def closing_summaries(self, *, actor: Any) -> tuple[ClosingSummary, ...]:
        """The closings, the latest first, with what the professionals got and where their bills stand (#232).

        Autorização: leitura do livro; a situação das contas, a leitura das contas a pagar.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        book = _book(actor)
        closings = list(_queryset(Closing, actor).filter(book=book)[:200])
        rows: dict[UUID, list[Settlement]] = {}
        settlements = list(Settlement.objects.filter(closing__in=closings))
        for row in settlements:
            rows.setdefault(row.closing_id, []).append(row)
        states = _bill_states(actor, settlements)
        summaries = []
        for closing in closings:
            mine = rows.get(closing.pk, [])
            found = {states[row.pk] for row in mine}
            worst = next((state for state in ("refused", "open", "unknown", "paid", "cancelled") if state in found), "")
            summaries.append(
                ClosingSummary(
                    closing_info(closing),
                    sum(row.revenue for row in mine),
                    sum(max(row.balance, 0) for row in mine),
                    worst,
                )
            )
        return tuple(summaries)

    @service_method(read_only=True, since="0.6.0")
    def bill_states(self, *, actor: Any, closing_id: UUID) -> tuple[tuple[UUID, str], ...]:
        """Where the bill of each settlement of a closing stands, by the settlement's ``sysid`` (#232).

        ``paid``, ``open``, ``cancelled``, ``refused`` (it was not created; ``retry_bill`` asks again),
        ``unknown`` (created, and the actor does not read the accounts payable) or empty without a
        positive balance.
        Autorização: leitura do livro; a situação da conta, a leitura das contas a pagar.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        row = _row(actor, Closing, closing_id, "closing_id")
        return tuple(_bill_states(actor, list(Settlement.objects.filter(closing=row))).items())

    @service_method(read_only=True, since="0.4.0")
    def closing(self, *, actor: Any, closing_id: UUID) -> ClosingDetail:
        """A closing with each member's settlement.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        row = _row(actor, Closing, closing_id, "closing_id")
        settlements = Settlement.objects.filter(closing=row).select_related("member")
        return ClosingDetail(closing_info(row), tuple(settlement_info(item) for item in settlements))

    @service_method(read_only=True, since="0.4.0")
    def pending(self, *, actor: Any) -> int:
        """How many payments and reversals wait for a closing.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        book = _book(actor)
        return PaymentNotice.objects.filter(book=book, closing__isnull=True).count()

    @service_method(read_only=False, since="0.4.0")
    def retry_bill(self, *, actor: Any, settlement_id: UUID, due_date: date, expected_revision: int) -> SettlementInfo:
        """Ask the finance app again for the bill of a positive balance it refused.

        Autorização: alteração no livro; alteração na carteira do fornecedor.
        Erros: NotFound; Forbidden; InvalidInput para vencimento; Conflict("already_billed") com a
        conta já criada ou saldo que não é positivo; Conflict("stale_revision").
        Efeitos: cria a conta ou grava o novo erro.
        """
        book = _book(actor, write=True)
        row = (
            _queryset(Settlement, actor)
            .filter(pk=as_uuid(settlement_id, field="settlement_id"), closing__book=book)
            .select_related("member", "closing")
            .first()
        )
        if row is None:
            raise NotFound()
        _check_revision(row, expected_revision)
        if row.bill_id is not None or row.balance <= 0:
            raise Conflict("already_billed")
        _send_bill(actor, row, row.closing, _date(due_date, "due_date"))
        row.refresh_from_db()
        return settlement_info(row)

    # ---------------------------------------------------------------- statements

    @service_method(read_only=True, since="0.4.0")
    def my_statements(self, *, actor: Any) -> tuple[StatementInfo, ...]:
        """The statements of the actor's own closings, the latest first (#58).

        Autorização: dono do demonstrativo; nunca o de outro profissional.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        rows = _queryset(Statement, actor).filter(owner_id=actor.pk)
        return tuple(statement_info(row) for row in rows[:200])

    @service_method(read_only=True, since="0.6.0")
    def refused_bills(self, *, actor: Any) -> tuple[UUID, ...]:
        """The closing of each bill the finance refused and nobody asked for again, the latest first (#232).

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        book = _book(actor)
        rows = Settlement.objects.filter(closing__book=book, bill__isnull=True, balance__gt=0)
        return tuple(rows.order_by("-closing__start").values_list("closing_id", flat=True)[:50])

    @service_method(read_only=True, since="0.6.0")
    def takes_part(self, *, actor: Any) -> bool:
        """Whether the actor is a professional of the sharing or has a statement: who "Meu repasse" is for (#232).

        Autorização: vínculo ativo do ator; só diz do próprio ator.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        from applications.med_scheduling.service_api import SchedulingService

        def load() -> bool:
            if _queryset(Statement, actor).filter(owner_id=actor.pk).exists():
                return True
            professional = SchedulingService().my_professional(actor=actor)
            return (
                professional is not None
                and Member.objects.filter(professional_id=professional.sysid, is_active=True).exists()
            )

        return request_memo("med_payout.takes_part", actor.pk, load)

    @service_method(read_only=True, since="0.6.0")
    def my_open_period(self, *, actor: Any) -> OpenPeriodInfo | None:
        """What the actor's own professional has so far in the period not closed yet, up to today (#232).

        Only the actor's own amounts: never another professional's, a rule or a total of the clinic.
        ``None`` when it cannot be said right: the actor is not a professional of the sharing, or does
        not read every payment, appointment and paid bill it depends on. A partial amount would be a
        wrong one, so it is never given.
        Autorização: o próprio profissional do ator; leitura dos caixas, das carteiras e das agendas
        de que o valor depende.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        from applications.med_finance.service_api import FinanceService
        from applications.med_scheduling.service_api import SchedulingService

        professional = SchedulingService().my_professional(actor=actor)
        if professional is None:
            return None
        member = (
            Member.objects.filter(professional_id=professional.sysid, is_active=True).select_related("book").first()
        )
        if member is None or not FinanceService().finance_use(actor=actor).reads_desk:
            return None
        book, today = member.book, _today()
        if ExpenseRule.objects.filter(book=book, is_active=True).exists() and not FinanceService().wallets(actor=actor):
            return None
        previous = Closing.objects.filter(book=book).order_by("-end").first()
        first = previous.end + timedelta(days=1) if previous is not None else today.replace(day=1)
        if first > today or (today - first).days + 1 > MAX_PERIOD_DAYS:
            return None
        work, results = _compute(actor, book, first, today, previous)
        if work.unread:
            return None
        mine = next((item for item in results if item.member.pk == member.pk), None)
        if mine is None:
            mine = _Result(member, _Account(), 0)
        return OpenPeriodInfo(
            first,
            today,
            mine.account.revenue,
            mine.account.expense,
            mine.carried_in,
            mine.balance,
            _lines(mine.lines),
        )

    @service_method(read_only=True, since="0.4.0")
    def statement(self, *, actor: Any, statement_id: UUID) -> StatementInfo:
        """One statement of the actor.

        Autorização: dono do demonstrativo.
        Erros: NotFound para demonstrativo de outro, inexistente ou de outra organização.
        Efeitos: nenhum.
        """
        row = (
            _queryset(Statement, actor)
            .filter(pk=as_uuid(statement_id, field="statement_id"), owner_id=actor.pk)
            .first()
        )
        if row is None:
            raise NotFound()
        return statement_info(row)

    @service_method(read_only=False, since="0.4.0")
    def statement_pdf(self, *, actor: Any, statement_id: UUID) -> Any:
        """Ask the core for the PDF of a statement of the actor; the same statement keeps one (#58).

        Autorização: dono do demonstrativo.
        Erros: NotFound.
        Efeitos: enfileira a geração do documento no núcleo; devolve o ``DocumentInfo``.
        """
        from skeleton.service_api.documents import DocumentService

        from .services import statement_markdown

        info = self.statement(actor=actor, statement_id=statement_id)
        documents = DocumentService()
        existing = documents.list_for_record(actor=actor, table_key=STATEMENT_TABLE, record_id=info.sysid).items
        if existing:
            return existing[0]
        names = _names(actor)
        return documents.issue(
            actor=actor,
            table_key=STATEMENT_TABLE,
            record_id=info.sysid,
            template=STATEMENT_TEMPLATE,
            title=gettext("Demonstrativo de repasse"),
            body_markdown=statement_markdown(info, names.get(info.professional_id, ""), _equipment_enabled(actor)),
            number=info.code,
            idempotency_key=f"statement-{info.sysid}",
        )

    # ---------------------------------------------------------------- the charge's panel

    @service_method(read_only=True, since="0.4.0")
    def charge_split(self, *, actor: Any, charge_id: UUID) -> tuple[SplitLine, ...]:
        """How a charge's total would be shared by the rules in force today (#59).

        Autorização: alteração no livro (a capacidade do repasse) e leitura do caixa da conta.
        Erros: NotFound para quem não altera o livro ou não lê a conta.
        Efeitos: nenhum.
        """
        from applications.med_finance.service_api import FinanceService

        if not _writes(actor):
            raise NotFound()
        book = _book(actor)
        finance = FinanceService()
        detail = finance.charge(actor=actor, charge_id=charge_id)
        appointment = finance.charge_appointment(actor=actor, charge_id=charge_id)
        professional_id = appointment.professional_id if appointment is not None and appointment.readable else None
        today = _today()
        equipment_on = _equipment_enabled(actor)
        candidates = [
            rules.Candidate(rule, rule.item_code, rule.equipment_id, rule.starts_on, rule.ends_on)
            for rule in RevenueRule.objects.filter(book=book, is_active=True, professional_id=professional_id)
            if equipment_on or not rule.equipment_id
        ]
        used = []
        if equipment_on and detail.charge.appointment_id is not None:
            used = list(
                UseFact.objects.filter(book=book, appointment_id=detail.charge.appointment_id).values_list(
                    "equipment_id", flat=True
                )
            )
        taken: dict[UUID, int] = {}
        clinic = 0
        for item in detail.items:
            rule = rules.choose(candidates, item_code=item.code, equipment_ids=used, day=today) if candidates else None
            if rule is None:
                clinic += item.total
                continue
            shares = [rules.Share(row.member_id, row.kind, row.value) for row in RevenueShare.objects.filter(rule=rule)]
            parts = rules.share_revenue(
                item.total, base=item.total, item_total=item.total, quantity=item.quantity, shares=shares
            )
            for share, part in zip(shares, parts, strict=True):
                taken[share.key] = taken.get(share.key, 0) + part
            clinic += item.total - sum(parts)
        names = _names(actor)
        members = {row.pk: row.professional_id for row in Member.objects.filter(book=book, pk__in=list(taken))}
        lines = [SplitLine(key, names.get(members.get(key), ""), value) for key, value in taken.items() if value]
        if not lines:
            return ()
        return (*lines, SplitLine(None, gettext("Clínica"), clinic))


def _users(actor: Any, professional_ids: list[UUID]) -> dict[UUID, UUID]:
    """The user of each professional, for the owner of the statement; one without a user gets none."""
    from applications.med_scheduling.service_api import SchedulingService

    found: dict[UUID, UUID] = {}
    try:
        for item in SchedulingService().professionals(actor=actor, active_only=False):
            if item.sysid in professional_ids and item.user_id is not None:
                found[item.sysid] = item.user_id
    except NotFound:
        return {}
    return found
