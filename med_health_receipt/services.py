"""Domain rules of the Receita Saúde app, on its own models; the service API authorizes and calls them.

Nothing here reads another app's tables: the payment's fiscal data comes in as a DTO of the finance
service, read by the service API as the actor.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from django.utils import timezone

from skeleton.service_api import Conflict

from .models import HealthReceipt, IssuerSettings, PaymentNotice

Status = HealthReceipt.Status

# Who may follow each situation (#77). A receipt only moves forward; "rejected" goes back to pending
# once corrected, and a batch that failed to import goes back from "sent" to pending.
TRANSITIONS: dict[str, frozenset[str]] = {
    Status.IN_REVIEW: frozenset({Status.PENDING, Status.DISCARDED}),
    Status.PENDING: frozenset({Status.SENT, Status.ISSUED, Status.DISCARDED}),
    Status.SENT: frozenset({Status.ISSUED, Status.REJECTED, Status.PENDING, Status.CANCEL_PENDING}),
    Status.REJECTED: frozenset({Status.PENDING, Status.DISCARDED}),
    Status.ISSUED: frozenset({Status.CANCEL_PENDING}),
    Status.CANCEL_PENDING: frozenset({Status.CANCELLED, Status.ISSUED}),
    Status.CANCELLED: frozenset(),
    Status.DISCARDED: frozenset(),
}
# Fiscal documents for the retention guard and the report: what reached (or may have reached) the Receita.
FISCAL_STATUSES = (Status.SENT, Status.ISSUED, Status.CANCEL_PENDING, Status.CANCELLED)
# The occupation codes of the Carnê-Leão batch file (manual do Receita Saúde v2.1, question 24).
OCCUPATIONS = {
    "225": "Médico",
    "226": "Odontólogo",
    "230": "Fonoaudiólogo",
    "231": "Fisioterapeuta",
    "232": "Terapeuta ocupacional",
    "255": "Psicólogo",
}
# The council of the professional suggests the occupation of the batch file.
COUNCIL_OCCUPATIONS = {"CRM": "225", "CRO": "226", "CRFa": "230", "CREFITO": "231", "CRP": "255"}
BATCH_LIMIT = 1000
REGISTRATION_LENGTH = 15


def can_move(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(current, frozenset())


def move(receipt: HealthReceipt, target: str, **values: Any) -> HealthReceipt:
    """Change the situation, with the other fields of the step; ``Conflict("invalid_transition")`` otherwise."""
    if not can_move(receipt.status, target):
        raise Conflict("invalid_transition")
    receipt.status = target
    for name, value in values.items():
        setattr(receipt, name, value)
    receipt.save(update_fields={"status", *values})
    return receipt


def digits(value: object) -> str:
    return "".join(char for char in str(value or "") if char.isdigit())


def is_cpf(value: object) -> bool:
    """A valid CPF by its check digits; repeated digits (000.000.000-00) are not."""
    number = digits(value)
    if len(number) != 11 or number == number[0] * 11:
        return False
    for size in (9, 10):
        total = sum(int(number[index]) * (size + 1 - index) for index in range(size))
        check = (total * 10) % 11 % 10
        if check != int(number[size]):
            return False
    return True


def ineligibility(data: Any, professional: Any, settings: IssuerSettings | None, local_day: date) -> str:
    """Why the payment gets no Receita Saúde receipt, as a code; ``""`` when it gets one (#79).

    ``data`` is the finance's ``PaymentFiscalData``; ``professional`` the ``ProfessionalInfo`` of the
    appointment or ``None``; ``settings`` the professional's issuance settings or ``None``.
    """
    if data.status != "registered":
        return "payment_reversed"
    if len(digits(data.issuer_document)) == 14:
        return "issuer_is_company"
    if professional is None:
        return "no_professional"
    if not is_cpf(professional.tax_id) or digits(professional.tax_id) != digits(data.issuer_document):
        return "issuer_not_professional"
    if settings is None or not settings.enabled:
        return "issuance_off"
    if local_day < settings.starts_on:
        return "before_start"
    if len(digits(data.payer_document)) == 14:
        return "payer_is_company"
    if not is_cpf(data.payer_document):
        return "payer_without_cpf"
    if data.amount <= 0:
        return "no_amount"
    return ""


def fiscal_deadline(paid_at: datetime) -> date:
    """The end of the fiscal keeping of a receipt: five years from the first day of the following year (CTN, art. 173)."""
    return date(paid_at.year + 6, 1, 1)


def keeps_patient(receipts: Any, today: date) -> bool:
    """Whether any fiscal receipt of the queryset is still inside its keeping period."""
    first_kept_year = today.year - 5
    start = datetime(first_kept_year, 1, 1, tzinfo=timezone.get_current_timezone())
    return receipts.filter(status__in=FISCAL_STATUSES, paid_at__gte=start).exists()


@dataclass(frozen=True, slots=True)
class BatchLine:
    paid_on: date
    occupation: str
    amount: int
    description: str
    payer_cpf: str
    beneficiary_cpf: str
    professional_cpf: str
    registration: str = ""


def plain_cell(value: str) -> str:
    """Text for one column of the batch file, the same whatever the Receita reads it as (#266, ADR 3).

    The manual has no quoting, so nothing in it may end the column; and it does not say the encoding, so
    the text goes without accents, which are what one encoding turns into something else.
    """
    text = unicodedata.normalize("NFKD", value.replace(";", ",").replace('"', "'"))
    return " ".join(text.encode("ascii", "ignore").decode("ascii").split())


def batch_csv(lines: list[BatchLine]) -> str:
    """The Carnê-Leão Web batch file ("Importar Escrituração", manual v2.1 question 24): 16 columns, ";".

    The registration may stay empty: the manual asks for it only when the professional has more than one
    active (#266). The columns are joined as they are, since the manual has no quoting.
    """
    rows = []
    for line in lines:
        rows.append(
            (
                line.paid_on.strftime("%d/%m/%Y"),
                "R01.001.001",
                line.occupation,
                f"{line.amount // 100},{line.amount % 100:02d}",
                "",
                plain_cell(line.description)[:255],
                "PF",
                line.payer_cpf,
                line.beneficiary_cpf,
                "",
                "",
                "",
                "",
                "S",
                line.professional_cpf,
                plain_cell(line.registration),
            )
        )
    return "".join(";".join(row) + "\r\n" for row in rows)


def open_notices(book: Any, limit: int) -> list[PaymentNotice]:
    return list(PaymentNotice.objects.filter(book=book, status=PaymentNotice.Status.NEW).order_by("created_at")[:limit])
