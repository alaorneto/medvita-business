"""The doctor's favorites and protocols (#134): saved items applied to a draft.

A favorite keeps only the prescribed items (medicine, catalog reference, presentation, quantity,
route, dosage), never a patient, a chart or a prescription. It is the doctor's own: nobody else
reads it, and it is not shared. Applying it adds its items to the draft, after the draft's own.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext

from . import services

# How many active favorites and protocols one doctor keeps.
MAX_FAVORITES = 100
MAX_NAME = 120


def clean_name(value: Any) -> tuple[str, list[str]]:
    name = " ".join(value.split()) if isinstance(value, str) else ""
    if not name:
        return "", [gettext("Dê um nome ao favorito.")]
    if len(name) > MAX_NAME:
        return "", [gettext("Use até %(size)s caracteres.") % {"size": MAX_NAME}]
    return name, []


def applied(current: list[dict[str, str]], favorite: list[dict[str, str]]) -> list[dict[str, str]]:
    """The draft's items followed by the favorite's; an item already in the draft, field by field, is not repeated."""
    seen = {_identity(item) for item in current}
    result = [dict(item) for item in current]
    for item in favorite:
        if _identity(item) not in seen:
            seen.add(_identity(item))
            result.append(dict(item))
    return result


def fits(items: list[dict[str, str]]) -> bool:
    return len(items) <= services.MAX_ITEMS


def _identity(item: dict[str, str]) -> tuple[str, ...]:
    return tuple(services.fold(item.get(field, "")) for field in (*services.ITEM_FIELDS, "product_ref"))
