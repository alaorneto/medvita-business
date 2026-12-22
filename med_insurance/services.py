"""The rules of the Convênios app that need no database: documents, matching and the assembly of a guide.

Kept apart from the service so they are tested alone (#106, #107): the CNPJ and the ANS
registration of an operator, which operator and price table a health plan card goes to, and what
an issued guide carries. The service reads the rows and the services of Medvita Core and hands
them here as plain values.
"""

from __future__ import annotations

import csv
import io
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

# The TUSS procedures billed on a "Guia de consulta" (ADR 2): the elective consultation in the office
# and at home. Every other procedure (an exam, a therapy, a minor procedure, the consultation at an
# emergency room) goes on a "Guia SP/SADT".
CONSULTATION_CODES = frozenset({"10101012", "10101020"})

# ``numeroCarteira`` of the TISS 04.03.00 holds up to 20 characters.
CARD_NUMBER_MAX = 20
# ``conselhoProfissional`` of the TISS (``dm_conselhoProfissional``), by the council of Medvita Core.
COUNCIL_CODES = {
    "coren": "02",
    "crfa": "04",
    "crefito": "05",
    "crm": "06",
    "crn": "07",
    "cro": "08",
    "crp": "09",
    "other": "10",
}

# Why a pending guide was not issued, in the order they are checked.
REASONS = (
    "no_coverage",
    "card_expired",
    "card_number_too_long",
    "no_operator",
    "no_procedure",
    "procedure_out_of_force",
    "no_price",
)


def fold(text: str) -> str:
    """``"  Plano  Ouro "`` -> ``"plano ouro"``: no accents, lower case, single spaces."""
    plain = unicodedata.normalize("NFKD", text or "")
    plain = "".join(char for char in plain if not unicodedata.combining(char))
    return " ".join(plain.lower().split())


def digits(text: str) -> str:
    return "".join(char for char in (text or "") if char.isdigit())


def is_cnpj(value: str) -> bool:
    """Whether ``value`` (14 digits) has the two check digits of a CNPJ and is not one repeated digit."""
    if len(value) != 14 or not value.isdigit() or len(set(value)) == 1:
        return False
    numbers = [int(char) for char in value]
    for size in (12, 13):
        weights = list(range(size - 7, 1, -1)) + list(range(9, 1, -1))
        total = sum(number * weight for number, weight in zip(numbers[:size], weights, strict=True))
        check = 11 - total % 11
        if (0 if check >= 10 else check) != numbers[size]:
            return False
    return True


def is_ans_code(value: str) -> bool:
    """An operator's registration at the ANS: six digits."""
    return len(value) == 6 and value.isdigit()


def is_tuss_code(value: str) -> bool:
    """A TUSS procedure code: eight digits."""
    return len(value) == 8 and value.isdigit()


def guide_kind(code: str) -> str:
    """``"consultation"`` for the codes of ``CONSULTATION_CODES``, ``"sadt"`` for any other (ADR 2)."""
    return "consultation" if code in CONSULTATION_CODES else "sadt"


def council_text(council: str, number: str, state: str) -> str:
    """``("crm", "123456", "SP")`` -> ``"CRM 123456/SP"``; empty without a number."""
    if not number:
        return ""
    text = f"{(council or '').upper()} {number}".strip()
    return f"{text}/{state.upper()}" if state else text


def council_code(council: str) -> str:
    """The TISS code of a council of Medvita Core (``"crm"`` -> ``"06"``); ``"10"`` (Outros) for any other."""
    return COUNCIL_CODES.get((council or "").lower(), "10")


@dataclass(frozen=True, slots=True)
class TermView:
    """A TUSS term and its validity (empty: no limit on that side)."""

    term: str
    valid_from: date | None = None
    valid_until: date | None = None

    def in_force(self, day: date) -> bool:
        return (self.valid_from is None or self.valid_from <= day) and (
            self.valid_until is None or day <= self.valid_until
        )


@dataclass(frozen=True, slots=True)
class OperatorView:
    sysid: UUID
    ans_code: str
    name: str
    cnpj: str
    payment_days: int


@dataclass(frozen=True, slots=True)
class TableView:
    """A live, active price table: its operator, the folded plan (empty: every plan) and its prices."""

    sysid: UUID
    operator_id: UUID
    plan_key: str
    prices: Mapping[str, int]


@dataclass(frozen=True, slots=True)
class Assembly:
    """What an issued guide carries, before the number and the charge."""

    kind: str
    operator: OperatorView
    table_id: UUID
    coverage_id: UUID
    card_number: str
    plan_name: str
    card_valid_until: date | None
    procedure_code: str
    procedure_term: str
    amount: int


def operator_for(coverage: Any, operators: Iterable[OperatorView]) -> OperatorView | None:
    """The operator of a card: by the ANS registration the card has, else by the same name (only one)."""
    rows = list(operators)
    code = digits(getattr(coverage, "insurer_code", ""))
    if code:
        return next((row for row in rows if row.ans_code == code), None)
    name = fold(getattr(coverage, "insurer_name", ""))
    found = [row for row in rows if name and fold(row.name) == name]
    return found[0] if len(found) == 1 else None


def price_for(
    operator: OperatorView, plan_name: str, code: str, tables: Iterable[TableView]
) -> tuple[UUID, int] | None:
    """The table and value of ``code`` for the card's plan: the plan's own table first, then the operator's general one."""
    mine = [row for row in tables if row.operator_id == operator.sysid]
    plan = fold(plan_name)
    for key in dict.fromkeys((plan, "")):
        for table in mine:
            if table.plan_key == key and code in table.prices:
                return table.sysid, table.prices[code]
    return None


def assemble(
    *,
    procedure_code: str,
    performed_on: date,
    coverage: Any,
    operators: Iterable[OperatorView],
    tables: Iterable[TableView],
    terms: Mapping[str, TermView],
) -> Assembly | str:
    """The guide of a pending appointment, or the reason (one of ``REASONS``) it cannot be issued yet.

    ``coverage`` is the patient's card the appointment was booked by (``CoverageInfo`` of Medvita
    Core) or ``None``; ``terms`` the TUSS terms by code, of the global table: the code must be in
    force on the day of the visit.
    """
    if coverage is None:
        return "no_coverage"
    if coverage.valid_until is not None and coverage.valid_until < performed_on:
        return "card_expired"
    if len(coverage.card_number) > CARD_NUMBER_MAX:
        return "card_number_too_long"
    operator = operator_for(coverage, operators)
    if operator is None:
        return "no_operator"
    code = (procedure_code or "").strip()
    found = terms.get(code) if is_tuss_code(code) else None
    if found is None:
        return "no_procedure"
    if not found.in_force(performed_on):
        return "procedure_out_of_force"
    price = price_for(operator, coverage.plan_name, code, tables)
    if price is None:
        return "no_price"
    table_id, amount = price
    return Assembly(
        kind=guide_kind(code),
        operator=operator,
        table_id=table_id,
        coverage_id=coverage.sysid,
        card_number=coverage.card_number,
        plan_name=coverage.plan_name,
        card_valid_until=coverage.valid_until,
        procedure_code=code,
        procedure_term=found.term,
        amount=amount,
    )


# ``dm_statusProtocolo`` situations of a guide the operator has not finished with (#109).
IN_ANALYSIS = frozenset({"1", "2", "5", "8"})


def analysis(situation: str, amount: int, released: int, glossed: int) -> str:
    """What a statement says of a guide of ``amount`` centavos: paid, glossed in part, glossed or in analysis.

    Paid: the operator released the whole amount with no glosa. In analysis: nothing released nor
    glossed yet and the situation is one of ``IN_ANALYSIS`` (received, in analysis, analysed and
    awaiting release, awaiting information). Glossed: nothing released. Glossed in part: the rest.
    """
    if released >= amount and glossed == 0:
        return "paid"
    if released == 0 and glossed == 0 and situation in IN_ANALYSIS:
        return "analysis"
    if released == 0:
        return "glossed"
    return "partial"


def acceptable_gloss(glossed: int, written_off: int, balance: int) -> int:
    """What is left to accept of a guide's glosa (#254): never above what its charge still has to receive."""
    return max(min(glossed - written_off, balance), 0)


def pending(amount: int, received: int, glossed: int) -> int:
    """What is still to come from the operator for a guide: billed less received and glossed, never below zero."""
    return max(amount - received - glossed, 0)


def csv_text(header: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    """A CSV for a spreadsheet in Portuguese: ``;`` between columns, CRLF, a cell never read as a formula."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow([_cell(value) for value in header])
    for row in rows:
        writer.writerow([_cell(value) for value in row])
    return buffer.getvalue()


def _cell(value: object) -> str:
    text = "" if value is None else str(value)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def reais(cents: int) -> str:
    """``1.234,56`` for the CSV (no currency sign, which a spreadsheet would read as text)."""
    sign = "-" if cents < 0 else ""
    whole, part = divmod(abs(cents), 100)
    return f"{sign}{whole:,}".replace(",", ".") + f",{part:02d}"
