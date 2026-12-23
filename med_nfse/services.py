"""Domain rules of the NFS-e app, on its own models; the service API authorizes and calls them.

Nothing here reads another app's tables: the payment's fiscal data comes in as a DTO of the finance
service, read by the service API as the actor.
"""

from __future__ import annotations

import csv
import io
import zipfile
from dataclasses import dataclass
from datetime import date
from typing import Any

from skeleton.service_api import Conflict

from .models import Emitter, Invoice, PaymentNotice

Status = Invoice.Status

# Who may follow each situation. "rejected" goes back to the queue once corrected; an issued invoice
# goes to its cancellation, or is "replaced" when its replacement is authorized (#204: the issuer
# registers the replacement on it even while its cancellation is on the way); a refused
# cancellation can be tried again.
TRANSITIONS: dict[str, frozenset[str]] = {
    Status.IN_REVIEW: frozenset({Status.QUEUED, Status.DISCARDED}),
    Status.QUEUED: frozenset({Status.ISSUED, Status.REJECTED, Status.DISCARDED}),
    Status.REJECTED: frozenset({Status.QUEUED, Status.DISCARDED}),
    Status.ISSUED: frozenset({Status.CANCEL_PENDING, Status.REPLACED}),
    Status.CANCEL_PENDING: frozenset({Status.CANCELLED, Status.CANCEL_REFUSED, Status.REPLACED}),
    Status.CANCEL_REFUSED: frozenset({Status.CANCEL_PENDING, Status.REPLACED}),
    Status.CANCELLED: frozenset(),
    Status.DISCARDED: frozenset(),
    Status.REPLACED: frozenset(),
}
# What reached the issuer: kept for the fiscal period and listed in the month's report.
FISCAL_STATUSES = (Status.ISSUED, Status.CANCEL_PENDING, Status.CANCELLED, Status.CANCEL_REFUSED, Status.REPLACED)
# What a payment's reversal no longer touches: the NFS-e that left the issuer's books or never got there.
CLOSED_STATUSES = (Status.CANCELLED, Status.DISCARDED, Status.REPLACED)
# A replacement of an issued NFS-e still on its way (#204): the next one waits for it.
OPEN_REPLACEMENT = (Status.QUEUED, Status.REJECTED)
# The issuer's codes the screen explains in words; any other is shown as ``rejected:<code>``.
ERROR_CODES = {
    "municipality_not_adhered",
    "certificate_missing",
    "certificate_unusable",
    "tls_certificate",
    "dps_invalid",
}
CANCEL_REASON = "Pagamento estornado no caixa"
# xMotivo of a replacement: required with the motive "99" (Outros), from 15 to 255 characters (TSMotivo).
REPLACE_TEXT = (15, 255)


def can_move(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(current, frozenset())


def move(invoice: Invoice, target: str, **values: Any) -> Invoice:
    """Change the situation, with the other fields of the step; ``Conflict("invalid_transition")`` otherwise."""
    if not can_move(invoice.status, target):
        raise Conflict("invalid_transition")
    invoice.status = target
    for name, value in values.items():
        setattr(invoice, name, value)
    invoice.save(update_fields={"status", *values})
    return invoice


def digits(value: object) -> str:
    return "".join(char for char in str(value or "") if char.isdigit())


def is_cnpj(value: object) -> bool:
    """A valid numeric CNPJ by its check digits; repeated digits are not."""
    number = digits(value)
    if len(number) != 14 or number == number[0] * 14:
        return False
    for size in (12, 13):
        weights = list(range(size - 7, 1, -1)) + list(range(9, 1, -1))
        total = sum(int(number[index]) * weights[index] for index in range(size))
        check = 11 - total % 11
        if (0 if check >= 10 else check) != int(number[size]):
            return False
    return True


def is_cpf(value: object) -> bool:
    number = digits(value)
    if len(number) != 11 or number == number[0] * 11:
        return False
    for size in (9, 10):
        total = sum(int(number[index]) * (size + 1 - index) for index in range(size))
        if (total * 10) % 11 % 10 != int(number[size]):
            return False
    return True


def ineligibility(data: Any, emitter: Emitter | None, paid_on: date) -> str:
    """Why a payment gets no NFS-e, as a code; empty when it gets one (#12).

    The issuer must be the practice with the emitter's CNPJ: a desk that issues by the professional
    (CPF) is the Receita Saúde's.
    """
    if emitter is None or not emitter.enabled:
        return "emission_off"
    if data.status != "registered":
        return "payment_reversed"
    if data.issuer_kind != "practice" or len(digits(data.issuer_document)) != 14:
        return "issuer_not_cnpj"
    if digits(data.issuer_document) != emitter.cnpj:
        return "issuer_other_cnpj"
    if paid_on < emitter.starts_on:
        return "before_start"
    if data.amount <= 0:
        return "no_amount"
    return ""


def payer_document(value: object) -> str:
    """The payer's CPF or CNPJ when valid; empty otherwise (the DPS then goes without ``toma``)."""
    number = digits(value)
    return number if is_cpf(number) or is_cnpj(number) else ""


def emitter_problems(emitter: Emitter | None) -> tuple[str, ...]:
    """What the registration of the emitter still lacks to send any invoice, as codes; read from the stored row only."""
    if emitter is None or not emitter.enabled:
        return ("emission_off",)
    found = []
    if not is_cnpj(emitter.cnpj):
        found.append("emitter_cnpj_missing")
    if len(digits(emitter.municipality)) != 7:
        found.append("municipality_missing")
    if len(digits(emitter.service_code)) != 6:
        found.append("service_code_missing")
    if emitter.certificate_id is None:
        found.append("certificate_missing")
    return tuple(found)


def invoice_problems(invoice: Invoice) -> tuple[str, ...]:
    """What an invoice lacks to go in a batch, as codes; never the value.

    The layout takes an invoice without a payer, so a missing CPF or CNPJ only keeps it out of the
    batch: whoever sends that one alone reads that it goes without the payer.
    """
    found = []
    if not invoice.payer_document:
        found.append("payer_document_missing")
    elif not (is_cpf(invoice.payer_document) or is_cnpj(invoice.payer_document)):
        found.append("payer_document_invalid")
    elif not invoice.payer_name.strip():
        found.append("payer_name_missing")
    if not invoice.description.strip():
        found.append("description_missing")
    return tuple(found)


def open_notices(book: Any, limit: int) -> list[PaymentNotice]:
    return list(PaymentNotice.objects.filter(book=book, status=PaymentNotice.Status.NEW).order_by("created_at")[:limit])


def error_code(codes: tuple[str, ...]) -> str:
    """The code kept on a rejected invoice: the municipality outside the issuer, or the first code."""
    from .backends import NOT_ADHERED_CODE

    if NOT_ADHERED_CODE in codes:
        return "municipality_not_adhered"
    return f"rejected:{codes[0]}"[:80] if codes else "rejected"


@dataclass(frozen=True, slots=True)
class MonthLine:
    access_key: str
    number: str
    issued_on: date
    competence: date
    status: str
    amount: int
    payer_document: str
    payer_name: str


# A cell a spreadsheet would run as a formula: the payer's name comes from the registration.
FORMULA_START = ("=", "+", "-", "@", "\t", "\r", "\n")


def month_csv(lines: list[MonthLine]) -> str:
    """The month's totals for the accountant: one line per NFS-e and the totals, ``;`` separated."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(("chave", "numero", "emissao", "competencia", "situacao", "valor", "tomador_documento", "tomador"))
    issued = cancelled = 0
    for line in lines:
        writer.writerow(
            (
                line.access_key,
                line.number,
                line.issued_on.strftime("%d/%m/%Y"),
                line.competence.strftime("%d/%m/%Y"),
                line.status,
                f"{line.amount // 100},{line.amount % 100:02d}",
                line.payer_document,
                "'" + line.payer_name if line.payer_name.startswith(FORMULA_START) else line.payer_name,
            )
        )
        if line.status == "cancelada":
            cancelled += line.amount
        elif line.status == "emitida":  # A replaced NFS-e counts in its replacement, never twice.
            issued += line.amount
    writer.writerow(())
    writer.writerow(("total_emitido", f"{issued // 100},{issued % 100:02d}"))
    writer.writerow(("total_cancelado", f"{cancelled // 100},{cancelled % 100:02d}"))
    return buffer.getvalue()


def month_zip(lines: list[MonthLine], documents: dict[str, str]) -> bytes:
    """The ZIP of the month: ``totais.csv`` and the authorized XML of each NFS-e, by its access key."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("totais.csv", "\ufeff" + month_csv(lines))
        for key, document in sorted(documents.items()):
            archive.writestr(f"notas/{key}.xml", document)
    return buffer.getvalue()
