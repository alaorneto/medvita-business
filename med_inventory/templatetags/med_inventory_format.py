"""Formats of the Estoque pages: amounts in integer centavos shown as reais, a mapping read by key."""

from __future__ import annotations

from typing import Any

from django import template

register = template.Library()


@register.filter
def reais(value: object) -> str:
    """12345 -> "R$ 123,45"; the thousands separated by a dot; empty for ``None``."""
    if type(value) is not int:
        return ""
    sign = "-" if value < 0 else ""
    whole, cents = divmod(abs(value), 100)
    return f"{sign}R$ {whole:,}".replace(",", ".") + f",{cents:02d}"


@register.filter
def lookup(mapping: Any, key: Any) -> Any:
    """``{{ names|lookup:item.responsible_id }}``: the value of a key, or empty."""
    try:
        return mapping.get(key, "")
    except AttributeError:
        return ""


@register.filter
def percent(points: object) -> str:
    """1250 basis points -> "12,5%"."""
    if type(points) is not int:
        return ""
    whole, rest = divmod(points, 100)
    return f"{whole}%" if not rest else f"{whole},{rest:02d}".rstrip("0") + "%"


@register.filter
def qty(value: object) -> str:
    """Decimal("1.500") -> "1,5"; empty for ``None``."""
    from decimal import Decimal

    if value is None or value == "":
        return ""
    text = format(Decimal(value).normalize(), "f")
    return text.replace(".", ",")
