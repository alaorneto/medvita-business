"""Reads the list of receipts the Carnê-Leão Web gives back after a batch file is imported (#266, ADR 3).

The Receita says the list is a CSV with the number of each receipt, written ``315.231.25.00001``, and does
not say its columns, separator or encoding. So nothing here depends on them: the number is the cell written
that way, and a line belongs to a receipt only when the day, the amount and the CPFs are the same. What is
not certain is left out with a reason, never guessed.

The file is read and never kept; a problem carries the number of the line and a code, never its content.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from .services import digits, is_cpf, plain_cell

MAX_BYTES = 2 * 1024 * 1024
MAX_LINES = 5000

_DAY = re.compile(r"(\d{2})[/-](\d{2})[/-](\d{4}|\d{2})|(\d{4})-(\d{2})-(\d{2})")
_AMOUNT = re.compile(r"(?:R\$\s*)?(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{1,2}))?")
_AMOUNT_POINT = re.compile(r"(\d+)\.(\d{2})")
_NUMBER = re.compile(r"(\d{3})\.(\d{3})\.(\d{2})\.(\d{5})")


class UnreadableReturn(ValueError):
    """The file is not a list of receipts this app reads; ``code`` says why."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class Expected:
    """What a line of the list must say to belong to a receipt."""

    key: object
    paid_on: date
    amount: int
    professional_cpf: str
    payer_cpf: str
    beneficiary_cpf: str
    description: str

    @property
    def identity(self) -> tuple[object, ...]:
        return (self.paid_on, self.amount, self.professional_cpf, self.payer_cpf, self.beneficiary_cpf)


@dataclass(frozen=True, slots=True)
class Row:
    """One line of the list: its number in the file, its cells and the receipt's number (``""`` without one)."""

    line: int
    cells: tuple[str, ...]
    protocol: str

    @property
    def days(self) -> tuple[date, ...]:
        return tuple(day for cell in self.cells if (day := _day(cell)) is not None)


@dataclass(frozen=True, slots=True)
class Found:
    key: object
    line: int
    protocol: str


@dataclass(frozen=True, slots=True)
class Problem:
    line: int
    reason: str


def _day(cell: str) -> date | None:
    """The day a cell starts with, alone or with the time after it."""
    found = _DAY.fullmatch(re.split(r"[ T]", cell.strip(), maxsplit=1)[0])
    if found is None:
        return None
    if found[4]:
        year, month, day = found[4], found[5], found[6]
    else:
        day, month, year = found[1], found[2], found[3] if len(found[3]) == 4 else f"20{found[3]}"
    try:
        made = date(int(year), int(month), int(day))
    except ValueError:
        return None
    # A year no receipt has is not a day, and the edges of the calendar have no clinic's midnight.
    return made if 2000 <= made.year < 2100 else None


def _amount(cell: str) -> int | None:
    text = cell.strip()
    if found := _AMOUNT_POINT.fullmatch(text):
        return int(found[1]) * 100 + int(found[2])
    if found := _AMOUNT.fullmatch(text):
        return int(found[1].replace(".", "")) * 100 + int((found[2] or "0").ljust(2, "0"))
    return None


def _cpf(cell: str) -> str:
    """The CPF of a cell, with the zeros a spreadsheet takes from its start; ``""`` when it is not one."""
    text = cell.strip()
    if not re.fullmatch(r"[\d.\-]{8,14}", text):
        return ""
    number = digits(text).zfill(11)
    return number if is_cpf(number) else ""


def receipt_number(cell: str) -> str:
    """The number of a receipt, written as the Receita does; ``""`` when the cell is not one.

    A spreadsheet may have taken the points and the zero of the start.
    """
    text = cell.strip(" '\"=")
    if _NUMBER.fullmatch(text):
        return text
    if re.fullmatch(r"\d{12,13}", text):
        text = text.zfill(13)
        return f"{text[:3]}.{text[3:6]}.{text[6:8]}.{text[8:]}"
    return ""


def _decode(data: bytes) -> str:
    if data.startswith((b"%PDF", b"PK\x03\x04", b"\xd0\xcf\x11\xe0")):
        raise UnreadableReturn("not_csv")
    encodings = ("utf-16",) if data.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "cp1252")
    for encoding in encodings:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if "\x00" not in text:
            return text
    raise UnreadableReturn("not_csv")


def read(data: bytes) -> tuple[Row, ...]:
    """The lines of the list, whatever its encoding, separator and order; ``UnreadableReturn`` otherwise."""
    if len(data) > MAX_BYTES:
        raise UnreadableReturn("too_large")
    text = _decode(data)
    separator = next((char for char in ";\t|" if char in text), ",")
    rows: list[Row] = []
    try:
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=separator)
        for cells in reader:
            numbers = {number for cell in cells if (number := receipt_number(cell))}
            if not numbers and not any(_day(cell) or _cpf(cell) for cell in cells):
                continue  # A blank line, the header, a title or a total.
            number = numbers.pop() if len(numbers) == 1 else ""
            rows.append(Row(reader.line_num, tuple(cell.strip() for cell in cells), number))
            if len(rows) > MAX_LINES:
                raise UnreadableReturn("too_large")
    except csv.Error:
        raise UnreadableReturn("not_csv") from None
    if not rows:
        raise UnreadableReturn("empty")
    if not any(row.protocol for row in rows):
        raise UnreadableReturn("no_number")
    return tuple(rows)


def _candidates(row: Row, expected: Sequence[Expected]) -> list[Expected]:
    cells = [cell for cell in row.cells if not receipt_number(cell)]
    days = set(row.days)
    amounts = {amount for cell in cells if (amount := _amount(cell)) is not None}
    cpfs = [cpf for cell in cells if (cpf := _cpf(cell))]
    found = []
    for item in expected:
        if item.paid_on not in days or item.amount not in amounts:
            continue
        # The CPFs left once the professional's is taken: the payer's, the beneficiary's or both.
        people = [cpf for cpf in cpfs if cpf != item.professional_cpf]
        pair = [item.payer_cpf, item.beneficiary_cpf]
        if (len(people) == 1 and people[0] in pair) or (len(people) == 2 and sorted(people) == sorted(pair)):
            found.append(item)
    if len({item.identity for item in found}) > 1:
        # Who paid for whom may be all that tells them apart, in the order of the batch file.
        ordered = [
            item
            for item in found
            if [cpf for cpf in cpfs if cpf != item.professional_cpf] == [item.payer_cpf, item.beneficiary_cpf]
        ]
        found = ordered or found
    return found


def match(rows: Sequence[Row], expected: Sequence[Expected]) -> tuple[tuple[Found, ...], tuple[Problem, ...]]:
    """The receipt and number of each line, and the lines left out with their reason.

    Receipts with the same day, amount and CPFs are the same for the Receita: each takes one of the numbers,
    by the description when the list repeats it and otherwise in the order of the batch file.
    """
    numbers = Counter(row.protocol for row in rows)
    taken: set[object] = set()
    results: list[Found] = []
    problems: list[Problem] = []
    for row in rows:
        found = _candidates(row, expected)
        free = [item for item in found if item.key not in taken]
        reason = ""
        if not row.protocol:
            reason = "no_number"
        elif numbers[row.protocol] > 1:
            reason = "repeated_number"
        elif not free:
            reason = "no_receipt"
        elif len({item.identity for item in found}) > 1:
            reason = "ambiguous"
        if reason:
            problems.append(Problem(row.line, reason))
            continue
        texts = {plain_cell(cell) for cell in row.cells if cell}
        chosen = next((item for item in free if plain_cell(item.description)[:255] in texts), free[0])
        taken.add(chosen.key)
        results.append(Found(chosen.key, row.line, row.protocol))
    return tuple(results), tuple(problems)
