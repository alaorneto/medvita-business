"""The periods the Indicadores pages compare (#232): the shortcuts, the one before each and how a number changed.

Pure functions: nothing here reads the database or another app.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal


@dataclass(frozen=True, slots=True)
class Period:
    start: date
    end: date


def month_start(day: date, back: int = 0) -> date:
    """The first day of the month ``back`` months before the one of ``day``."""
    index = day.year * 12 + day.month - 1 - back
    return date(index // 12, index % 12 + 1, 1)


def month_end(day: date) -> date:
    return month_start(day, -1) - timedelta(days=1)


def shortcuts(today: date) -> dict[str, Period]:
    """``month`` (this one until today), ``previous`` (the whole month before) and ``year`` (this one until today)."""
    return {
        "month": Period(month_start(today), today),
        "previous": Period(month_start(today, 1), month_end(month_start(today, 1))),
        "year": Period(date(today.year, 1, 1), today),
    }


def before(period: Period) -> Period:
    """What a period is compared with: the whole month or year before when it starts one, else as many days before."""
    start, end = period.start, period.end
    if start.day == 1 and start.month == 1 and end.year == start.year and end.month > 1:
        return Period(date(start.year - 1, 1, 1), date(start.year - 1, 12, 31))
    if start.day == 1 and (end.year, end.month) == (start.year, start.month):
        return Period(month_start(start, 1), start - timedelta(days=1))
    days = (end - start).days + 1
    return Period(start - timedelta(days=days), start - timedelta(days=1))


def is_month(period: Period) -> bool:
    return period.start.day == 1 and period.end == month_end(period.start)


def percent_change(current: int | None, previous: int | None) -> int | None:
    """How much more (or less) in whole percent; ``None`` with nothing to compare with."""
    if current is None or not previous:
        return None
    return int((Decimal(current - previous) * 100 / Decimal(abs(previous))).quantize(Decimal(1), ROUND_HALF_UP))


def point_change(current: Decimal | None, previous: Decimal | None) -> Decimal | None:
    """The difference of two rates, in percentage points."""
    if current is None or previous is None:
        return None
    return current - previous
