"""The steps of the dunning scale (#130): which one a charge gets today, and the scale's rule."""

from __future__ import annotations

import pytest

from skeleton.service_api import InvalidInput

from ..dunning import check_days, next_step

SCALE = (1, 7, 15)


@pytest.mark.parametrize(
    ("overdue", "sent", "step"),
    [
        (0, set(), None),
        (1, set(), 1),
        (6, {1}, None),
        (7, {1}, 2),
        (8, set(), 2),
        (20, {1}, 3),
        (20, {3}, None),
        (9, {2}, None),
    ],
)
def test_the_step_of_the_day(overdue, sent, step):
    assert next_step(SCALE, overdue, sent) == step


@pytest.mark.parametrize("days", [(1, 2, 3, 4), (7, 1), (0,), (91,), (3, 3), ("1",), (True,)])
def test_the_scale_is_up_to_three_increasing_days(days):
    with pytest.raises(InvalidInput):
        check_days(days)


def test_an_empty_scale_is_off():
    assert check_days(()) == () and check_days([1, 30]) == (1, 30)
