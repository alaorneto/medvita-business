"""Service API of the NFS-e app: the book, the emitter, the review of payments, the invoices and the month.

Authorization (``docs/spec.md``): the book is the container (``read``/``update``). An invoice is also
restricted to who reads the cash desk of its payment (``FinanceService.desks``). Configuring the
emitter asks for ``update`` on the book; sending, discarding, replacing or trying an invoice again
asks for ``update`` on the book and to write the invoice's cash desk.

Personal data (the payer's name and CPF or CNPJ) is in the invoice DTO for the pages of who reads
it, and never in an event, a log, an error, a URL or a file name (the month's file is named after
the clinic's CNPJ and the month).
"""

from __future__ import annotations

import base64
import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext

from skeleton.service_api import (
    Conflict,
    Forbidden,
    InvalidInput,
    NotFound,
    ServiceAPI,
    as_utc,
    as_uuid,
    service_method,
)

from . import dps, jobs, services
from .models import Emitter, Invoice, NfseBook, PaymentNotice

APP_LABEL = "med_nfse"
BOOK_TABLE = "med_nfse.nfsebook"
REVIEW_LIMIT = 200
LIST_LIMIT = 200
BATCH_LIMIT = 100
PAGE_SIZE = 25
PERIOD_MAX_DAYS = 366

__all__ = [
    "BatchResult",
    "BookInfo",
    "DanfseInfo",
    "EmitterInfo",
    "HeldInvoice",
    "InvoiceInfo",
    "InvoicePage",
    "MonthReport",
    "NfseService",
    "PendingInvoices",
    "PeriodFile",
    "PeriodInvoices",
    "ReviewResult",
    "SendingCheck",
]


# --------------------------------------------------------------------------------------- DTOs


@dataclass(frozen=True, slots=True)
class BookInfo:
    sysid: UUID
    name: str
    writable: bool
    revision: int


@dataclass(frozen=True, slots=True)
class EmitterInfo:
    """The practice's registration as the NFS-e emitter; the A1 only by its ``sysid`` in the vault."""

    sysid: UUID
    enabled: bool
    mode: str
    environment: str
    cnpj: str
    municipal_registration: str
    municipality: str
    simples: str
    simples_regime: str
    special_regime: str
    service_code: str
    municipal_service_code: str
    nbs: str
    iss_rate: int | None
    simples_rate: int | None
    ibs_cst: str
    ibs_class: str
    operation_code: str
    series: str
    next_number: int
    certificate_id: UUID | None
    default_description: str
    starts_on: date
    revision: int


@dataclass(frozen=True, slots=True)
class InvoiceInfo:
    """An invoice as its readers see it; it carries personal data (the payer) for the pages only."""

    sysid: UUID
    payment_id: UUID
    charge_id: UUID
    charge_code: str
    desk_id: UUID
    patient_id: UUID
    status: str
    environment: str
    amount: int
    paid_at: datetime
    competence: date
    payer_name: str
    payer_document: str
    description: str
    series: str
    number: int | None
    access_key: str
    nfse_number: str
    issued_at: datetime | None
    cancelled_at: datetime | None
    cancel_requested: bool
    last_error: str
    revision: int
    # The replacement (#204): the invoice this one replaces, and the one that replaced it.
    replaces_id: UUID | None = None
    replaced_by_id: UUID | None = None
    replace_reason: str = ""


@dataclass(frozen=True, slots=True)
class ReviewResult:
    """How many payment notices the review turned into invoices, left without one, or could not read."""

    created: int
    skipped: int
    unreadable: int
    remaining: int


@dataclass(frozen=True, slots=True)
class PendingInvoices:
    """What waits for a person: the invoices to send, the refused ones, the refused cancellations and the payments.

    ``ready`` counts the invoices to send that name the payer: the others wait for the document, or
    go one at a time without the payer.
    """

    to_send: int
    to_send_total: int
    ready: int
    rejected: int
    rejected_total: int
    sending: int
    cancel_refused: int
    to_review: int


@dataclass(frozen=True, slots=True)
class InvoicePage:
    """One page of a list of invoices, with the count and the total of the whole list.

    ``numbers`` gives the NFS-e number of the invoices the page's ones replace or were replaced by.
    """

    items: tuple[InvoiceInfo, ...]
    total: int
    amount: int
    page: int
    pages: int
    numbers: tuple[tuple[UUID, str], ...] = ()


@dataclass(frozen=True, slots=True)
class HeldInvoice:
    """An invoice that does not go in the batch, and the codes of what it lacks."""

    invoice: InvoiceInfo
    problems: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SendingCheck:
    """The check before sending (#231), from the stored data: what goes, what stays and what the emitter lacks."""

    emitter_problems: tuple[str, ...]
    ready: tuple[InvoiceInfo, ...]
    held: tuple[HeldInvoice, ...]
    total: int
    rejected: tuple[InvoiceInfo, ...]
    # Invoices ready beyond the limit of one batch: they stay for the next one.
    remaining: int = 0


@dataclass(frozen=True, slots=True)
class BatchResult:
    """What a batch put in the queue, and each invoice left out with the code of why."""

    sent: int
    total: int
    not_sent: tuple[tuple[UUID, str], ...]


@dataclass(frozen=True, slots=True)
class DanfseInfo:
    """What the DANFSe prints (NT 008), read from the authorized XML and the invoice."""

    invoice: InvoiceInfo
    fields: tuple[tuple[str, str], ...]
    consult_url: str


@dataclass(frozen=True, slots=True)
class MonthReport:
    """The month's NFS-e for the accountant (#16): the counts, the totals and the ZIP (base64)."""

    year: int
    month: int
    issued: int
    cancelled: int
    issued_total: int
    cancelled_total: int
    filename: str
    zip_base64: str
    # What is still to issue of the payments of the month (#231): to send, on the way or refused.
    pending: int = 0
    pending_total: int = 0
    rejected: int = 0


@dataclass(frozen=True, slots=True)
class PeriodInvoices:
    """How many NFS-e a period has, for who closes the month (#231): counts only, never an amount or a person.

    ``fiscal`` are those of the file (issued, cancelled or replaced), by the day of the issuance; ``to_send``
    (with the ones on the way) and ``rejected`` go by the day of the payment; ``to_review`` are the payments
    registered in the period that nobody turned into an invoice yet.
    """

    fiscal: int
    to_send: int
    rejected: int
    to_review: int


@dataclass(frozen=True, slots=True)
class PeriodFile:
    """The ZIP of a period (base64), as the one of the month report, named after the period only."""

    filename: str
    invoices: int
    zip_base64: str


def invoice_info(row: Invoice) -> InvoiceInfo:
    return InvoiceInfo(
        row.pk,
        row.payment_id,
        row.charge_id,
        row.charge_code,
        row.desk_id,
        row.patient_id,
        row.status,
        row.environment,
        row.amount,
        as_utc(row.paid_at),
        row.competence,
        row.payer_name,
        row.payer_document,
        row.description,
        row.series,
        row.number,
        row.access_key,
        row.nfse_number,
        as_utc(row.issued_at) if row.issued_at else None,
        as_utc(row.cancelled_at) if row.cancelled_at else None,
        row.cancel_requested,
        row.last_error,
        row.revision,
        row.replaces_id,
        row.replaced_by_id,
        row.replace_reason,
    )


def emitter_info(row: Emitter) -> EmitterInfo:
    return EmitterInfo(
        row.pk,
        row.enabled,
        row.mode,
        row.environment,
        row.cnpj,
        row.municipal_registration,
        row.municipality,
        row.simples,
        row.simples_regime,
        row.special_regime,
        row.service_code,
        row.municipal_service_code,
        row.nbs,
        row.iss_rate,
        row.simples_rate,
        row.ibs_cst,
        row.ibs_class,
        row.operation_code,
        row.series,
        row.next_number,
        row.certificate_id,
        row.default_description,
        row.starts_on,
        row.revision,
    )


# ------------------------------------------------------------------------------------ helpers


def _key(value: object, field: str = "idempotency_key") -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 200:
        raise InvalidInput({field: [gettext("Use uma chave de 1 a 200 caracteres.")]})
    return value


def _check_revision(row: Any, expected_revision: object) -> None:
    if type(expected_revision) is not int or expected_revision < 1:
        raise InvalidInput({"expected_revision": [gettext("Informe a revisão inteira do registro.")]})
    if row.revision != expected_revision:
        raise Conflict("stale_revision")


def _book(actor: Any, *, write: bool = False) -> NfseBook:
    """The organization's book: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        found = authorized_queryset(NfseBook, user=actor, action="update" if write else "read").first()
        if found is None and write and authorized_queryset(NfseBook, user=actor, action="read").exists():
            raise Forbidden()
    except PermissionDenied:
        raise NotFound() from None
    if found is None:
        raise NotFound()
    return found


def _writable(actor: Any, book: NfseBook) -> bool:
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        return authorized_queryset(NfseBook, user=actor, action="update").filter(pk=book.pk).exists()
    except PermissionDenied:  # Who only reads the table is refused, not given an empty list.
        return False


def _desks(actor: Any) -> tuple[set[UUID], set[UUID]]:
    """The cash desks the actor reads and those it writes, by the finance service."""
    from applications.med_finance.service_api import FinanceService

    try:
        desks = FinanceService().desks(actor=actor)
    except (NotFound, Forbidden):
        return set(), set()
    return {desk.sysid for desk in desks}, {desk.sysid for desk in desks if desk.writable}


def _visible(actor: Any) -> Any:
    """The invoices the actor reads: the book's, of a cash desk the actor reads."""
    from skeleton.access.policies import authorized_queryset

    book = _book(actor)
    readable, _writable = _desks(actor)
    return authorized_queryset(Invoice, user=actor, action="read").filter(book=book, desk_id__in=readable)


def _invoice(actor: Any, invoice_id: object, *, write: bool = False) -> Invoice:
    rows = _visible(actor)
    if write:
        rows = rows.select_for_update()
    row = rows.filter(pk=as_uuid(invoice_id, field="invoice_id")).first()
    if row is None:
        raise NotFound()
    if write:
        _book(actor, write=True)
        _readable, writable = _desks(actor)
        if row.desk_id not in writable:
            raise Forbidden()
    return row


def _local_day(moment: datetime) -> date:
    return timezone.localtime(moment, jobs.zone(None)).date()


_CHOICES = {
    "mode": Emitter.Mode.values,
    "environment": Emitter.Environment.values,
    "simples": Emitter.Simples.values,
}
_PATTERNS = {
    "municipality": (r"\d{7}", True),
    "service_code": (r"\d{6}", True),
    "municipal_service_code": (r"\d{3}", False),
    "nbs": (r"\d{9}", False),
    "ibs_cst": (r"\d{3}", True),
    "ibs_class": (r"\d{6}", True),
    "operation_code": (r"\d{6}", True),
    "series": (r"[0-9]{1,4}|[0-8][0-9]{4}", True),
    "simples_regime": (r"[123]", False),
    "special_regime": (r"[0-69]", True),
}


def _emitter_values(values: dict[str, Any]) -> dict[str, Any]:
    """The emitter's fields checked, or ``InvalidInput`` with each wrong field (never its value)."""
    errors: dict[str, list[str]] = {}
    clean: dict[str, Any] = {}
    if type(values.get("enabled")) is not bool:
        errors["enabled"] = [gettext("Informe se a emissão está ligada.")]
    else:
        clean["enabled"] = values["enabled"]
    for name, allowed in _CHOICES.items():
        if values.get(name) not in allowed:
            errors[name] = [gettext("Escolha uma das opções.")]
        else:
            clean[name] = values[name]
    cnpj = services.digits(values.get("cnpj"))
    if not services.is_cnpj(cnpj):
        errors["cnpj"] = [gettext("Informe o CNPJ do consultório, com os dígitos verificadores.")]
    clean["cnpj"] = cnpj
    for name, (pattern, required) in _PATTERNS.items():
        text = str(values.get(name) or "").strip()
        if (required or text) and not re.fullmatch(pattern, text):
            errors[name] = [gettext("Use o código no formato do leiaute nacional.")]
        clean[name] = text
    registration = str(values.get("municipal_registration") or "").strip()
    if len(registration) > 15:
        errors["municipal_registration"] = [gettext("Use até 15 caracteres.")]
    clean["municipal_registration"] = registration
    for name, ceiling in (("iss_rate", 500), ("simples_rate", 9999)):
        value = values.get(name)
        if value is not None and (type(value) is not int or not 0 < value <= ceiling):
            errors[name] = [gettext("Use uma alíquota maior que zero (até 5% no ISS).")]
        clean[name] = value
    if clean.get("simples") == Emitter.Simples.ME_EPP and values.get("simples_rate") is None:
        errors["simples_rate"] = [gettext("Informe a alíquota do Simples Nacional da ME ou EPP.")]
    certificate = values.get("certificate_id")
    clean["certificate_id"] = as_uuid(certificate, field="certificate_id") if certificate else None
    description = values.get("default_description") or ""
    if not isinstance(description, str) or len(description.strip()) > 500:
        errors["default_description"] = [gettext("Use até 500 caracteres.")]
    clean["default_description"] = description.strip() if isinstance(description, str) else ""
    starts_on = values.get("starts_on")
    if not isinstance(starts_on, date) or isinstance(starts_on, datetime):
        errors["starts_on"] = [gettext("Informe a data de início.")]
    clean["starts_on"] = starts_on
    if errors:
        raise InvalidInput(errors)
    return clean


def _payer_values(
    payer_name: object, payer_document: object, description: object
) -> tuple[dict[str, str], dict[str, list[str]]]:
    """The payer and the description of a correction, and the message of each wrong field (never its value)."""
    errors: dict[str, list[str]] = {}
    texts = {
        name: value if isinstance(value, str) else ""
        for name, value in (
            ("payer_name", payer_name),
            ("payer_document", payer_document),
            ("description", description),
        )
    }
    document = services.digits(texts["payer_document"])
    if document and not (services.is_cpf(document) or services.is_cnpj(document)):
        errors["payer_document"] = [gettext("Informe um CPF ou CNPJ válido, ou deixe em branco.")]
    name = dps.clean(texts["payer_name"], 300) if document else ""
    if document and not name:
        errors["payer_name"] = [gettext("Informe o nome do tomador.")]
    text = dps.clean(texts["description"], 2000)
    if not text:
        errors["description"] = [gettext("Informe a discriminação do serviço.")]
    return {"payer_name": name, "payer_document": document, "description": text}, errors


def _replacement_values(
    payer_name: object, payer_document: object, description: object, reason: object, reason_text: object
) -> dict[str, str]:
    """The corrected data of a replacement, checked, or ``InvalidInput`` with each wrong field (never its value)."""
    values, errors = _payer_values(payer_name, payer_document, description)
    if reason not in Invoice.ReplaceReason.values:
        errors["reason"] = [gettext("Escolha um dos motivos do leiaute nacional.")]
    motive = dps.clean(reason_text if isinstance(reason_text, str) else "", services.REPLACE_TEXT[1])
    if (motive or reason == Invoice.ReplaceReason.OTHER) and len(motive) < services.REPLACE_TEXT[0]:
        errors["reason_text"] = [gettext("Descreva o motivo com 15 a 255 caracteres (obrigatório em Outros).")]
    if errors:
        raise InvalidInput(errors)
    return {**values, "replace_reason": str(reason), "replace_text": motive}


def _require_emitter(book_id: UUID) -> None:
    """Refuse to send while the emitter's registration lacks something, before any job or call to the issuer."""
    if services.emitter_problems(Emitter.objects.filter(book_id=book_id).first()):
        raise Conflict("emitter_incomplete")


def _queue(actor: Any, row: Invoice, **values: str) -> None:
    """Put an invoice in review or refused in the queue and enqueue its job; a refused one is built again."""
    if row.status == Invoice.Status.REJECTED:
        environment = Emitter.objects.values_list("environment", flat=True).get(pk=row.emitter_id)
        values.update(dps_xml="", last_error="")
        services.move(row, Invoice.Status.QUEUED, environment=environment, attempts=row.attempts + 1, **values)
    else:
        services.move(row, Invoice.Status.QUEUED, **values)
    jobs.enqueue_emit(actor, row)


def _month_window(actor: Any, year: object, month: object) -> tuple[datetime, datetime]:
    """The month in the practice's zone, from its first instant to the next month's; ``InvalidInput`` otherwise."""
    if type(year) is not int or type(month) is not int or not 2020 <= year <= 2100 or not 1 <= month <= 12:
        raise InvalidInput({"month": [gettext("Informe um mês válido.")]})
    zone = jobs.zone(actor)
    return (
        datetime(year, month, 1, tzinfo=zone),
        datetime(year + month // 12, month % 12 + 1, 1, tzinfo=zone),
    )


def _period_window(actor: Any, start: object, end: object) -> tuple[datetime, datetime]:
    """The days ``start`` to ``end`` in the practice's zone, up to a year; ``InvalidInput`` otherwise."""
    if type(start) is not date or type(end) is not date or not 0 <= (end - start).days <= PERIOD_MAX_DAYS:
        raise InvalidInput({"start": [gettext("Informe um período válido, de até um ano.")]})
    zone = jobs.zone(actor)
    last = end + timedelta(days=1)
    return (
        datetime(start.year, start.month, start.day, tzinfo=zone),
        datetime(last.year, last.month, last.day, tzinfo=zone),
    )


def _fiscal_rows(visible: Any, start: datetime, end: datetime) -> Any:
    """The invoices of the accountant's file: issued in ``[start, end)``, cancelled and replaced ones too."""
    return visible.filter(status__in=services.FISCAL_STATUSES, issued_at__gte=start, issued_at__lt=end)


def _fiscal_lines(rows: Any, zone: Any, *, with_file: bool) -> tuple[list[services.MonthLine], bytes]:
    """The lines of the accountant's file, oldest first, and its ZIP when asked."""
    if not with_file:
        rows = rows.defer("dps_xml", "nfse_xml")
    label = {Invoice.Status.CANCELLED: "cancelada", Invoice.Status.REPLACED: "substituida"}
    lines, documents = [], {}
    for row in rows.order_by("issued_at", "sysid"):
        lines.append(
            services.MonthLine(
                row.access_key,
                row.nfse_number,
                timezone.localtime(row.issued_at, zone).date(),
                row.competence,
                label.get(row.status, "emitida"),
                row.amount,
                row.payer_document,
                row.payer_name,
            )
        )
        if with_file:
            documents[row.access_key] = row.nfse_xml
    return lines, services.month_zip(lines, documents) if with_file else b""


# ------------------------------------------------------------------------------------ service


class NfseService(ServiceAPI):
    """The national NFS-e of the payments of the practice (CNPJ): from the payment to the issuer."""

    app_label = APP_LABEL

    # ---------------------------------------------------------------- book

    @service_method(read_only=False, since="0.4.0")
    def setup(
        self,
        *,
        actor: Any,
        writer_group_ids: tuple[UUID, ...] = (),
        reader_group_ids: tuple[UUID, ...] = (),
        idempotency_key: str,
    ) -> BookInfo:
        """Create the organization's book of NFS-e and share it with groups.

        Autorização: a capacidade ``access.manage`` e ``create`` na tabela do livro.
        Erros: Forbidden; InvalidInput para chave ou grupos inválidos; Conflict("already_set_up") se
        já existe um livro criado com outra chave.
        Efeitos: cria o livro e concede leitura (e alteração aos escritores) aos grupos. A mesma chave
        devolve o já criado.
        """
        from skeleton.access.policies import has_table_permission
        from skeleton.service_api.access import AccessService
        from skeleton.tenancy.context import current_context

        _key(idempotency_key)
        groups = {}
        for field, value, actions in (
            ("writer_group_ids", writer_group_ids, ("read", "update")),
            ("reader_group_ids", reader_group_ids, ("read",)),
        ):
            if not isinstance(value, tuple) or len(value) > 20:
                raise InvalidInput({field: [gettext("Informe até 20 grupos.")]})
            for item in value:
                groups.setdefault(as_uuid(item, field=field), actions)
        access = AccessService()
        if "access.manage" not in access.capabilities(actor=actor):
            raise Forbidden()
        if not has_table_permission(NfseBook, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-nfse:book:{organization}:{idempotency_key}")
        existing = NfseBook.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up")
            return BookInfo(existing.pk, existing.name, True, existing.revision)
        book = NfseBook(
            sysid=sysid,
            organization_id=organization,
            owner_id=actor.pk,
            visibility="private",
            name=gettext("NFS-e"),
        )
        book.save()
        for group, actions in groups.items():
            for action in actions:
                access.grant_record_access(
                    actor=actor, table_key=BOOK_TABLE, record_id=book.pk, action=action, group_id=group
                )
        return BookInfo(book.pk, book.name, True, book.revision)

    @service_method(read_only=True, since="0.4.0")
    def book(self, *, actor: Any) -> BookInfo:
        """The organization's book, and whether the actor writes it.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível (inclusive antes do ``setup``).
        Efeitos: nenhum.
        """
        book = _book(actor)
        return BookInfo(book.pk, book.name, _writable(actor, book), book.revision)

    @service_method(read_only=True, since="0.4.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has the book, for the clinic setup assistant.

        Autorização: nenhuma além do contexto (só diz se existe).
        Erros: nenhum além do contrato.
        Efeitos: nenhum.
        """
        return NfseBook.objects.exists()

    # ---------------------------------------------------------------- emitter

    @service_method(read_only=True, since="0.4.0")
    def emitter(self, *, actor: Any) -> EmitterInfo | None:
        """The practice's registration as the emitter, or ``None`` before it is set.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        from skeleton.access.policies import authorized_queryset

        book = _book(actor)
        row = authorized_queryset(Emitter, user=actor, action="read").filter(book=book).first()
        return emitter_info(row) if row is not None else None

    @service_method(read_only=False, since="0.4.0")
    def configure_emitter(
        self,
        *,
        actor: Any,
        enabled: bool,
        mode: str,
        environment: str,
        cnpj: str,
        municipality: str,
        starts_on: date,
        simples: str = Emitter.Simples.NONE,
        simples_regime: str = "",
        special_regime: str = "0",
        municipal_registration: str = "",
        service_code: str = "040101",
        municipal_service_code: str = "",
        nbs: str = "123012200",
        iss_rate: int | None = None,
        simples_rate: int | None = None,
        ibs_cst: str = "200",
        ibs_class: str = "200029",
        operation_code: str = "030101",
        series: str = "1",
        certificate_id: UUID | None = None,
        default_description: str = "",
        expected_revision: int | None = None,
    ) -> EmitterInfo:
        """Create or change the practice's registration as the NFS-e emitter (#11), with CAS on a change.

        ``certificate_id`` is the clinic's A1 in the vault of the Assinatura digital app (read here
        by its chain, never its key). The automatic mode reviews the payments every hour as the actor
        who turned it on; "review" leaves every new invoice "in_review".
        Autorização: alteração no livro; o A1 lido pela Assinatura digital como o ator.
        Erros: NotFound; Forbidden; InvalidInput por campo; Conflict("stale_revision") ou
        ("emitter_exists") quando já há cadastro e ``expected_revision`` falta;
        Conflict("certificate_unusable") quando o A1 não é do cofre ou não vale.
        Efeitos: grava o cadastro; nada já emitido muda; agenda a conferência de hora em hora no modo automático.
        """
        from skeleton.access.policies import authorized_queryset, require_parent_action

        book = _book(actor, write=True)
        values = _emitter_values(
            {
                "enabled": enabled,
                "mode": mode,
                "environment": environment,
                "cnpj": cnpj,
                "municipality": municipality,
                "starts_on": starts_on,
                "simples": simples,
                "simples_regime": simples_regime,
                "special_regime": special_regime,
                "municipal_registration": municipal_registration,
                "service_code": service_code,
                "municipal_service_code": municipal_service_code,
                "nbs": nbs,
                "iss_rate": iss_rate,
                "simples_rate": simples_rate,
                "ibs_cst": ibs_cst,
                "ibs_class": ibs_class,
                "operation_code": operation_code,
                "series": series,
                "certificate_id": certificate_id,
                "default_description": default_description,
            }
        )
        if values["certificate_id"] is not None:
            from applications.med_signature.service_api import SignatureService

            try:
                info = next(
                    item
                    for item in SignatureService().certificates(actor=actor)
                    if item.sysid == values["certificate_id"]
                )
            except (StopIteration, NotFound, Forbidden):
                raise Conflict("certificate_unusable") from None
            if info.kind != "company" or info.status != "active" or info.expired:
                raise Conflict("certificate_unusable")
        current = (
            authorized_queryset(Emitter, user=actor, action="update").select_for_update().filter(book=book).first()
        )
        automatic = values["enabled"] and values["mode"] == Emitter.Mode.AUTOMATIC
        if current is None:
            require_parent_action(Emitter, book, user=actor, action="create")
            row = Emitter(organization_id=book.organization_id, book=book, **values)
            try:
                with transaction.atomic():
                    row.save()
            except IntegrityError:
                raise Conflict("emitter_exists") from None
            if automatic:
                self._start_scan(actor, row)
            return emitter_info(row)
        if expected_revision is None:
            raise Conflict("emitter_exists")
        _check_revision(current, expected_revision)
        was_automatic = current.enabled and current.mode == Emitter.Mode.AUTOMATIC
        changed = {name for name, value in values.items() if getattr(current, name) != value}
        for name in changed:
            setattr(current, name, values[name])
        if changed:
            current.save(update_fields=changed)
        if automatic and not was_automatic:
            self._start_scan(actor, current)
        return emitter_info(current)

    def _start_scan(self, actor: Any, row: Emitter) -> None:
        generation = jobs.new_generation()
        row.scan_generation, row.configured_by = generation, actor.pk
        row.save(update_fields={"scan_generation", "configured_by"})
        jobs.schedule_scan(actor, generation, timezone.now() + timedelta(minutes=1))

    # ---------------------------------------------------------------- review of payments

    @service_method(read_only=True, since="0.4.0")
    def notices_to_review(self, *, actor: Any) -> int:
        """How many payments wait for the review that makes their invoices.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        from skeleton.access.policies import authorized_queryset

        book = _book(actor)
        rows = authorized_queryset(PaymentNotice, user=actor, action="read")
        return rows.filter(book=book, status=PaymentNotice.Status.NEW).count()

    @service_method(read_only=False, since="0.4.0")
    def review_payments(self, *, actor: Any, limit: int = REVIEW_LIMIT) -> ReviewResult:
        """Turn the payments the finance announced into invoices, as the actor reads their fiscal data (#12).

        ``FinanceService.fiscal_data`` is read as the actor; a payment of the practice whose CNPJ is
        the emitter's gets an invoice ("in_review", or "queued" and sent in the automatic mode),
        any other a reason code. A payment of a desk the actor does not read is left for someone who
        reads it.
        Autorização: alteração no livro; a leitura do caixa de cada pagamento.
        Erros: NotFound; Forbidden; InvalidInput para ``limit`` fora de 1–200.
        Efeitos: cria notas, marca os avisos conferidos e enfileira o envio no modo automático.
        """
        from applications.med_finance.service_api import FinanceService

        if type(limit) is not int or not 1 <= limit <= REVIEW_LIMIT:
            raise InvalidInput({"limit": [gettext("Use de 1 a 200.")]})
        book = _book(actor, write=True)
        emitter = Emitter.objects.filter(book=book).first()
        finance = FinanceService()
        created = skipped = unreadable = 0
        for notice in services.open_notices(book, limit):
            try:
                data = finance.fiscal_data(actor=actor, payment_id=notice.payment_id)
                charge = finance.charge(actor=actor, charge_id=notice.charge_id).charge
            except (NotFound, Forbidden):
                unreadable += 1
                continue
            reason = services.ineligibility(data, emitter, _local_day(data.received_at))
            with transaction.atomic():
                if reason:
                    notice.status, notice.reason = PaymentNotice.Status.SKIPPED, reason
                    notice.save(update_fields={"status", "reason"})
                    skipped += 1
                    continue
                automatic = emitter.mode == Emitter.Mode.AUTOMATIC
                document = services.payer_document(data.payer_document)
                invoice = Invoice(
                    organization_id=book.organization_id,
                    book=book,
                    emitter=emitter,
                    payment_id=data.payment_id,
                    charge_id=data.charge_id,
                    desk_id=data.desk_id,
                    patient_id=charge.patient_id,
                    status=Invoice.Status.QUEUED if automatic else Invoice.Status.IN_REVIEW,
                    environment=emitter.environment,
                    amount=data.amount,
                    paid_at=data.received_at,
                    competence=_local_day(data.received_at),
                    charge_code=data.charge_code,
                    provider_cnpj=emitter.cnpj,
                    payer_name=dps.clean(data.payer_name, 300) if document else "",
                    payer_document=document,
                    description=dps.clean(emitter.default_description or data.description, 2000),
                )
                invoice.save()
                notice.status = PaymentNotice.Status.DONE
                notice.save(update_fields={"status"})
                if automatic:
                    jobs.enqueue_emit(actor, invoice)
                created += 1
        remaining = PaymentNotice.objects.filter(book=book, status=PaymentNotice.Status.NEW).count()
        return ReviewResult(created, skipped, unreadable, remaining)

    # ---------------------------------------------------------------- invoices

    @service_method(read_only=True, since="0.4.0")
    def invoices(self, *, actor: Any, status: str = "", limit: int = LIST_LIMIT) -> tuple[InvoiceInfo, ...]:
        """The invoices the actor reads, the newest first, optionally of one situation.

        Autorização: leitura do livro e do caixa de cada nota.
        Erros: NotFound; InvalidInput para situação ou limite inválidos.
        Efeitos: nenhum.
        """
        if status and status not in Invoice.Status.values:
            raise InvalidInput({"status": [gettext("Situação inválida.")]})
        if type(limit) is not int or not 1 <= limit <= LIST_LIMIT:
            raise InvalidInput({"limit": [gettext("Use de 1 a 200.")]})
        rows = _visible(actor)
        if status:
            rows = rows.filter(status=status)
        return tuple(invoice_info(row) for row in rows.order_by("-paid_at", "-sysid")[:limit])

    @service_method(read_only=True, since="0.4.0")
    def invoice(self, *, actor: Any, invoice_id: UUID) -> InvoiceInfo:
        """One invoice.

        Autorização: leitura do livro e do caixa da nota.
        Erros: NotFound para nota inexistente, de outra organização ou ilegível.
        Efeitos: nenhum.
        """
        return invoice_info(_invoice(actor, invoice_id))

    @service_method(read_only=True, since="0.4.0")
    def invoices_for_charge(self, *, actor: Any, charge_id: UUID) -> tuple[InvoiceInfo, ...]:
        """The invoices of a charge's payments, for the panel of the charge page.

        Autorização: leitura do livro e do caixa; sem livro legível, nenhuma.
        Erros: nenhum além do contrato.
        Efeitos: nenhum.
        """
        try:
            rows = _visible(actor).filter(charge_id=as_uuid(charge_id, field="charge_id"))
        except NotFound:
            return ()
        return tuple(invoice_info(row) for row in rows.order_by("paid_at", "sysid"))

    @service_method(read_only=False, since="0.4.0")
    def emit(self, *, actor: Any, invoice_id: UUID, expected_revision: int) -> InvoiceInfo:
        """Send an invoice in review, or one rejected and corrected, to the national issuer.

        Autorização: alteração no livro e escrita do caixa da nota.
        Erros: NotFound; Forbidden; Conflict("stale_revision"), ("invalid_transition") ou
        ("emitter_incomplete") quando falta algo no cadastro do emitente (``sending_check`` diz o quê).
        Efeitos: a nota vai para a fila e um job a envia; uma recusada é montada de novo.
        """
        row = _invoice(actor, invoice_id, write=True)
        _check_revision(row, expected_revision)
        _require_emitter(row.book_id)
        _queue(actor, row)
        return invoice_info(row)

    @service_method(read_only=True, since="0.6.0")
    def pending(self, *, actor: Any) -> PendingInvoices:
        """How much waits for a person: invoices to send, refused ones, refused cancellations and payments (#231).

        Autorização: leitura do livro e do caixa de cada nota.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        from django.db.models import Count, Q, Sum

        status = Invoice.Status
        in_review, rejected = Q(status=status.IN_REVIEW), Q(status=status.REJECTED)
        found = (
            _visible(actor)
            .order_by()
            .aggregate(
                to_send=Count("pk", filter=in_review),
                to_send_total=Sum("amount", filter=in_review),
                ready=Count("pk", filter=in_review & ~Q(payer_document="")),
                rejected=Count("pk", filter=rejected),
                rejected_total=Sum("amount", filter=rejected),
                sending=Count("pk", filter=Q(status=status.QUEUED)),
                cancel_refused=Count("pk", filter=Q(status=status.CANCEL_REFUSED)),
            )
        )
        return PendingInvoices(
            **{name: int(value or 0) for name, value in found.items()}, to_review=self.notices_to_review(actor=actor)
        )

    @service_method(read_only=True, since="0.6.0")
    def invoice_page(
        self,
        *,
        actor: Any,
        statuses: tuple[str, ...],
        month: tuple[int, int] | None = None,
        query: str = "",
        page: int = 1,
        page_size: int = PAGE_SIZE,
    ) -> InvoicePage:
        """One page of the invoices in ``statuses``, of the month they were issued, searched by payer or number (#231).

        Autorização: leitura do livro e do caixa de cada nota.
        Erros: NotFound; InvalidInput para situação, mês, busca (até 100 caracteres) ou página inválidos.
        Efeitos: nenhum.
        """
        from django.db.models import Count, Sum

        from skeleton.service_api import search_queryset

        if (
            not isinstance(statuses, tuple)
            or not statuses
            or any(item not in Invoice.Status.values for item in statuses)
        ):
            raise InvalidInput({"statuses": [gettext("Situação inválida.")]})
        if type(page) is not int or page < 1 or type(page_size) is not int or not 1 <= page_size <= LIST_LIMIT:
            raise InvalidInput({"page": [gettext("Página inválida.")]})
        if not isinstance(query, str) or len(query) > 100:
            raise InvalidInput({"query": [gettext("Use até 100 caracteres.")]})
        rows = _visible(actor).filter(status__in=statuses)
        if month is not None:
            if not isinstance(month, tuple) or len(month) != 2:
                raise InvalidInput({"month": [gettext("Informe um mês válido.")]})
            start, end = _month_window(actor, *month)
            rows = rows.filter(issued_at__gte=start, issued_at__lt=end)
        rows = rows.order_by("-paid_at", "-sysid")
        if query.strip():
            try:
                rows = search_queryset(
                    rows, fields=("payer_name", "nfse_number", "payer_document"), term=query, config="simple"
                )
            except ValidationError:
                raise InvalidInput({"query": [gettext("Revise o texto da busca.")]}) from None
        found = rows.order_by().aggregate(total=Count("pk"), amount=Sum("amount"))
        total = found["total"] or 0
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        items = tuple(invoice_info(row) for row in rows[(page - 1) * page_size : page * page_size])
        linked = {item.replaces_id for item in items} | {item.replaced_by_id for item in items}
        linked.discard(None)
        numbers = Invoice.objects.filter(pk__in=linked).values_list("pk", "nfse_number") if linked else ()
        return InvoicePage(items, total, int(found["amount"] or 0), page, pages, tuple(numbers))

    @service_method(read_only=True, since="0.6.0")
    def sending_check(self, *, actor: Any) -> SendingCheck:
        """The check before sending (#231): what goes in the batch and what each invoice left out lacks.

        Only the stored data is read (the emitter's CNPJ, municipality, service code and
        certificate; the payer and the description of each invoice): the issuer is never called.
        The codes are ``emission_off``, ``emitter_cnpj_missing``, ``municipality_missing``,
        ``service_code_missing`` and ``certificate_missing`` of the emitter, and
        ``payer_document_missing``, ``payer_document_invalid``, ``payer_name_missing``,
        ``description_missing`` and ``desk_not_writable`` of an invoice. The oldest go first, up to
        100 in a batch.
        Autorização: leitura do livro e do caixa de cada nota; a nota de um caixa que o ator só lê fica de fora.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        status = Invoice.Status
        rows = _visible(actor).filter(status__in=(status.IN_REVIEW, status.REJECTED)).order_by("paid_at", "sysid")
        _readable, writable = _desks(actor)
        emitter = Emitter.objects.filter(book=_book(actor)).first()
        ready, held, rejected = [], [], []
        for row in rows[: LIST_LIMIT * 5]:
            if row.status == status.REJECTED:
                rejected.append(invoice_info(row))
                continue
            problems = services.invoice_problems(row)
            if row.desk_id not in writable:
                problems += ("desk_not_writable",)
            if problems:
                held.append(HeldInvoice(invoice_info(row), problems))
            else:
                ready.append(invoice_info(row))
        batch = tuple(ready[:BATCH_LIMIT])
        return SendingCheck(
            services.emitter_problems(emitter),
            batch,
            tuple(held),
            sum(item.amount for item in batch),
            tuple(rejected),
            len(ready) - len(batch),
        )

    @service_method(read_only=False, since="0.6.0")
    def send_batch(self, *, actor: Any, items: tuple[tuple[UUID, int], ...]) -> BatchResult:
        """Send the invoices the person checked, each with the revision they read, one job per invoice (#231).

        Each invoice is checked again and goes to the queue on its own; one that changed, was already
        sent or lacks something stays as it is, with the code of why (``already_sent``,
        ``stale_revision``, ``not_found`` or a code of ``sending_check``). Repeating the call sends
        nothing twice: an invoice in the queue is no longer in review.
        Autorização: alteração no livro e escrita do caixa de cada nota.
        Erros: NotFound; Forbidden; InvalidInput para lista vazia, repetida ou com mais de 100 notas;
        Conflict("emitter_incomplete") quando falta algo no cadastro do emitente.
        Efeitos: cada nota aceita vai para a fila e o job dela a envia; as outras não mudam.
        """
        if not isinstance(items, tuple) or not 1 <= len(items) <= BATCH_LIMIT:
            raise InvalidInput({"items": [gettext("Escolha de 1 a 100 notas.")]})
        wanted: dict[UUID, int] = {}
        for item in items:
            if not isinstance(item, tuple) or len(item) != 2 or type(item[1]) is not int:
                raise InvalidInput({"items": [gettext("Informe cada nota com a revisão dela.")]})
            wanted[as_uuid(item[0], field="items")] = item[1]
        if len(wanted) != len(items):
            raise InvalidInput({"items": [gettext("A mesma nota aparece duas vezes.")]})
        _require_emitter(_book(actor, write=True).pk)
        _readable, writable = _desks(actor)
        # Locked in one order, so two people sending at once never wait for each other.
        rows = {row.pk: row for row in _visible(actor).select_for_update().filter(pk__in=wanted).order_by("sysid")}
        sent = total = 0
        left = []
        for pk, revision in wanted.items():
            row = rows.get(pk)
            if row is None:
                code = "not_found"
            elif row.status != Invoice.Status.IN_REVIEW:
                code = "already_sent"
            elif row.revision != revision:
                code = "stale_revision"
            elif row.desk_id not in writable:
                code = "desk_not_writable"
            else:
                code = next(iter(services.invoice_problems(row)), "")
            if code:
                left.append((pk, code))
                continue
            _queue(actor, row)
            sent += 1
            total += row.amount
        return BatchResult(sent, total, tuple(left))

    @service_method(read_only=False, since="0.6.0")
    def correct(
        self,
        *,
        actor: Any,
        invoice_id: UUID,
        expected_revision: int,
        payer_name: str,
        payer_document: str,
        description: str,
    ) -> InvoiceInfo:
        """Correct the payer and the description of an invoice in review or refused, and send it again (#231).

        An issued NFS-e is never edited: it is replaced (``replace``). Without a document the
        invoice goes without the payer. The patient's registration does not change.
        Autorização: alteração no livro e escrita do caixa da nota.
        Erros: NotFound; Forbidden; InvalidInput por campo (nunca com o valor);
        Conflict("stale_revision"), ("invalid_transition") para nota já enviada ou ("emitter_incomplete").
        Efeitos: grava a correção, a nota vai para a fila e um job a envia, com o mesmo número de DPS.
        """
        row = _invoice(actor, invoice_id, write=True)
        _check_revision(row, expected_revision)
        if row.status not in (Invoice.Status.IN_REVIEW, Invoice.Status.REJECTED):
            raise Conflict("invalid_transition")
        values, errors = _payer_values(payer_name, payer_document, description)
        if errors:
            raise InvalidInput(errors)
        _require_emitter(row.book_id)
        _queue(actor, row, **values)
        return invoice_info(row)

    @service_method(read_only=False, since="0.4.0")
    def discard(self, *, actor: Any, invoice_id: UUID, expected_revision: int) -> InvoiceInfo:
        """Leave an invoice in review or rejected without an NFS-e.

        Autorização: alteração no livro e escrita do caixa da nota.
        Erros: NotFound; Forbidden; Conflict("stale_revision") ou ("invalid_transition").
        Efeitos: a nota fica descartada; nada é excluído.
        """
        row = _invoice(actor, invoice_id, write=True)
        _check_revision(row, expected_revision)
        if row.status not in (Invoice.Status.IN_REVIEW, Invoice.Status.REJECTED):
            raise Conflict("invalid_transition")
        services.move(row, Invoice.Status.DISCARDED)
        return invoice_info(row)

    @service_method(read_only=False, since="0.4.0")
    def retry_cancellation(self, *, actor: Any, invoice_id: UUID, expected_revision: int) -> InvoiceInfo:
        """Try again the cancellation the issuer refused (after the clinic solves the reason).

        Autorização: alteração no livro e escrita do caixa da nota.
        Erros: NotFound; Forbidden; Conflict("stale_revision") ou ("invalid_transition").
        Efeitos: a nota volta a esperar o cancelamento e um job o pede de novo.
        """
        row = _invoice(actor, invoice_id, write=True)
        _check_revision(row, expected_revision)
        if row.status != Invoice.Status.CANCEL_REFUSED:
            raise Conflict("invalid_transition")
        services.move(row, Invoice.Status.CANCEL_PENDING, attempts=row.attempts + 1, last_error="")
        jobs.enqueue_cancel(actor, row)
        return invoice_info(row)

    @service_method(read_only=False, since="0.4.0")
    def replace(
        self,
        *,
        actor: Any,
        invoice_id: UUID,
        expected_revision: int,
        reason: str,
        payer_name: str,
        payer_document: str,
        description: str,
        reason_text: str = "",
        idempotency_key: str,
    ) -> InvoiceInfo:
        """Replace an issued NFS-e by a new one with the payer and the description corrected (#204).

        The new invoice is of the same payment, amount and competence, and is sent as any other: a
        new DPS number, with the layout's ``subst`` group (the old one's access key, ``reason`` as
        ``cMotivo`` and ``reason_text`` as ``xMotivo``, required with "99"). When the issuer
        authorizes it, the old one becomes "replaced" and points to it; a rejection leaves the old
        one issued and the new one "rejected" with the issuer's code (the municipality's deadline
        included), to send again or discard.
        Autorização: alteração no livro e escrita do caixa da nota.
        Erros: NotFound; Forbidden; InvalidInput por campo (nunca com o valor);
        Conflict("stale_revision"), ("not_issued") para nota não emitida, ou
        ("replacement_pending") quando outra substituição da nota está a caminho.
        Efeitos: cria a nota substituta na fila e um job a envia; a antiga só muda quando a nova
        sai. A mesma chave devolve a substituta já criada.
        """
        row = _invoice(actor, invoice_id, write=True)
        _key(idempotency_key)
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-nfse:replace:{row.pk}:{idempotency_key}")
        existing = Invoice.objects.filter(pk=sysid).first()
        if existing is not None:
            return invoice_info(existing)
        _check_revision(row, expected_revision)
        if row.status != Invoice.Status.ISSUED:
            raise Conflict("not_issued")
        values = _replacement_values(payer_name, payer_document, description, reason, reason_text)
        pending = Invoice.objects.filter(replaces=row, status__in=services.OPEN_REPLACEMENT)
        if pending.exists():
            raise Conflict("replacement_pending")
        replacement = Invoice(
            sysid=sysid,
            organization_id=row.organization_id,
            book_id=row.book_id,
            emitter_id=row.emitter_id,
            payment_id=row.payment_id,
            charge_id=row.charge_id,
            desk_id=row.desk_id,
            patient_id=row.patient_id,
            status=Invoice.Status.QUEUED,
            environment=row.environment,
            amount=row.amount,
            paid_at=row.paid_at,
            competence=row.competence,
            charge_code=row.charge_code,
            provider_cnpj=row.provider_cnpj,
            replaces=row,
            **values,
        )
        try:
            with transaction.atomic():
                replacement.save()
        except (IntegrityError, ValidationError):  # Another replacement won the race.
            raise Conflict("replacement_pending") from None
        jobs.enqueue_emit(actor, replacement)
        return invoice_info(replacement)

    @service_method(read_only=True, since="0.4.0")
    def danfse(self, *, actor: Any, invoice_id: UUID) -> DanfseInfo:
        """What the DANFSe of an issued invoice prints (NT 008), from its authorized XML.

        Autorização: leitura do livro e do caixa da nota.
        Erros: NotFound; Conflict("not_issued") para nota sem NFS-e.
        Efeitos: nenhum.
        """
        row = _invoice(actor, invoice_id)
        if not row.nfse_xml:
            raise Conflict("not_issued")
        root = dps.parse(row.nfse_xml)
        paths = (
            ("Número da NFS-e", ("infNFSe", "nNFSe")),
            ("Data e hora da emissão", ("infNFSe", "dhProc")),
            ("Local de emissão", ("infNFSe", "xLocEmi")),
            ("Local da prestação", ("infNFSe", "xLocPrestacao")),
            ("Município de incidência do ISSQN", ("infNFSe", "xLocIncid")),
            ("Emitente", ("emit", "xNome")),
            ("CNPJ do emitente", ("emit", "CNPJ")),
            ("Inscrição municipal", ("emit", "IM")),
            ("Código de tributação nacional", ("cServ", "cTribNac")),
            ("Descrição do código", ("infNFSe", "xTribNac")),
            ("NBS", ("cServ", "cNBS")),
            ("Discriminação do serviço", ("cServ", "xDescServ")),
            ("Chave da NFS-e substituída", ("subst", "chSubstda")),
            ("Tomador", ("toma", "xNome")),
            ("CPF do tomador", ("toma", "CPF")),
            ("CNPJ do tomador", ("toma", "CNPJ")),
            ("Valor do serviço", ("vServPrest", "vServ")),
            ("Base de cálculo do ISSQN", ("valores", "vBC")),
            ("Alíquota aplicada do ISSQN", ("valores", "pAliqAplic")),
            ("ISSQN apurado", ("valores", "vISSQN")),
            ("Valor líquido", ("valores", "vLiq")),
            ("CST do IBS/CBS", ("IBSCBS", "valores", "trib", "CST")),
            ("Classificação tributária do IBS/CBS", ("IBSCBS", "valores", "trib", "cClassTrib")),
        )
        fields = tuple((gettext(label), dps.find(root, *path)) for label, path in paths)
        url = f"https://www.nfse.gov.br/ConsultaPublica/?tpc=1&chave={row.access_key}"
        return DanfseInfo(invoice_info(row), tuple(item for item in fields if item[1]), url)

    # ---------------------------------------------------------------- month

    @service_method(read_only=True, since="0.4.0")
    def month_report(self, *, actor: Any, year: int, month: int, with_file: bool = True) -> MonthReport:
        """The month's NFS-e for the accountant (#16): the totals and the ZIP of the authorized XMLs.

        The month is the issuance's, in the practice's zone; a cancellation keeps the invoice in its
        month, marked, and a replaced one stays in its month, out of the totals (its replacement counts). The file is named after the emitter's CNPJ and the month, never a person.
        ``with_file=False`` leaves the ZIP out, for a page that only shows the totals. What is still
        to issue is counted by the month of the payment.
        Autorização: leitura do livro e do caixa de cada nota.
        Erros: NotFound; InvalidInput para mês inválido.
        Efeitos: nenhum.
        """
        from django.db.models import Count, Q, Sum

        start, end = _month_window(actor, year, month)
        zone = start.tzinfo
        visible = _visible(actor)
        lines, content = _fiscal_lines(_fiscal_rows(visible, start, end), zone, with_file=with_file)
        status = Invoice.Status
        waiting = (
            visible.filter(
                status__in=(status.IN_REVIEW, status.QUEUED, status.REJECTED),
                competence__gte=start.date(),
                competence__lt=end.date(),
            )
            .order_by()
            .aggregate(count=Count("pk"), total=Sum("amount"), rejected=Count("pk", filter=Q(status=status.REJECTED)))
        )
        emitter = Emitter.objects.filter(book=_book(actor)).first()
        cnpj = emitter.cnpj if emitter is not None else "00000000000000"
        issued = [line for line in lines if line.status == "emitida"]
        cancelled = [line for line in lines if line.status == "cancelada"]
        return MonthReport(
            year,
            month,
            len(issued),
            len(cancelled),
            sum(line.amount for line in issued),
            sum(line.amount for line in cancelled),
            f"nfse-{cnpj}-{year:04d}-{month:02d}.zip",
            base64.b64encode(content).decode("ascii"),
            waiting["count"] or 0,
            int(waiting["total"] or 0),
            waiting["rejected"] or 0,
        )

    @service_method(read_only=True, since="0.6.0")
    def period_invoices(self, *, actor: Any, start: date, end: date) -> PeriodInvoices:
        """How many NFS-e of the days ``start`` to ``end`` are in the file, and how many are still missing (#231).

        Autorização: leitura do livro e do caixa de cada nota.
        Erros: NotFound sem livro legível; InvalidInput para período invertido ou de mais de um ano.
        Efeitos: nenhum.
        """
        from django.db.models import Count, Q

        from skeleton.access.policies import authorized_queryset

        first, last = _period_window(actor, start, end)
        status = Invoice.Status
        paid = Q(competence__gte=start, competence__lte=end)
        found = (
            _visible(actor)
            .order_by()
            .aggregate(
                fiscal=Count(
                    "pk", filter=Q(status__in=services.FISCAL_STATUSES, issued_at__gte=first, issued_at__lt=last)
                ),
                to_send=Count("pk", filter=paid & Q(status__in=(status.IN_REVIEW, status.QUEUED))),
                rejected=Count("pk", filter=paid & Q(status=status.REJECTED)),
            )
        )
        notices = authorized_queryset(PaymentNotice, user=actor, action="read").filter(
            book=_book(actor), status=PaymentNotice.Status.NEW, created_at__gte=first, created_at__lt=last
        )
        return PeriodInvoices(**found, to_review=notices.count())

    @service_method(read_only=True, since="0.6.0")
    def period_file(self, *, actor: Any, start: date, end: date) -> PeriodFile:
        """The ZIP of the NFS-e issued in the days ``start`` to ``end``: the file of ``month_report``, for a period (#231).

        The same XMLs and the same spreadsheet of the month, for the finance that closes a period; up to
        31 days, as a month.
        Autorização: leitura do livro e do caixa de cada nota, a de ``month_report``.
        Erros: NotFound sem livro legível; InvalidInput para período invertido ou de mais de 31 dias.
        Efeitos: nenhum.
        """
        first, last = _period_window(actor, start, end)
        if (end - start).days >= 31:
            raise InvalidInput({"end": [gettext("O arquivo leva até 31 dias.")]})
        lines, content = _fiscal_lines(_fiscal_rows(_visible(actor), first, last), first.tzinfo, with_file=True)
        return PeriodFile(
            f"nfse-{start.isoformat()}-a-{end.isoformat()}.zip",
            len(lines),
            base64.b64encode(content).decode("ascii"),
        )
