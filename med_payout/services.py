"""Texts of the Repasse e rateio app that do not touch the database: amounts and the statement's markdown."""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext


def reais(cents: int) -> str:
    """12345 -> "R$ 123,45"; the thousands separated by a dot, a minus for a negative amount."""
    sign = "-" if cents < 0 else ""
    whole, rest = divmod(abs(cents), 100)
    return f"{sign}R$ {whole:,}".replace(",", ".") + f",{rest:02d}"


def _cell(text: str) -> str:
    return text.replace("|", "/").replace("\n", " ").strip() or "—"


def statement_markdown(info: Any, professional_name: str, equipment_on: bool) -> str:
    """The body of the statement's PDF: the period, the breakdown and the balance (#58)."""
    rows = [
        f"**{_cell(professional_name)}** · {info.code} · "
        f"{info.start.strftime('%d/%m/%Y')} a {info.end.strftime('%d/%m/%Y')}",
        "",
    ]
    sections = (
        ("revenue", gettext("Receitas partilhadas"), gettext("Procedimento")),
        ("expense", gettext("Despesas rateadas"), gettext("Categoria")),
    ) + ((("equipment", gettext("Por equipamento"), gettext("Equipamento")),) if equipment_on else ())
    for kind, title, column in sections:
        lines = [line for line in info.lines if line[0] == kind]
        if not lines:
            continue
        rows += [f"## {title}", "", f"| {column} | {gettext('Valor')} |", "|---|---:|"]
        rows += [f"| {_cell(label)} | {reais(amount)} |" for _, _, label, amount in lines]
        rows.append("")
    rows += [
        f"| {gettext('Resumo')} | {gettext('Valor')} |",
        "|---|---:|",
        f"| {gettext('Receitas partilhadas')} | {reais(info.revenue)} |",
        f"| {gettext('Despesas rateadas')} | {reais(-info.expense)} |",
        f"| {gettext('Saldo do período anterior')} | {reais(info.carried_in)} |",
        f"| **{gettext('Saldo')}** | **{reais(info.balance)}** |",
    ]
    if info.balance < 0:
        rows += ["", gettext("O saldo negativo é levado ao próximo período, sem conta a pagar.")]
    return "\n".join(rows) + "\n"
