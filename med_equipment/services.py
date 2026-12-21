"""Pure rules of the Equipamentos app: the lifecycle, the plan's next due date and state, the depreciation, the CSV.

Nothing here reads the database or another app: the service gives the values and authorizes.
"""

from __future__ import annotations

import calendar
import csv
import io
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

RECEIVED, IN_SERVICE, MAINTENANCE, INACTIVE, RETIRED = "received", "in_service", "maintenance", "inactive", "retired"

# The lifecycle of ADR #151: retired is final and reachable from any other state.
TRANSITIONS: dict[str, frozenset[str]] = {
    RECEIVED: frozenset({IN_SERVICE, RETIRED}),
    IN_SERVICE: frozenset({MAINTENANCE, INACTIVE, RETIRED}),
    MAINTENANCE: frozenset({IN_SERVICE, INACTIVE, RETIRED}),
    INACTIVE: frozenset({IN_SERVICE, RETIRED}),
    RETIRED: frozenset(),
}
# The states in which the equipment's resource stays on in the schedule.
ROOM_ON = frozenset({RECEIVED, IN_SERVICE, MAINTENANCE})

OK, DUE_SOON, OVERDUE, SUSPENDED = "ok", "due_soon", "overdue", "suspended"


def allowed(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(current, frozenset())


def add_months(day: date, months: int) -> date:
    """``day`` plus ``months`` calendar months; the 31st of a shorter month falls on its last day."""
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


@dataclass(frozen=True, slots=True)
class PlanState:
    """Where a plan stands: its next due date (by time) or the uses left (by usage), and its state."""

    state: str
    next_due: date | None
    uses_left: int | None


def plan_state(
    *,
    unit: str,
    interval: int,
    notice: int,
    starts_on: date,
    last_done_on: date | None,
    last_done_uses: int,
    usage_count: int,
    equipment_status: str,
    today: date,
) -> PlanState:
    """The state of a plan on ``today``: ``ok``, ``due_soon``, ``overdue``, or ``suspended`` while inactive."""
    if unit == "uses":
        left = interval - max(usage_count - last_done_uses, 0)
        if equipment_status == INACTIVE:
            return PlanState(SUSPENDED, None, left)
        state = OVERDUE if left <= 0 else DUE_SOON if left <= notice else OK
        return PlanState(state, None, left)
    base = last_done_on or starts_on
    due = add_months(base, interval) if unit == "months" else base + timedelta(days=interval)
    if equipment_status == INACTIVE:
        return PlanState(SUSPENDED, due, None)
    if due < today:
        return PlanState(OVERDUE, due, None)
    if due - timedelta(days=notice) <= today:
        return PlanState(DUE_SOON, due, None)
    return PlanState(OK, due, None)


def months_between(start: date, end: date) -> int:
    """Whole months from ``start`` to ``end`` (0 when ``end`` is before ``start``)."""
    months = (end.year - start.year) * 12 + end.month - start.month
    if end.day < start.day:
        months -= 1
    return max(months, 0)


@dataclass(frozen=True, slots=True)
class Depreciation:
    """Linear monthly depreciation in centavos: the month's share, the months gone, the book value."""

    monthly: int
    months: int
    accumulated: int
    book_value: int


def depreciation(*, value: int, residual: int, life_months: int, acquired_on: date, today: date) -> Depreciation:
    """Linear by month from the acquisition, down to the residual value; the last month takes the rest."""
    base = max(value - residual, 0)
    monthly = base // life_months
    months = min(months_between(acquired_on, today), life_months)
    accumulated = base if months >= life_months else monthly * months
    return Depreciation(monthly, months, accumulated, value - accumulated)


def csv_text(header: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    """A CSV for a spreadsheet in Portuguese: ``;`` between columns, CRLF, a cell never read as a formula."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([_cell(value) for value in row])
    return buffer.getvalue()


def _cell(value: object) -> str:
    text = "" if value is None else str(value)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def reais(cents: int | None) -> str:
    """``1.234,56`` for the CSV (no currency sign, which a spreadsheet would read as text)."""
    if cents is None:
        return ""
    sign = "-" if cents < 0 else ""
    whole, part = divmod(abs(cents), 100)
    return f"{sign}{whole:,}".replace(",", ".") + f",{part:02d}"
