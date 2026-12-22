"""Formats of the Receita Saúde pages: amounts in integer centavos shown as reais, a CPF, and the shared tabs."""

from __future__ import annotations

from typing import Any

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


@register.filter
def cpf(value: object) -> str:
    """The digits of a CPF with its punctuation; anything else as it is."""
    text = str(value or "")
    return f"{text[:3]}.{text[3:6]}.{text[6:9]}-{text[9:]}" if text.isdigit() and len(text) == 11 else text


def _slot_links(context: template.Context, slot: str) -> list[dict[str, Any]]:
    from skeleton.web.slots import resolve_slot

    request, organization_id = context.get("request"), context.get("organization_id")
    if request is None or organization_id is None or not getattr(request.user, "is_authenticated", False):
        return []
    items = resolve_slot(request, slot, organization_id=organization_id)
    return [{"label": item.contribution.label, "url": item.url} for item in items if item.enabled and item.url]


@register.simple_tag(takes_context=True)
def fiscal_tabs(context: template.Context) -> list[dict[str, Any]]:
    """The tabs other apps put beside "Receita Saúde" in "Notas e recibos" (slot ``med_health_receipt.fiscal_tabs``, #231)."""
    from ..integration import FISCAL_TABS

    return _slot_links(context, FISCAL_TABS)


@register.simple_tag(takes_context=True)
def report_views(context: template.Context) -> list[dict[str, Any]]:
    """The other reports of the same month (slot ``med_health_receipt.report_views``, #231)."""
    from ..integration import REPORT_VIEWS

    return _slot_links(context, REPORT_VIEWS)
