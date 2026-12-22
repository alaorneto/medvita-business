"""Formats of the online payments pages: amounts in integer centavos shown as reais."""

from __future__ import annotations

from django import template
from django.utils.translation import gettext

register = template.Library()


@register.filter
def reais(value: object) -> str:
    """12345 -> "R$ 123,45"; the thousands separated by a dot."""
    if type(value) is not int:
        return ""
    sign = "-" if value < 0 else ""
    whole, cents = divmod(abs(value), 100)
    return f"{sign}R$ {whole:,}".replace(",", ".") + f",{cents:02d}"


@register.filter
def join_names(people: object) -> str:
    """The names of people in one text: "Ana, Bruno ou Carla"."""
    names = [str(person.display_name) for person in people or ()]  # type: ignore[attr-defined]
    return gettext(" ou ").join([", ".join(names[:-1]), names[-1]]) if len(names) > 1 else "".join(names)
