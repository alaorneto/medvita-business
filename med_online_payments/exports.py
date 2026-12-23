"""The CSV of the bank reconciliation for the accountant (#231): each bank line and the ledger entry it is paired with.

Without the bank's text, which may name who paid: the day, the amount and the entry find the line in the
statement and in the ledger.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from typing import Any

from django.utils.translation import gettext

from .models import BankLine

FORMULA_START = ("=", "+", "-", "@", "\t", "\r", "\n")


def _reais(amount: int) -> str:
    return f"{'-' if amount < 0 else ''}{abs(amount) // 100},{abs(amount) % 100:02d}"


def reconciliation_csv(lines: Iterable[Any]) -> bytes:
    """One line per bank line and the count and sum of each situation, ``;`` separated, as the finance's files."""
    labels = dict(BankLine.Status.choices)
    totals = {status: [0, 0] for status in BankLine.Status.values}
    rows: list[tuple[Any, ...]] = [
        (
            gettext("Data"),
            gettext("Conta"),
            gettext("Valor"),
            gettext("Situação"),
            gettext("Lançamento do livro"),
            gettext("Data do lançamento"),
        )
    ]
    for line in lines:
        totals[line.status][0] += 1
        totals[line.status][1] += line.amount
        account = f"{line.account_code} {line.account_name}"
        rows.append(
            (
                line.posted_on.strftime("%d/%m/%Y"),
                "'" + account if account.startswith(FORMULA_START) else account,
                _reais(line.amount),
                labels[line.status],
                line.entry_number,
                line.entry_date.strftime("%d/%m/%Y") if line.entry_date is not None else "",
            )
        )
    rows += [(), (gettext("Situação"), gettext("Linhas"), gettext("Valor"))]
    rows += [(labels[status], count, _reais(amount)) for status, (count, amount) in totals.items()]
    buffer = io.StringIO()
    csv.writer(buffer, delimiter=";", lineterminator="\r\n").writerows(rows)
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")
