"""Formats of the Convênios pages: amounts in integer centavos shown as reais, CNPJ with its marks."""

from __future__ import annotations

from django import template

register = template.Library()


@register.filter
def reais(value: object) -> str:
    """12345 -> "R$ 123,45"; empty for anything but an int."""
    if type(value) is not int:
        return ""
    sign = "-" if value < 0 else ""
    whole, cents = divmod(abs(value), 100)
    return f"{sign}R$ {whole:,}".replace(",", ".") + f",{cents:02d}"


@register.filter
def cnpj(value: object) -> str:
    """ "11222333000181" -> "11.222.333/0001-81"."""
    text = str(value or "")
    if len(text) != 14 or not text.isdigit():
        return text
    return f"{text[:2]}.{text[2:5]}.{text[5:8]}/{text[8:12]}-{text[12:]}"


@register.filter
def amount_input(value: object) -> str:
    """15000 -> "150,00", for an amount field; empty for anything but an int."""
    if type(value) is not int:
        return ""
    whole, cents = divmod(abs(value), 100)
    return f"{whole},{cents:02d}"
