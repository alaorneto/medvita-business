"""The bank statement against the ledger (#116): import the OFX, suggest the pairs, the manager confirms.

The statement is of one account of the clinic's ledger (``LedgerService`` of the core's bundled
ledger, the book ``med_finance`` posts to). Who reconciles reads that ledger and changes the online
payments account; a reception that does not read the ledger never sees the bank lines.

- **Import:** the file is read by ``ofx.parse`` and never kept. A line is new unless its ``FITID``
  is already here for the account, or the import has more lines of a fingerprint (day, amount and
  text) than are already here: so a bank that changes the ``FITID`` between exports does not
  duplicate, and two equal Pix of the same day in one file are still two lines. The same file again
  is the same import.
- **Suggestion:** for an open line, the ledger lines of the account with the same amount on the
  right side (money in is a debit of the bank account) within ``WINDOW_DAYS``, the nearest first,
  that no other bank line is paired with. A suggestion never pairs by itself.
- **Decision:** the manager confirms a pair (checked again against the ledger), sets a line aside
  (no pair in the ledger: a bank fee not posted yet, for example), or reopens it.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound, as_utc, as_uuid

from . import ofx
from .models import BankLine, BankStatement, PaymentAccount

WINDOW_DAYS = 3
MAX_SUGGESTIONS = 3
MAX_OPEN = 100
MAX_LEDGER_LINES = 2000
LEDGER_PAGE = 100
MAX_PERIOD_DAYS = 366
MAX_PERIOD_LINES = 5000
BANK_KEY = "med_finance.bank"

REFUSALS = {
    "empty": "O arquivo está vazio.",
    "too_large": "O arquivo passa de 2 MB.",
    "too_many": "O arquivo tem mais de 5.000 lançamentos.",
    "not_ofx": "O arquivo não é um extrato OFX.",
    "no_account": "O extrato não diz de que conta é.",
    "no_transactions": "O extrato não tem lançamentos.",
    "incomplete_transaction": "Há um lançamento sem identificador, data ou valor.",
    "amount": "Há um lançamento com valor ilegível.",
    "date": "Há um lançamento com data ilegível.",
    "currency": "O extrato não está em reais.",
}


@dataclass(frozen=True, slots=True)
class LedgerAccountChoice:
    """An asset account of the ledger a statement can be reconciled with; ``bank`` is the clinic's bank key."""

    sysid: UUID
    code: str
    name: str
    bank: bool


@dataclass(frozen=True, slots=True)
class StatementInfo:
    sysid: UUID
    ledger_account_id: UUID
    account_hint: str
    start: date | None
    end: date | None
    new_lines: int
    repeated_lines: int
    created_at: datetime
    # True when this very file had been imported before: nothing changed.
    again: bool = False


@dataclass(frozen=True, slots=True)
class Suggestion:
    """A ledger line that may be the pair: the entry, its day, number and text, and the days apart."""

    ledger_line_id: UUID
    ledger_entry_id: UUID
    date: date
    number: str
    description: str
    days_apart: int


@dataclass(frozen=True, slots=True)
class BankLineInfo:
    sysid: UUID
    ledger_account_id: UUID
    posted_on: date
    amount: int
    kind: str
    description: str
    status: str
    ledger_line_id: UUID | None
    ledger_entry_id: UUID | None
    decided_at: datetime | None
    revision: int
    suggestions: tuple[Suggestion, ...] = ()


@dataclass(frozen=True, slots=True)
class BankPeriod:
    """The bank lines of a period in one ledger account (#231): how many, how many still open, until when imported."""

    ledger_account_id: UUID
    account_code: str
    account_name: str
    lines: int
    open: int
    imported_until: date | None


@dataclass(frozen=True, slots=True)
class PeriodLine:
    """A bank line for the accountant (#231), without the bank's text, which may name the payer.

    ``entry_number`` and ``entry_date`` are of the ledger entry it was paired with; empty without a pair, or
    when that entry is past the lines of the ledger read at once.
    """

    account_code: str
    account_name: str
    posted_on: date
    amount: int
    status: str
    entry_number: str
    entry_date: date | None


def line_info(row: BankLine, suggestions: tuple[Suggestion, ...] = ()) -> BankLineInfo:
    return BankLineInfo(
        row.pk,
        row.ledger_account_id,
        row.posted_on,
        row.amount,
        row.kind,
        row.description,
        row.status,
        row.ledger_line_id,
        row.ledger_entry_id,
        as_utc(row.decided_at) if row.decided_at else None,
        row.revision,
        suggestions,
    )


def statement_info(row: BankStatement, *, again: bool = False) -> StatementInfo:
    return StatementInfo(
        row.pk,
        row.ledger_account_id,
        row.account_hint,
        row.start,
        row.end,
        row.new_lines,
        row.repeated_lines,
        as_utc(row.created_at),
        again,
    )


# ------------------------------------------------------------------------------------- pairs


def suggest(
    lines: Iterable[Any], ledger: Sequence[Any], *, taken: frozenset[UUID] = frozenset()
) -> dict[UUID, tuple[Suggestion, ...]]:
    """For each bank line (``sysid``, ``posted_on``, ``amount``), the ledger lines that may be its pair.

    ``ledger`` holds the account's statement lines (``line_id``, ``entry_id``, ``date``, ``year``,
    ``number``, ``description``, ``debit``, ``credit``); ``taken`` are the ledger lines already paired.
    """
    found: dict[UUID, tuple[Suggestion, ...]] = {}
    for line in lines:
        side = "debit" if line.amount > 0 else "credit"
        wanted = abs(line.amount)
        near = [
            item
            for item in ledger
            if item.line_id not in taken
            and getattr(item, side) == wanted
            and abs((item.date - line.posted_on).days) <= WINDOW_DAYS
        ]
        near.sort(key=lambda item: (abs((item.date - line.posted_on).days), item.date, item.year, item.number))
        found[line.sysid] = tuple(
            Suggestion(
                item.line_id,
                item.entry_id,
                item.date,
                f"{item.number}/{item.year}",
                item.description,
                abs((item.date - line.posted_on).days),
            )
            for item in near[:MAX_SUGGESTIONS]
        )
    return found


def new_transactions(statement: ofx.Statement, existing: Iterable[tuple[str, str]]) -> tuple[list[Any], int]:
    """The transactions of ``statement`` not yet here, and how many were; ``existing`` is (fitid, fingerprint)."""
    known_ids: set[str] = set()
    known_prints: Counter[str] = Counter()
    for fitid, fingerprint in existing:
        known_ids.add(fitid)
        known_prints[fingerprint] += 1
    fresh: list[Any] = []
    repeated = 0
    seen_prints: Counter[str] = Counter()
    for item in statement.transactions:
        if item.amount == 0:
            continue  # An informative line of the bank: nothing to reconcile.
        fingerprint = item.fingerprint(statement.account_key)
        seen_prints[fingerprint] += 1
        if item.fitid in known_ids or seen_prints[fingerprint] <= known_prints[fingerprint]:
            repeated += 1
            continue
        known_ids.add(item.fitid)
        fresh.append(item)
    return fresh, repeated


# ------------------------------------------------------------------------------------ ledger


def ledger_service() -> Any:
    from skeleton.contrib.ledger.service_api import LedgerService

    return LedgerService()


def ledger_accounts(actor: Any) -> tuple[LedgerAccountChoice, ...]:
    """The active asset accounts (not groups) of the clinic's ledger the actor reads, the bank first."""
    service = ledger_service()
    try:
        keys = service.account_keys(actor=actor)
    except (NotFound, Forbidden):
        return ()  # Who does not read the clinic's ledger reconciles nothing.
    bank = {item.account_id for item in keys if item.code == BANK_KEY and item.account_id}
    found: list[Any] = []
    cursor = None
    for _page in range(20):
        page = service.accounts(actor=actor, cursor=cursor, page_size=100)
        found.extend(item for item in page.items if item.kind == "asset" and not item.is_group and item.is_active)
        cursor = page.next_cursor
        if cursor is None:
            break
    choices = [LedgerAccountChoice(item.sysid, item.code, item.name, item.sysid in bank) for item in found]
    return tuple(sorted(choices, key=lambda item: (not item.bank, item.code)))


def ledger_account(actor: Any, account_id: object) -> LedgerAccountChoice:
    pk = as_uuid(account_id, field="ledger_account_id")
    for choice in ledger_accounts(actor):
        if choice.sysid == pk:
            return choice
    raise NotFound()


def ledger_lines(
    actor: Any, account_id: UUID, start: date, end: date, *, limit: int | None = MAX_LEDGER_LINES
) -> list[Any]:
    """The ledger lines of the account in ``[start, end]``, as the actor reads them; ``limit=None`` reads them all."""
    service = ledger_service()
    found: list[Any] = []
    cursor = None
    while limit is None or len(found) < limit:
        page = service.account_statement(
            actor=actor, account_id=account_id, start=start, end=end, cursor=cursor, page_size=LEDGER_PAGE
        ).page
        found.extend(page.items)
        cursor = page.next_cursor
        if cursor is None:
            break
    return found


# ---------------------------------------------------------------------------------- service


def import_statement(actor: Any, account: PaymentAccount, *, ledger_account_id: object, data: object) -> StatementInfo:
    from skeleton.access.policies import authorized_queryset

    choice = ledger_account(actor, ledger_account_id)
    if not isinstance(data, bytes | bytearray):
        raise InvalidInput({"file": [gettext("Envie o arquivo OFX do extrato.")]})
    try:
        statement = ofx.parse(bytes(data), zone=timezone.get_current_timezone())
    except ofx.InvalidStatement as refused:
        raise InvalidInput({"file": [gettext(REFUSALS.get(refused.code, "O arquivo não é um extrato OFX."))]}) from None
    digest = hashlib.sha256(bytes(data)).hexdigest()
    with transaction.atomic():
        PaymentAccount.objects.select_for_update().filter(pk=account.pk).first()
        before = BankStatement.objects.filter(ledger_account_id=choice.sysid, file_digest=digest).first()
        if before is not None:
            return statement_info(before, again=True)
        rows = authorized_queryset(BankLine, user=actor, action="read").filter(account_key=statement.account_key)
        fresh, repeated = new_transactions(statement, rows.values_list("fitid", "fingerprint"))
        imported = BankStatement(
            organization_id=account.organization_id,
            account=account,
            ledger_account_id=choice.sysid,
            file_digest=digest,
            account_key=statement.account_key,
            account_hint=statement.account_hint,
            start=statement.start,
            end=statement.end,
            new_lines=len(fresh),
            repeated_lines=repeated,
            imported_by=actor.pk,
        )
        imported.save()
        for item in fresh:
            BankLine(
                organization_id=account.organization_id,
                account=account,
                statement=imported,
                ledger_account_id=choice.sysid,
                account_key=statement.account_key,
                fitid=item.fitid,
                fingerprint=item.fingerprint(statement.account_key),
                posted_on=item.posted_on,
                amount=item.amount,
                kind=item.kind,
                description=item.description[:512],
            ).save()
    return statement_info(imported)


def imported_until(actor: Any, account: PaymentAccount, *, ledger_account_id: object) -> date | None:
    """The last day covered by the statements imported for the ledger account, or ``None`` before the first.

    A bank that leaves the period out of the file still dates its lines: the last one counts then.
    """
    return _covered(actor, account, ledger_account(actor, ledger_account_id).sysid)


def _covered(actor: Any, account: PaymentAccount, ledger_account_id: UUID) -> date | None:
    from django.db.models import Max

    from skeleton.access.policies import authorized_queryset

    rows = authorized_queryset(BankStatement, user=actor, action="read").filter(
        account=account, ledger_account_id=ledger_account_id
    )
    covered = rows.aggregate(last=Max("end"))["last"]
    if covered is None and rows.exists():
        lines = authorized_queryset(BankLine, user=actor, action="read").filter(
            account=account, ledger_account_id=ledger_account_id
        )
        covered = lines.aggregate(last=Max("posted_on"))["last"]
    return covered


def open_lines(actor: Any, account: PaymentAccount, *, ledger_account_id: object) -> tuple[BankLineInfo, ...]:
    """The open lines of the ledger account, oldest first (at most ``MAX_OPEN``), each with its suggestions."""
    from skeleton.access.policies import authorized_queryset

    choice = ledger_account(actor, ledger_account_id)
    base = authorized_queryset(BankLine, user=actor, action="read").filter(
        account=account, ledger_account_id=choice.sysid
    )
    rows = list(base.filter(status=BankLine.Status.OPEN).order_by("posted_on", "created_at", "sysid")[:MAX_OPEN])
    if not rows:
        return ()
    window = timedelta(days=WINDOW_DAYS)
    ledger = ledger_lines(actor, choice.sysid, rows[0].posted_on - window, rows[-1].posted_on + window)
    taken = frozenset(base.filter(status=BankLine.Status.MATCHED).values_list("ledger_line_id", flat=True))
    pairs = suggest(rows, ledger, taken=taken)
    return tuple(line_info(row, pairs.get(row.pk, ())) for row in rows)


def decided_lines(actor: Any, account: PaymentAccount, *, ledger_account_id: object) -> tuple[BankLineInfo, ...]:
    """The latest lines the manager paired or set aside, newest decision first (at most 50)."""
    from skeleton.access.policies import authorized_queryset

    choice = ledger_account(actor, ledger_account_id)
    rows = (
        authorized_queryset(BankLine, user=actor, action="read")
        .filter(account=account, ledger_account_id=choice.sysid)
        .exclude(status=BankLine.Status.OPEN)
        .order_by("-decided_at", "sysid")[:50]
    )
    return tuple(line_info(row) for row in rows)


def _period_rows(actor: Any, account: PaymentAccount, start: object, end: object) -> Any:
    from skeleton.access.policies import authorized_queryset

    if type(start) is not date or type(end) is not date or not 0 <= (end - start).days <= MAX_PERIOD_DAYS:
        raise InvalidInput({"start": [gettext("Informe um período válido, de até um ano.")]})
    return authorized_queryset(BankLine, user=actor, action="read").filter(
        account=account, posted_on__gte=start, posted_on__lte=end
    )


def period_accounts(actor: Any, account: PaymentAccount, *, start: object, end: object) -> tuple[BankPeriod, ...]:
    """The lines of the period by ledger account, of the accounts the actor reads in the ledger."""
    from django.db.models import Count, Q

    counted = {
        row["ledger_account_id"]: row
        for row in _period_rows(actor, account, start, end)
        .order_by()
        .values("ledger_account_id")
        .annotate(lines=Count("pk"), open=Count("pk", filter=Q(status=BankLine.Status.OPEN)))
    }
    if not counted:
        return ()
    return tuple(
        BankPeriod(
            choice.sysid,
            choice.code,
            choice.name,
            counted[choice.sysid]["lines"],
            counted[choice.sysid]["open"],
            _covered(actor, account, choice.sysid),
        )
        for choice in ledger_accounts(actor)
        if choice.sysid in counted
    )


def period_lines(actor: Any, account: PaymentAccount, *, start: date, end: date) -> tuple[PeriodLine, ...]:
    """Every line of the period, by account and day; ``InvalidInput`` past ``MAX_PERIOD_LINES``, never a part of it."""
    rows = _period_rows(actor, account, start, end).order_by("posted_on", "created_at", "sysid")
    choices = {choice.sysid: choice for choice in ledger_accounts(actor)}
    found = list(rows.filter(ledger_account_id__in=choices)[: MAX_PERIOD_LINES + 1])
    if len(found) > MAX_PERIOD_LINES:
        raise InvalidInput({"end": [gettext("Há lançamentos demais neste período. Escolha um menor.")]})
    window = timedelta(days=WINDOW_DAYS)
    entries = {
        item.line_id: item
        for account_id in {row.ledger_account_id for row in found if row.status == BankLine.Status.MATCHED}
        for item in ledger_lines(actor, account_id, start - window, end + window, limit=None)
    }
    lines = []
    for row in sorted(found, key=lambda item: choices[item.ledger_account_id].code):
        choice, pair = choices[row.ledger_account_id], entries.get(row.ledger_line_id)
        lines.append(
            PeriodLine(
                choice.code,
                choice.name,
                row.posted_on,
                row.amount,
                row.status,
                f"{pair.number}/{pair.year}" if pair is not None else "",
                pair.date if pair is not None else None,
            )
        )
    return tuple(lines)


def _line(actor: Any, account: PaymentAccount, line_id: object, expected_revision: object) -> BankLine:
    from skeleton.access.policies import authorized_queryset

    row = (
        authorized_queryset(BankLine, user=actor, action="read")
        .select_for_update()
        .filter(pk=as_uuid(line_id, field="line_id"), account=account)
        .first()
    )
    if row is None:
        raise NotFound()
    ledger_account(actor, row.ledger_account_id)  # Who no longer reads the ledger does not decide.
    if type(expected_revision) is not int or expected_revision < 1:
        raise InvalidInput({"expected_revision": [gettext("Informe a revisão inteira do registro.")]})
    if row.revision != expected_revision:
        raise Conflict("stale_revision")
    return row


def confirm(
    actor: Any, account: PaymentAccount, *, line_id: object, ledger_line_id: object, expected_revision: object
) -> BankLineInfo:
    row = _line(actor, account, line_id, expected_revision)
    if row.status != BankLine.Status.OPEN:
        raise Conflict("decided", gettext("Esta linha já foi decidida."))
    wanted = as_uuid(ledger_line_id, field="ledger_line_id")
    window = timedelta(days=WINDOW_DAYS)
    ledger = ledger_lines(actor, row.ledger_account_id, row.posted_on - window, row.posted_on + window)
    taken = frozenset(
        BankLine.objects.filter(status=BankLine.Status.MATCHED, ledger_account_id=row.ledger_account_id).values_list(
            "ledger_line_id", flat=True
        )
    )
    candidates = {item.ledger_line_id: item for item in suggest([row], ledger, taken=taken)[row.pk]}
    pick = candidates.get(wanted)
    if pick is None:
        if wanted in taken:
            raise Conflict("taken", gettext("Este lançamento do livro já tem par."))
        raise InvalidInput({"ledger_line_id": [gettext("Escolha um dos lançamentos sugeridos.")]})
    row.status, row.ledger_line_id, row.ledger_entry_id = (
        BankLine.Status.MATCHED,
        pick.ledger_line_id,
        pick.ledger_entry_id,
    )
    row.decided_by, row.decided_at = actor.pk, timezone.now()
    row.save(update_fields={"status", "ledger_line_id", "ledger_entry_id", "decided_by", "decided_at"})
    return line_info(row)


def set_aside(actor: Any, account: PaymentAccount, *, line_id: object, expected_revision: object) -> BankLineInfo:
    row = _line(actor, account, line_id, expected_revision)
    if row.status != BankLine.Status.OPEN:
        raise Conflict("decided", gettext("Esta linha já foi decidida."))
    row.status, row.decided_by, row.decided_at = BankLine.Status.IGNORED, actor.pk, timezone.now()
    row.save(update_fields={"status", "decided_by", "decided_at"})
    return line_info(row)


def reopen(actor: Any, account: PaymentAccount, *, line_id: object, expected_revision: object) -> BankLineInfo:
    row = _line(actor, account, line_id, expected_revision)
    if row.status == BankLine.Status.OPEN:
        raise Conflict("not_decided", gettext("Esta linha ainda está a conciliar."))
    row.status, row.ledger_line_id, row.ledger_entry_id = BankLine.Status.OPEN, None, None
    row.decided_by, row.decided_at = actor.pk, timezone.now()
    row.save(update_fields={"status", "ledger_line_id", "ledger_entry_id", "decided_by", "decided_at"})
    return line_info(row)
