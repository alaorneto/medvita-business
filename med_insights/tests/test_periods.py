"""The period each page compares with and how a number changed (#232): pure rules, no database."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from ..periods import Period, before, percent_change, point_change, shortcuts
from ..views import _change, period_name, short_name


@pytest.mark.parametrize(
    ("period", "expected"),
    [
        # The month so far beside the whole month before.
        (Period(date(2026, 12, 1), date(2026, 12, 21)), Period(date(2026, 11, 1), date(2026, 11, 30))),
        (Period(date(2026, 1, 1), date(2026, 1, 10)), Period(date(2025, 12, 1), date(2025, 12, 31))),
        # The year so far beside the whole year before.
        (Period(date(2026, 1, 1), date(2026, 12, 21)), Period(date(2025, 1, 1), date(2025, 12, 31))),
        # Any other: as many days before.
        (Period(date(2026, 12, 10), date(2026, 12, 12)), Period(date(2026, 12, 7), date(2026, 12, 9))),
        (Period(date(2026, 11, 1), date(2026, 12, 21)), Period(date(2026, 9, 11), date(2026, 10, 31))),
    ],
)
def test_the_period_before(period, expected):
    assert before(period) == expected


def test_the_shortcuts():
    found = shortcuts(date(2026, 1, 15))
    assert found["month"] == Period(date(2026, 1, 1), date(2026, 1, 15))
    assert found["previous"] == Period(date(2025, 12, 1), date(2025, 12, 31))
    assert found["year"] == Period(date(2026, 1, 1), date(2026, 1, 15))


def test_how_a_number_changed():
    assert percent_change(108, 100) == 8 and percent_change(5, 0) is None and percent_change(None, 5) is None
    assert point_change(Decimal("9.0"), Decimal("12.0")) == Decimal("-3.0")
    assert _change(108, 100) == "8% a mais" and _change(50, 100) == "50% a menos"
    assert _change(100, 100) == "igual" and _change(5, 0) == "—"
    assert _change(Decimal("9.0"), Decimal("12.0")) == "3 pontos a menos"
    assert _change(Decimal("13.0"), Decimal("12.0")) == "1 ponto a mais"


def test_the_name_of_a_period():
    today = date(2026, 12, 21)
    assert period_name(Period(date(2026, 12, 1), today), today) == "dezembro até hoje"
    assert period_name(Period(date(2026, 11, 1), date(2026, 11, 30)), today) == "novembro"
    assert period_name(Period(date(2025, 12, 1), date(2025, 12, 31)), today) == "dezembro de 2025"
    assert period_name(Period(date(2025, 1, 1), date(2025, 12, 31)), today) == "2025"
    days = Period(date(2026, 12, 7), date(2026, 12, 9))
    assert period_name(days, today) == "07/12/2026 a 09/12/2026" and short_name(days, today) == "antes"
    assert short_name(Period(date(2026, 11, 1), date(2026, 11, 30)), today) == "novembro"
