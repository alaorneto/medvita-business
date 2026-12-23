"""Formats of the Indicadores pages: centavos as reais, rates and days with a decimal comma."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django import template
from django.utils.translation import ngettext

register = template.Library()


@register.filter
def reais(value: object) -> str:
    """12345 -> "R$ 123,45"; the thousands separated by a dot; "—" for ``None``."""
    if type(value) is not int:
        return "—"
    sign = "-" if value < 0 else ""
    whole, cents = divmod(abs(value), 100)
    return f"{sign}R$ {whole:,}".replace(",", ".") + f",{cents:02d}"


def _decimal(value: Decimal) -> str:
    text = f"{value:,.1f}".replace(",", " ").replace(".", ",").replace(" ", ".")
    return text.removesuffix(",0")


@register.filter
def rate(value: object) -> str:
    """Decimal("12.5") -> "12,5%"; "—" for ``None``."""
    if not isinstance(value, Decimal):
        return "—"
    return f"{_decimal(value)}%"


@register.filter
def days(value: object) -> str:
    """Decimal("3.2") -> "3,2 dias"; "—" for ``None``."""
    if not isinstance(value, Decimal):
        return "—"
    text = _decimal(value)
    return f"{text} dia" if value == 1 else f"{text} dias"


@register.filter
def bar(value: object) -> str:
    """A percentage for a ``<progress>`` or a distribution, capped at 100, as text with a dot."""
    if not isinstance(value, Decimal):
        return "0"
    return str(min(value, Decimal(100)))


@register.filter
def goal_left(goal: Any) -> str:
    """What is missing for the goal: "R$ 1.300,00", "12 consultas" or "—" when it was reached or is not read."""
    if goal.achieved is None or goal.achieved >= goal.target:
        return "—"
    left = goal.target - goal.achieved
    if goal.metric == "revenue":
        return reais(left)
    return ngettext("%(count)d consulta", "%(count)d consultas", left) % {"count": left}


@register.filter
def goal_state(goal: Any, today: date) -> str:
    """The state of a goal on ``today``: reached, running, missed (the month is over) or out of the month."""
    if not goal.is_active:
        return "out"
    if goal.achieved is not None and goal.achieved >= goal.target:
        return "reached"
    return "missed" if (goal.month.year, goal.month.month) < (today.year, today.month) else "running"
