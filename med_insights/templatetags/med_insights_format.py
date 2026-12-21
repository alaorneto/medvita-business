"""Formats of the Indicadores pages: centavos as reais, rates and days with a decimal comma."""

from __future__ import annotations

from decimal import Decimal

from django import template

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
