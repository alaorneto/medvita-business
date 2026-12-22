"""The CSV of the receipts, written once: the month report's and the one of the month for the accountant (#231)."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Mapping
from typing import Any
from uuid import UUID

from django.utils import timezone
from django.utils.translation import gettext

from .models import HealthReceipt

# A cell a spreadsheet would run as a formula: the name of the payer comes from the registration.
FORMULA_START = ("=", "+", "-", "@", "\t", "\r", "\n")


def _cell(value: str) -> str:
    return "'" + value if value.startswith(FORMULA_START) else value


def receipts_csv(rows: Iterable[Any], names: Mapping[UUID, str]) -> bytes:
    """One line per receipt, for the check against the Carnê-Leão; ``names`` are the professionals the person reads."""
    labels = dict(HealthReceipt.Status.choices)
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(
        [
            gettext("Data"),
            gettext("Pagador"),
            gettext("CPF do pagador"),
            gettext("Valor"),
            gettext("Situação"),
            gettext("Número"),
            gettext("Profissional"),
        ]
    )
    for row in rows:
        writer.writerow(
            [
                timezone.localtime(row.paid_at).strftime("%d/%m/%Y"),
                _cell(row.payer_name),
                row.payer_cpf,
                f"{row.amount // 100},{row.amount % 100:02d}",
                labels[row.status],
                _cell(row.protocol),
                _cell(names.get(row.professional_id, "")),
            ]
        )
    return buffer.getvalue().encode("utf-8")
