"""Formats of the online payments pages: amounts in integer centavos shown as reais."""

from __future__ import annotations

from django import template

register = template.Library()


@register.filter
def reais(value: object) -> str:
    """12345 -> "R$ 123,45"; the thousands separated by a dot."""
    if type(value) is not int:
        return ""
    sign = "-" if value < 0 else ""
    whole, cents = divmod(abs(value), 100)
    return f"{sign}R$ {whole:,}".replace(",", ".") + f",{cents:02d}"
