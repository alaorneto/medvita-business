"""Formats of the Pacotes pages: amounts in integer centavos shown as reais, a mapping read by key."""

from __future__ import annotations

from datetime import date
from typing import Any

from django import template
from django.utils.translation import gettext, ngettext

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
def is_near(day: object, today: object) -> bool:
    """Whether a validity ends in 7 days or less, counted from the clinic's today."""
    from ..service_api import EXPIRING_DAYS

    return isinstance(day, date) and isinstance(today, date) and (day - today).days <= EXPIRING_DAYS


@register.filter
def days_left(day: object, today: object) -> str:
    """ "Vence em 7 dias", or "Vence hoje"."""
    if not isinstance(day, date) or not isinstance(today, date):
        return ""
    count = (day - today).days
    if count <= 0:
        return gettext("Vence hoje")
    return ngettext("Vence em %(count)d dia", "Vence em %(count)d dias", count) % {"count": count}
