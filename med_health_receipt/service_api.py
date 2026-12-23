"""Service API of the Receita Saúde app: the book, the issuers' settings, the review of payments and the receipts.

Authorization (``docs/spec.md``): the book is the container (``read``/``update``). A receipt is also
restricted to who reads the cash desk of its payment (``FinanceService.desks``) or is its
professional (``SchedulingService.my_professional``). Changing a professional's settings, approving,
exporting a batch or registering the issuance asks for ``update`` on the book and, besides it, to be
that professional or to write a cash desk.

Personal data (names, CPFs) is in the receipt DTO for the pages of who reads it, and never in an
event, a log, an error, a URL or a file name.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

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

from . import returns, services
from .models import HealthReceipt, HealthReceiptBook, IssuerSettings, PaymentNotice

APP_LABEL = "med_health_receipt"
BOOK_TABLE = "med_health_receipt.healthreceiptbook"
RECEIPT_TABLE = "med_health_receipt.healthreceipt"
REVIEW_LIMIT = 200
PAGE_SIZE = 25
PERIOD_MAX_DAYS = 366
# The receipts of a file are read whole, this many at a time.
READ_SIZE = 500

__all__ = [
    "BatchFile",
    "BatchInfo",
    "BookInfo",
    "HealthReceiptService",
    "IssuerSettingsInfo",
    "MonthSummary",
    "MonthlyReport",
    "PendingReceipts",
    "PeriodReceipts",
    "ProfessionalMonth",
    "ReceiptInfo",
    "ReceiptPage",
    "ReturnEntry",
    "ReturnMatch",
    "ReturnProblem",
    "ReturnReading",
    "ReviewResult",
]


# --------------------------------------------------------------------------------------- DTOs


@dataclass(frozen=True, slots=True)
class BookInfo:
    sysid: UUID
    name: str
    writable: bool
    revision: int


@dataclass(frozen=True, slots=True)
class IssuerSettingsInfo:
    sysid: UUID
    professional_id: UUID
    enabled: bool
    mode: str
    default_description: str
    occupation: str
    starts_on: date
    revision: int
    registration: str = ""


@dataclass(frozen=True, slots=True)
class ReceiptInfo:
    """A receipt as its readers see it; it carries personal data (names, CPFs) for the pages only."""

    sysid: UUID
    payment_id: UUID
    charge_id: UUID
    charge_code: str
    desk_id: UUID
    patient_id: UUID
    professional_id: UUID
    status: str
    mode: str
    amount: int
    paid_at: datetime
    method: str
    issuer_name: str
    issuer_cpf: str
    issuer_council: str
    payer_name: str
    payer_cpf: str
    beneficiary_name: str
    beneficiary_cpf: str
    description: str
    protocol: str
    issued_at: datetime | None
    batch_key: str
    last_error: str
    revision: int


@dataclass(frozen=True, slots=True)
class ReviewResult:
    """How many payment notices the review turned into receipts, left without one, or could not read."""

    created: int
    skipped: int
    unreadable: int
    remaining: int


@dataclass(frozen=True, slots=True)
class BatchFile:
    """The Carnê-Leão Web batch file of one professional: never named after a person."""

    batch_key: str
    filename: str
    content: str
    receipt_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class MonthlyReport:
    """The receipts of one professional in one month (#83): counts by situation and the amounts."""

    professional_id: UUID
    year: int
    month: int
    counts: tuple[tuple[str, int], ...]
    issued_total: int
    received_total: int
    receipts: tuple[ReceiptInfo, ...]


@dataclass(frozen=True, slots=True)
class ReceiptPage:
    """One page of a list of receipts, with the count and the total of the whole list."""

    items: tuple[ReceiptInfo, ...]
    total: int
    amount: int
    page: int
    pages: int


@dataclass(frozen=True, slots=True)
class PendingReceipts:
    """What waits for a person: receipts to approve and to issue, cancellations to register and payments to review."""

    to_approve: int
    to_issue: int
    to_cancel: int
    amount: int
    to_review: int


@dataclass(frozen=True, slots=True)
class BatchInfo:
    """A batch file whose receipts still wait for their numbers."""

    batch_key: str
    professional_id: UUID
    receipts: int
    amount: int


@dataclass(frozen=True, slots=True)
class ReturnEntry:
    """The number of one receipt, for ``register_return``; ``expected_revision`` is the one of the reading."""

    receipt_id: UUID
    protocol: str
    expected_revision: int


@dataclass(frozen=True, slots=True)
class ReturnMatch:
    """A line of the Carnê-Leão Web list and the receipt it belongs to."""

    line: int
    protocol: str
    receipt: ReceiptInfo


@dataclass(frozen=True, slots=True)
class ReturnProblem:
    """A line left out, by its number in the file and a code: never its content."""

    line: int
    reason: str


@dataclass(frozen=True, slots=True)
class ReturnReading:
    """What the list says, before anything is written (#266).

    ``registered`` counts the lines whose number is already on a receipt; ``missing`` are the receipts of
    the same batches the list does not bring.
    """

    matches: tuple[ReturnMatch, ...]
    problems: tuple[ReturnProblem, ...]
    registered: int
    missing: tuple[ReceiptInfo, ...]


@dataclass(frozen=True, slots=True)
class ProfessionalMonth:
    """The receipts of one professional paid in a month: how many, issued, still to issue and to cancel."""

    professional_id: UUID
    receipts: int
    issued: int
    to_issue: int
    to_cancel: int
    total: int


@dataclass(frozen=True, slots=True)
class MonthSummary:
    """The month of every professional the actor reads, and the sums of them all (#231)."""

    year: int
    month: int
    professionals: tuple[ProfessionalMonth, ...]
    receipts: int
    issued: int
    to_issue: int
    to_cancel: int
    total: int


@dataclass(frozen=True, slots=True)
class PeriodReceipts:
    """How many receipts a period has, for who closes the month (#231): counts only, never an amount or a person.

    By the day of the payment; ``receipts`` leaves out the discarded and cancelled ones, ``to_issue`` waits
    for the number of the official app and ``to_cancel`` for its cancellation; ``to_review`` are the payments
    registered in the period that nobody turned into a receipt yet. ``professionals`` have receipts in it, and
    ``set_aside`` are the discarded and cancelled ones of theirs, which the file of the month lists as well.
    """

    receipts: int
    to_issue: int
    to_cancel: int
    to_review: int
    set_aside: int
    professionals: tuple[UUID, ...]


def receipt_info(row: HealthReceipt) -> ReceiptInfo:
    return ReceiptInfo(
        row.pk,
        row.payment_id,
        row.charge_id,
        row.charge_code,
        row.desk_id,
        row.patient_id,
        row.professional_id,
        row.status,
        row.mode,
        row.amount,
        as_utc(row.paid_at),
        row.method,
        row.issuer_name,
        row.issuer_cpf,
        row.issuer_council,
        row.payer_name,
        row.payer_cpf,
        row.beneficiary_name,
        row.beneficiary_cpf,
        row.description,
        row.protocol,
        as_utc(row.issued_at) if row.issued_at else None,
        row.batch_key,
        row.last_error,
        row.revision,
    )


def settings_info(row: IssuerSettings) -> IssuerSettingsInfo:
    return IssuerSettingsInfo(
        row.pk,
        row.professional_id,
        row.enabled,
        row.mode,
        row.default_description,
        row.occupation,
        row.starts_on,
        row.revision,
        row.registration,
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


def _book(actor: Any, *, write: bool = False) -> HealthReceiptBook:
    """The organization's book: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        found = authorized_queryset(HealthReceiptBook, user=actor, action="update" if write else "read").first()
        if found is None and write and authorized_queryset(HealthReceiptBook, user=actor, action="read").exists():
            raise Forbidden()
    except PermissionDenied:
        # Without the table permission (a profile the manifest does not reach), the book does not exist.
        raise NotFound() from None
    if found is None:
        raise NotFound()
    return found


def _writable(actor: Any, book: HealthReceiptBook) -> bool:
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        return authorized_queryset(HealthReceiptBook, user=actor, action="update").filter(pk=book.pk).exists()
    except PermissionDenied:  # Who only reads the table is refused, not given an empty list.
        return False


def _my_professional_id(actor: Any) -> UUID | None:
    from applications.med_scheduling.service_api import SchedulingService

    mine = SchedulingService().my_professional(actor=actor)
    return mine.sysid if mine is not None else None


def _desks(actor: Any) -> tuple[set[UUID], set[UUID]]:
    """The cash desks the actor reads and those it writes, by the finance service."""
    from applications.med_finance.service_api import FinanceService

    try:
        desks = FinanceService().desks(actor=actor)
    except (NotFound, Forbidden):
        return set(), set()
    return {desk.sysid for desk in desks}, {desk.sysid for desk in desks if desk.writable}


def _visible(actor: Any) -> Any:
    """The receipts the actor reads: the book's, of a readable desk or of the actor as professional."""
    from django.db.models import Q

    from skeleton.access.policies import authorized_queryset

    book = _book(actor)
    readable, _writable = _desks(actor)
    condition = Q(desk_id__in=readable)
    mine = _my_professional_id(actor)
    if mine is not None:
        condition |= Q(professional_id=mine)
    return authorized_queryset(HealthReceipt, user=actor, action="read").filter(condition, book=book)


def _read_all(rows: Any) -> tuple[ReceiptInfo, ...]:
    """Every receipt of ``rows``, oldest payment first: a file or a total is never made from a part of them."""
    from django.db.models import Q

    found: list[ReceiptInfo] = []
    rest = rows.order_by("paid_at", "sysid")
    while True:
        page = list(rest[:READ_SIZE])
        found.extend(receipt_info(row) for row in page)
        if len(page) < READ_SIZE:
            return tuple(found)
        last = page[-1]
        rest = rows.filter(Q(paid_at__gt=last.paid_at) | Q(paid_at=last.paid_at, sysid__gt=last.pk)).order_by(
            "paid_at", "sysid"
        )


def _manages(actor: Any, professional_id: UUID) -> bool:
    """Whether the actor acts for the professional: it is the professional, or it writes a cash desk."""
    if _my_professional_id(actor) == professional_id:
        return True
    _readable, writable = _desks(actor)
    return bool(writable)


def _registrable(actor: Any) -> Any:
    """The visible receipts whose issuance the actor may register: ``_manages`` for many at once."""
    rows = _visible(actor)
    _readable, writable = _desks(actor)
    return rows if writable else rows.filter(professional_id=_my_professional_id(actor))


def _without_number(rows: Any) -> Any:
    """The receipts the Receita may have issued and nobody registered: to issue, in a batch or reversed since."""
    status = HealthReceipt.Status
    return rows.filter(status__in=(status.PENDING, status.SENT, status.CANCEL_PENDING), protocol="")


def _return_text(code: str) -> str:
    """Why the list was not read, for the person: never a piece of its content."""
    texts = {
        "empty": gettext("O arquivo não tem nenhum recibo."),
        "too_large": gettext("O arquivo passa de 2 MB ou de 5.000 linhas."),
        "not_csv": gettext("Envie o arquivo de texto (CSV) que o Carnê-Leão Web baixou, sem converter."),
        "no_number": gettext(
            "O arquivo não traz número de recibo. Escolha a lista de recibos gerados, não o lote nem as linhas com erro."
        ),
    }
    return texts.get(code, gettext("O arquivo não pôde ser lido."))


def _receipt(actor: Any, receipt_id: object, *, write: bool = False, lock: bool = False) -> HealthReceipt:
    rows = _visible(actor)
    if lock:
        rows = rows.select_for_update()
    row = rows.filter(pk=as_uuid(receipt_id, field="receipt_id")).first()
    if row is None:
        raise NotFound()
    if write:
        _book(actor, write=True)
        if not _manages(actor, row.professional_id):
            raise Forbidden()
    return row


def _professional(actor: Any, professional_id: object) -> Any:
    from applications.med_scheduling.service_api import SchedulingService

    return SchedulingService().professional(
        actor=actor, professional_id=as_uuid(professional_id, field="professional_id")
    )


def _zone(actor: Any) -> Any:
    """The clinic's zone: outside a page (the REST API) the active one is the server's (#257)."""
    from zoneinfo import ZoneInfo

    from applications.med_patients.service_api import clinic_timezone

    return ZoneInfo(clinic_timezone(actor=actor).name)


def _month(year: object, month: object) -> tuple[date, date]:
    """The first day of the month and of the next one; ``InvalidInput`` otherwise."""
    if type(year) is not int or type(month) is not int or not 1 <= month <= 12 or not 2024 <= year <= 2100:
        raise InvalidInput({"month": [gettext("Informe o mês e o ano.")]})
    return date(year, month, 1), date(year + (month == 12), month % 12 + 1, 1)


def _day_start(actor: Any, day: date) -> datetime:
    return datetime.combine(day, datetime.min.time(), tzinfo=_zone(actor))


# ------------------------------------------------------------------------------------ service


class HealthReceiptService(ServiceAPI):
    """The Receita Saúde receipts of the payments of individuals, from the payment to the issuance."""

    app_label = APP_LABEL

    # ---------------------------------------------------------------- book

    @service_method(read_only=False, since="0.1.0")
    def setup(
        self,
        *,
        actor: Any,
        writer_group_ids: tuple[UUID, ...] = (),
        reader_group_ids: tuple[UUID, ...] = (),
        idempotency_key: str,
    ) -> BookInfo:
        """Create the organization's book of receipts and share it with groups.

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
        if not has_table_permission(HealthReceiptBook, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-health-receipt:book:{organization}:{idempotency_key}")
        existing = HealthReceiptBook.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up")
            return BookInfo(existing.pk, existing.name, True, existing.revision)
        book = HealthReceiptBook(
            sysid=sysid,
            organization_id=organization,
            owner_id=actor.pk,
            visibility="private",
            name=gettext("Receita Saúde"),
        )
        book.save()
        for group, actions in groups.items():
            for action in actions:
                access.grant_record_access(
                    actor=actor, table_key=BOOK_TABLE, record_id=book.pk, action=action, group_id=group
                )
        return BookInfo(book.pk, book.name, True, book.revision)

    @service_method(read_only=True, since="0.1.0")
    def book(self, *, actor: Any) -> BookInfo:
        """The organization's book, and whether the actor writes it.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível (inclusive antes do ``setup``).
        Efeitos: nenhum.
        """
        book = _book(actor)
        return BookInfo(book.pk, book.name, _writable(actor, book), book.revision)

    @service_method(read_only=True, since="0.1.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has the book, for the clinic setup assistant.

        Autorização: nenhuma além do contexto (só diz se existe).
        Erros: nenhum além do contrato.
        Efeitos: nenhum.
        """
        return HealthReceiptBook.objects.exists()

    # ---------------------------------------------------------------- settings

    @service_method(read_only=True, since="0.1.0")
    def issuer_settings(self, *, actor: Any) -> tuple[IssuerSettingsInfo, ...]:
        """The issuance settings of every professional, for who reads the book.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        from skeleton.access.policies import authorized_queryset

        book = _book(actor)
        rows = authorized_queryset(IssuerSettings, user=actor, action="read").filter(book=book)
        return tuple(settings_info(row) for row in rows.order_by("created_at", "sysid"))

    @service_method(read_only=False, since="0.1.0")
    def configure(
        self,
        *,
        actor: Any,
        professional_id: UUID,
        enabled: bool,
        mode: str,
        starts_on: date,
        default_description: str = "",
        occupation: str = "",
        registration: str | None = None,
        expected_revision: int | None = None,
    ) -> IssuerSettingsInfo:
        """Create or change the issuance settings of a professional (#78), with CAS on a change.

        Without settings (or with ``enabled`` false) no payment of the professional gets a receipt;
        ``mode`` "review" leaves every new receipt "in_review". ``occupation`` defaults from the council.
        ``registration`` (0.8.0) goes in the batch file, for who has more than one active; ``None`` keeps it.
        Autorização: alteração no livro e ser o profissional ou escrever um caixa; leitura do profissional.
        Erros: NotFound; Forbidden; InvalidInput; Conflict("stale_revision") ou ("settings_exist") quando
        já há configuração e ``expected_revision`` falta.
        Efeitos: grava a configuração; nada já criado muda.
        """
        from skeleton.access.policies import authorized_queryset, require_parent_action

        book = _book(actor, write=True)
        professional = _professional(actor, professional_id)
        if not _manages(actor, professional.sysid):
            raise Forbidden()
        errors: dict[str, list[str]] = {}
        if type(enabled) is not bool:
            errors["enabled"] = [gettext("Informe se a emissão está ligada.")]
        if mode not in IssuerSettings.Mode.values:
            errors["mode"] = [gettext("Escolha o modo de emissão.")]
        if not isinstance(starts_on, date) or isinstance(starts_on, datetime):
            errors["starts_on"] = [gettext("Informe a data de início.")]
        if not isinstance(default_description, str) or len(default_description.strip()) > 200:
            errors["default_description"] = [gettext("Use até 200 caracteres.")]
        occupation = occupation or services.COUNCIL_OCCUPATIONS.get(professional.council, "225")
        if occupation not in services.OCCUPATIONS:
            errors["occupation"] = [gettext("Escolha a ocupação do Carnê-Leão.")]
        if registration is not None and (
            not isinstance(registration, str)
            or len(registration.strip()) > services.REGISTRATION_LENGTH
            or services.plain_cell(registration) != registration.strip()
        ):
            errors["registration"] = [gettext("Use até 15 caracteres, sem ponto e vírgula nem aspas.")]
        if errors:
            raise InvalidInput(errors)
        values = {
            "enabled": enabled,
            "mode": mode,
            "starts_on": starts_on,
            "default_description": default_description.strip(),
            "occupation": occupation,
        }
        if registration is not None:
            values["registration"] = registration.strip()
        current = (
            authorized_queryset(IssuerSettings, user=actor, action="update")
            .select_for_update()
            .filter(book=book, professional_id=professional.sysid)
            .first()
        )
        if current is None:
            require_parent_action(IssuerSettings, book, user=actor, action="create")
            row = IssuerSettings(
                organization_id=book.organization_id, book=book, professional_id=professional.sysid, **values
            )
            try:
                with transaction.atomic():
                    row.save()
            except IntegrityError:
                raise Conflict("settings_exist") from None
            return settings_info(row)
        if expected_revision is None:
            raise Conflict("settings_exist")
        _check_revision(current, expected_revision)
        changed = {name for name, value in values.items() if getattr(current, name) != value}
        for name in changed:
            setattr(current, name, values[name])
        if changed:
            current.save(update_fields=changed)
        return settings_info(current)

    # ---------------------------------------------------------------- review of payments

    @service_method(read_only=True, since="0.1.0")
    def notices_to_review(self, *, actor: Any) -> int:
        """How many payments wait for the review that makes their receipts.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        from skeleton.access.policies import authorized_queryset

        book = _book(actor)
        rows = authorized_queryset(PaymentNotice, user=actor, action="read")
        return rows.filter(book=book, status=PaymentNotice.Status.NEW).count()

    @service_method(read_only=False, since="0.1.0")
    def review_payments(self, *, actor: Any, limit: int = REVIEW_LIMIT) -> ReviewResult:
        """Turn the payments the finance announced into receipts, as the actor reads their fiscal data (#79).

        The finance's event carries only identifiers and its consumer runs without an actor; here
        ``FinanceService.fiscal_data`` is read as the actor, and each payment gets a receipt
        ("pending", or "in_review" in review mode) or a reason code. A payment of a cash desk the
        actor does not read is left for someone who reads it.
        Autorização: alteração no livro; a leitura do caixa e da agenda de cada pagamento.
        Erros: NotFound; Forbidden; InvalidInput para ``limit`` fora de 1–200.
        Efeitos: cria recibos e marca os avisos conferidos; nada sai em evento.
        """
        from applications.med_finance.service_api import FinanceService
        from applications.med_scheduling.service_api import SchedulingService

        if type(limit) is not int or not 1 <= limit <= REVIEW_LIMIT:
            raise InvalidInput({"limit": [gettext("Use de 1 a 200.")]})
        book, zone = _book(actor, write=True), _zone(actor)
        finance, scheduling = FinanceService(), SchedulingService()
        settings = {row.professional_id: row for row in IssuerSettings.objects.filter(book=book)}
        created = skipped = unreadable = 0
        for notice in services.open_notices(book, limit):
            try:
                data = finance.fiscal_data(actor=actor, payment_id=notice.payment_id)
                charge = finance.charge(actor=actor, charge_id=notice.charge_id).charge
            except (NotFound, Forbidden):
                unreadable += 1
                continue
            professional = None
            if data.appointment_id is not None:
                try:
                    appointment = scheduling.appointment(actor=actor, appointment_id=data.appointment_id).appointment
                    if appointment.professional_id is not None:
                        professional = scheduling.professional(actor=actor, professional_id=appointment.professional_id)
                except (NotFound, Forbidden):
                    professional = None
            setting = settings.get(professional.sysid) if professional is not None else None
            reason = services.ineligibility(
                data, professional, setting, timezone.localtime(data.received_at, zone).date()
            )
            with transaction.atomic():
                if reason:
                    notice.status, notice.reason = PaymentNotice.Status.SKIPPED, reason
                    notice.save(update_fields={"status", "reason"})
                    skipped += 1
                    continue
                payer_cpf = services.digits(data.payer_document)
                beneficiary_cpf = services.digits(data.beneficiary_document)
                review = setting.mode == IssuerSettings.Mode.REVIEW
                HealthReceipt(
                    organization_id=book.organization_id,
                    book=book,
                    payment_id=data.payment_id,
                    charge_id=data.charge_id,
                    desk_id=data.desk_id,
                    patient_id=charge.patient_id,
                    professional_id=professional.sysid,
                    status=HealthReceipt.Status.IN_REVIEW if review else HealthReceipt.Status.PENDING,
                    mode=setting.mode,
                    amount=data.amount,
                    paid_at=data.received_at,
                    method=data.method,
                    charge_code=data.charge_code,
                    issuer_name=professional.display_name[:200],
                    issuer_cpf=services.digits(professional.tax_id),
                    issuer_council=data.professional_council[:80],
                    payer_name=data.payer_name[:200],
                    payer_cpf=payer_cpf,
                    beneficiary_name=data.beneficiary_name[:200],
                    beneficiary_cpf=beneficiary_cpf if services.is_cpf(beneficiary_cpf) else "",
                    description=(setting.default_description or data.description)[:500],
                ).save()
                notice.status = PaymentNotice.Status.DONE
                notice.save(update_fields={"status"})
                created += 1
        remaining = PaymentNotice.objects.filter(book=book, status=PaymentNotice.Status.NEW).count()
        return ReviewResult(created, skipped, unreadable, remaining)

    # ---------------------------------------------------------------- receipts

    @service_method(read_only=True, since="0.1.0")
    def receipts(
        self,
        *,
        actor: Any,
        statuses: tuple[str, ...] = (),
        professional_id: UUID | None = None,
        start: date | None = None,
        end: date | None = None,
        limit: int = 200,
    ) -> tuple[ReceiptInfo, ...]:
        """The receipts the actor reads, oldest payment first, filtered by situation, professional and payment day.

        Autorização: leitura do livro e do caixa do pagamento, ou ser o profissional do recibo.
        Erros: NotFound sem livro legível; InvalidInput para filtro inválido.
        Efeitos: nenhum.
        """
        rows = _visible(actor)
        if not isinstance(statuses, tuple) or any(item not in HealthReceipt.Status.values for item in statuses):
            raise InvalidInput({"statuses": [gettext("Situação desconhecida.")]})
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise InvalidInput({"limit": [gettext("Use de 1 a 1000.")]})
        if statuses:
            rows = rows.filter(status__in=statuses)
        if professional_id is not None:
            rows = rows.filter(professional_id=as_uuid(professional_id, field="professional_id"))
        if start is not None:
            rows = rows.filter(paid_at__gte=_day_start(actor, start))
        if end is not None:
            rows = rows.filter(paid_at__lt=_day_start(actor, end))
        return tuple(receipt_info(row) for row in rows.order_by("paid_at", "sysid")[:limit])

    @service_method(read_only=True, since="0.6.0")
    def receipt_page(
        self,
        *,
        actor: Any,
        statuses: tuple[str, ...],
        professional_id: UUID | None = None,
        query: str = "",
        page: int = 1,
        page_size: int = PAGE_SIZE,
    ) -> ReceiptPage:
        """One page of the receipts in ``statuses``, of one professional or of all, searched by the payer (#231).

        ``query`` looks for the payer's name or CPF and the receipt's number.
        Autorização: a de ``receipts``.
        Erros: NotFound sem livro legível; InvalidInput para situação, profissional, busca (até 100
        caracteres) ou página inválidos.
        Efeitos: nenhum.
        """
        from django.core.exceptions import ValidationError
        from django.db.models import Count, Sum

        from skeleton.service_api import search_queryset

        if (
            not isinstance(statuses, tuple)
            or not statuses
            or any(item not in HealthReceipt.Status.values for item in statuses)
        ):
            raise InvalidInput({"statuses": [gettext("Situação desconhecida.")]})
        if type(page) is not int or page < 1 or type(page_size) is not int or not 1 <= page_size <= 200:
            raise InvalidInput({"page": [gettext("Página inválida.")]})
        if not isinstance(query, str) or len(query) > 100:
            raise InvalidInput({"query": [gettext("Use até 100 caracteres.")]})
        rows = _visible(actor).filter(status__in=statuses).order_by("-paid_at", "-sysid")
        if professional_id is not None:
            rows = rows.filter(professional_id=as_uuid(professional_id, field="professional_id"))
        if query.strip():
            try:
                rows = search_queryset(
                    rows, fields=("payer_name", "payer_cpf", "protocol"), term=query, config="simple"
                )
            except ValidationError:
                raise InvalidInput({"query": [gettext("Revise o texto da busca.")]}) from None
        found = rows.order_by().aggregate(total=Count("pk"), amount=Sum("amount"))
        total = found["total"] or 0
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        items = tuple(receipt_info(row) for row in rows[(page - 1) * page_size : page * page_size])
        return ReceiptPage(items, total, int(found["amount"] or 0), page, pages)

    @service_method(read_only=True, since="0.6.0")
    def pending(self, *, actor: Any) -> PendingReceipts:
        """How much waits for a person among the receipts the actor reads (#231).

        Autorização: a de ``receipts``.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        from django.db.models import Count, Q, Sum

        status = HealthReceipt.Status
        to_issue = Q(status__in=(status.PENDING, status.SENT))
        found = (
            _visible(actor)
            .order_by()
            .aggregate(
                to_approve=Count("pk", filter=Q(status=status.IN_REVIEW)),
                to_issue=Count("pk", filter=to_issue),
                to_cancel=Count("pk", filter=Q(status=status.CANCEL_PENDING)),
                amount=Sum("amount", filter=to_issue | Q(status=status.IN_REVIEW)),
            )
        )
        return PendingReceipts(
            **{name: int(value or 0) for name, value in found.items()}, to_review=self.notices_to_review(actor=actor)
        )

    @service_method(read_only=True, since="0.1.0")
    def receipt(self, *, actor: Any, receipt_id: UUID) -> ReceiptInfo:
        """One receipt.

        Autorização: a de ``receipts``.
        Erros: NotFound para recibo inexistente, de outra organização ou ilegível.
        Efeitos: nenhum.
        """
        return receipt_info(_receipt(actor, receipt_id))

    @service_method(read_only=True, since="0.1.0")
    def receipts_for_charge(self, *, actor: Any, charge_id: UUID) -> tuple[ReceiptInfo, ...]:
        """The receipts of a charge's payments, for the panel of the charge.

        Autorização: a de ``receipts``; sem livro legível, nenhum.
        Erros: nenhum além do contrato.
        Efeitos: nenhum.
        """
        try:
            rows = _visible(actor)
        except NotFound:
            return ()
        rows = rows.filter(charge_id=as_uuid(charge_id, field="charge_id"))
        return tuple(receipt_info(row) for row in rows.order_by("paid_at", "sysid"))

    @service_method(read_only=False, since="0.1.0")
    def approve(self, *, actor: Any, receipt_id: UUID, expected_revision: int) -> ReceiptInfo:
        """Approve a receipt "in_review": it becomes "pending", ready for the batch file (#78).

        Autorização: alteração no livro e ser o profissional do recibo ou escrever um caixa.
        Erros: NotFound; Forbidden; Conflict("stale_revision") ou ("invalid_transition").
        Efeitos: muda a situação.
        """
        row = _receipt(actor, receipt_id, write=True, lock=True)
        _check_revision(row, expected_revision)
        if row.status != HealthReceipt.Status.IN_REVIEW:
            raise Conflict("invalid_transition")
        return receipt_info(services.move(row, HealthReceipt.Status.PENDING))

    @service_method(read_only=False, since="0.1.0")
    def register_issuance(self, *, actor: Any, receipt_id: UUID, protocol: str, expected_revision: int) -> ReceiptInfo:
        """Register that the receipt was issued in the official app, with its number (#80), with CAS.

        From "pending" or "sent" (a batch file imported) to "issued", with who registered it and when;
        from "cancel_pending" back to "issued" when the cancellation could not be done.
        Autorização: alteração no livro e ser o profissional do recibo ou escrever um caixa.
        Erros: NotFound; Forbidden; InvalidInput para protocolo vazio ou longo; Conflict("stale_revision")
        ou ("invalid_transition").
        Efeitos: muda a situação e guarda o protocolo.
        """
        if not isinstance(protocol, str) or not protocol.strip() or len(protocol.strip()) > 80:
            raise InvalidInput({"protocol": [gettext("Informe o número do recibo, com até 80 caracteres.")]})
        row = _receipt(actor, receipt_id, write=True, lock=True)
        _check_revision(row, expected_revision)
        return receipt_info(
            services.move(
                row,
                HealthReceipt.Status.ISSUED,
                protocol=protocol.strip(),
                issued_at=row.issued_at or timezone.now(),
                issued_by=row.issued_by or actor.pk,
                last_error="",
            )
        )

    @service_method(read_only=False, since="0.1.0")
    def register_cancellation(self, *, actor: Any, receipt_id: UUID, expected_revision: int) -> ReceiptInfo:
        """Register that a receipt "cancel_pending" was cancelled in the official app (#82), with CAS.

        Autorização: alteração no livro e ser o profissional do recibo ou escrever um caixa.
        Erros: NotFound; Forbidden; Conflict("stale_revision") ou ("invalid_transition").
        Efeitos: muda a situação para "cancelled".
        """
        row = _receipt(actor, receipt_id, write=True, lock=True)
        _check_revision(row, expected_revision)
        if row.status != HealthReceipt.Status.CANCEL_PENDING:
            raise Conflict("invalid_transition")
        return receipt_info(services.move(row, HealthReceipt.Status.CANCELLED, cancelled_at=timezone.now()))

    # ---------------------------------------------------------------- batch file (ADR 2)

    @service_method(read_only=False, since="0.1.0")
    def export_batch(self, *, actor: Any, professional_id: UUID, year: int) -> BatchFile:
        """The Carnê-Leão Web batch file of the professional's pending receipts paid in ``year`` (ADR 2).

        Up to 1,000 receipts, oldest first; each becomes "sent" with the batch's key. The file is
        named after the batch key, never after a person.
        Autorização: alteração no livro e ser o profissional ou escrever um caixa; leitura dos recibos.
        Erros: NotFound; Forbidden; InvalidInput para ano inválido; Conflict("nothing_to_send").
        Efeitos: muda a situação dos recibos do lote.
        """
        from skeleton.access.policies import authorized_queryset

        professional = as_uuid(professional_id, field="professional_id")
        if type(year) is not int or not 2024 <= year <= 2100:
            raise InvalidInput({"year": [gettext("Informe o ano dos pagamentos.")]})
        book = _book(actor, write=True)
        if not _manages(actor, professional):
            raise Forbidden()
        zone = _zone(actor)
        start, end = datetime(year, 1, 1, tzinfo=zone), datetime(year + 1, 1, 1, tzinfo=zone)
        rows = list(
            _visible(actor)
            .select_for_update()
            .filter(
                professional_id=professional, status=HealthReceipt.Status.PENDING, paid_at__gte=start, paid_at__lt=end
            )
            .order_by("paid_at", "sysid")[: services.BATCH_LIMIT]
        )
        if not rows:
            raise Conflict("nothing_to_send")
        setting = (
            authorized_queryset(IssuerSettings, user=actor, action="read")
            .filter(book=book, professional_id=professional)
            .first()
        )
        occupation = setting.occupation if setting is not None else "225"
        key = f"L{timezone.localtime(timezone=zone).strftime('%Y%m%d%H%M%S')}{uuid.uuid4().hex[:4]}"
        lines = [
            services.BatchLine(
                paid_on=timezone.localtime(row.paid_at, zone).date(),
                occupation=occupation,
                amount=row.amount,
                description=row.description,
                payer_cpf=row.payer_cpf,
                beneficiary_cpf=row.beneficiary_cpf or row.payer_cpf,
                professional_cpf=row.issuer_cpf,
                registration=setting.registration if setting is not None else "",
            )
            for row in rows
        ]
        for row in rows:
            services.move(row, HealthReceipt.Status.SENT, batch_key=key, attempts=row.attempts + 1)
        return BatchFile(key, f"receita-saude-{key}.csv", services.batch_csv(lines), tuple(row.pk for row in rows))

    @service_method(read_only=True, since="0.6.0")
    def open_batches(self, *, actor: Any) -> tuple[BatchInfo, ...]:
        """The batch files whose receipts still wait for their numbers, newest first (#231), up to 50.

        They are the ones ``undo_batch`` can take back.
        Autorização: a de ``receipts``.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        from django.db.models import Count, Sum

        rows = (
            _visible(actor)
            .filter(status=HealthReceipt.Status.SENT)
            .exclude(batch_key="")
            .order_by()
            .values("batch_key", "professional_id")
            .annotate(receipts=Count("pk"), total=Sum("amount"))
            .order_by("-batch_key", "professional_id")
        )
        return tuple(
            BatchInfo(row["batch_key"], row["professional_id"], row["receipts"], int(row["total"])) for row in rows[:50]
        )

    @service_method(read_only=False, since="0.1.0")
    def undo_batch(self, *, actor: Any, professional_id: UUID, batch_key: str) -> int:
        """Put the receipts of a batch that was not imported back to "pending"; return how many.

        Autorização: alteração no livro e ser o profissional ou escrever um caixa.
        Erros: NotFound; Forbidden; InvalidInput para chave inválida.
        Efeitos: só os recibos ainda "sent" daquele lote voltam a "pending".
        """
        professional = as_uuid(professional_id, field="professional_id")
        batch_key = _key(batch_key, field="batch_key")
        _book(actor, write=True)
        if not _manages(actor, professional):
            raise Forbidden()
        rows = list(
            _visible(actor)
            .select_for_update()
            .filter(professional_id=professional, batch_key=batch_key, status=HealthReceipt.Status.SENT)
        )
        for row in rows:
            services.move(row, HealthReceipt.Status.PENDING, batch_key="")
        return len(rows)

    # ---------------------------------------------------------------- the list the Carnê-Leão Web gives back (ADR 3)

    @service_method(read_only=True, since="0.8.0")
    def read_return(self, *, actor: Any, data: bytes) -> ReturnReading:
        """Read the list of receipts the Carnê-Leão Web downloads after a batch is imported (#266).

        Each line goes to the receipt still without a number that has its day, amount and CPFs, among those
        the actor may register; what is not certain is left out with a code. ``register_return`` writes it.
        Autorização: alteração no livro; cada recibo pede ser o profissional dele ou escrever um caixa.
        Erros: NotFound; Forbidden; InvalidInput para arquivo vazio, grande demais, ilegível ou sem número.
        Efeitos: nenhum; o arquivo não é guardado.
        """
        from datetime import timedelta

        if not isinstance(data, bytes):
            raise InvalidInput({"data": [_return_text("not_csv")]})
        _book(actor, write=True)
        try:
            lines = returns.read(data)
        except returns.UnreadableReturn as error:
            raise InvalidInput({"data": [_return_text(error.code)]}) from None
        days = [day for line in lines for day in line.days]
        if not days:
            raise InvalidInput({"data": [_return_text("empty")]})
        zone = _zone(actor)
        rows = _registrable(actor).filter(
            paid_at__gte=_day_start(actor, min(days)), paid_at__lt=_day_start(actor, max(days) + timedelta(days=1))
        )
        numbers = set(rows.exclude(protocol="").values_list("protocol", flat=True))
        fresh = tuple(line for line in lines if line.protocol not in numbers)
        waiting = {row.pk: row for row in _without_number(rows).order_by("paid_at", "sysid")}
        expected = [
            returns.Expected(
                key=row.pk,
                paid_on=timezone.localtime(row.paid_at, zone).date(),
                amount=row.amount,
                professional_cpf=row.issuer_cpf,
                payer_cpf=row.payer_cpf,
                beneficiary_cpf=row.beneficiary_cpf or row.payer_cpf,
                description=row.description,
            )
            for row in waiting.values()
        ]
        found, problems = returns.match(fresh, expected)
        chosen = {item.key for item in found}
        batches = {waiting[key].batch_key for key in chosen} - {""}
        return ReturnReading(
            tuple(ReturnMatch(item.line, item.protocol, receipt_info(waiting[item.key])) for item in found),
            tuple(ReturnProblem(item.line, item.reason) for item in problems),
            len(lines) - len(fresh),
            tuple(receipt_info(row) for key, row in waiting.items() if row.batch_key in batches and key not in chosen),
        )

    @service_method(read_only=False, since="0.8.0")
    def register_return(self, *, actor: Any, entries: tuple[ReturnEntry, ...]) -> int:
        """Write the numbers of ``read_return``, all of them or none; return how many receipts got theirs.

        "pending" and "sent" become "issued". A receipt whose payment was reversed meanwhile keeps the
        number and stays "cancel_pending": it still has to be cancelled in the official app.
        Autorização: a de ``register_issuance``, em cada recibo.
        Erros: NotFound; Forbidden; InvalidInput para lista vazia, longa, repetida ou número inválido;
        Conflict("stale_revision"), ("invalid_transition") ou ("number_used") se outro recibo já tem o número.
        Efeitos: guarda os números e muda a situação dos recibos.
        """
        if (
            not isinstance(entries, tuple)
            or not 1 <= len(entries) <= returns.MAX_LINES
            or not all(isinstance(item, ReturnEntry) for item in entries)
        ):
            raise InvalidInput({"entries": [gettext("Informe os recibos e os números.")]})
        wanted = {as_uuid(item.receipt_id, field="receipt_id"): item for item in entries}
        if len(wanted) != len(entries) or len({item.protocol for item in entries}) != len(entries):
            raise InvalidInput({"entries": [gettext("Cada recibo tem um número só dele.")]})
        for item in entries:
            if not isinstance(item.protocol, str) or returns.receipt_number(item.protocol) != item.protocol:
                raise InvalidInput({"protocol": [gettext("Informe o número como está no recibo: 000.000.00.00000.")]})
        _book(actor, write=True)
        found = {row.pk: row for row in _visible(actor).select_for_update().filter(pk__in=wanted).order_by("sysid")}
        if len(found) != len(wanted):
            raise NotFound()
        if _registrable(actor).filter(pk__in=wanted).count() != len(wanted):
            raise Forbidden()
        if HealthReceipt.objects.filter(protocol__in=[item.protocol for item in entries]).exists():
            raise Conflict("number_used")
        now = timezone.now()
        for key, row in found.items():
            _check_revision(row, wanted[key].expected_revision)
            values = {
                "protocol": wanted[key].protocol,
                "issued_at": row.issued_at or now,
                "issued_by": row.issued_by or actor.pk,
            }
            if row.status == HealthReceipt.Status.CANCEL_PENDING and not row.protocol:
                for name, value in values.items():
                    setattr(row, name, value)
                row.save(update_fields=set(values))
            elif row.status in (HealthReceipt.Status.PENDING, HealthReceipt.Status.SENT):
                services.move(row, HealthReceipt.Status.ISSUED, last_error="", **values)
            else:
                raise Conflict("invalid_transition")
        return len(found)

    # ---------------------------------------------------------------- report

    @service_method(read_only=True, since="0.1.0")
    def monthly_report(self, *, actor: Any, professional_id: UUID, year: int, month: int) -> MonthlyReport:
        """The professional's receipts paid in the month (#83): counts by situation, issued and received totals.

        ``received_total`` is what was received from individuals: every receipt not discarded nor cancelled.
        Autorização: a de ``receipts`` (o profissional vê os seus; quem lê o caixa, os do caixa).
        Erros: NotFound; InvalidInput para mês inválido.
        Efeitos: nenhum.
        """
        start, end = _month(year, month)
        receipts = _read_all(
            _visible(actor).filter(
                professional_id=as_uuid(professional_id, field="professional_id"),
                paid_at__gte=_day_start(actor, start),
                paid_at__lt=_day_start(actor, end),
            )
        )
        counts = {status: 0 for status in HealthReceipt.Status.values}
        for row in receipts:
            counts[row.status] += 1
        excluded = (HealthReceipt.Status.DISCARDED, HealthReceipt.Status.CANCELLED)
        return MonthlyReport(
            as_uuid(professional_id, field="professional_id"),
            year,
            month,
            tuple(counts.items()),
            sum(row.amount for row in receipts if row.status == HealthReceipt.Status.ISSUED),
            sum(row.amount for row in receipts if row.status not in excluded),
            receipts,
        )

    @service_method(read_only=True, since="0.6.0")
    def month_summary(self, *, actor: Any, year: int, month: int, professional_id: UUID | None = None) -> MonthSummary:
        """The receipts paid in the month by professional, and the sums of all of them (#231).

        ``to_issue`` is what is in review, pending or in a batch; ``to_cancel`` what was reversed and
        still has to be cancelled in the official app; ``total`` leaves out the discarded and cancelled.
        Autorização: a de ``receipts``: cada pessoa vê só os profissionais cujos recibos lê.
        Erros: NotFound; InvalidInput para mês inválido.
        Efeitos: nenhum.
        """
        from django.db.models import Count, Q, Sum

        start, end = _month(year, month)
        status = HealthReceipt.Status
        rows = (
            _visible(actor)
            .filter(paid_at__gte=_day_start(actor, start), paid_at__lt=_day_start(actor, end))
            .exclude(status__in=(status.DISCARDED, status.CANCELLED))
        )
        if professional_id is not None:
            rows = rows.filter(professional_id=as_uuid(professional_id, field="professional_id"))
        found = (
            rows.order_by()
            .values("professional_id")
            .annotate(
                receipts=Count("pk"),
                issued=Sum("amount", filter=Q(status=status.ISSUED)),
                to_issue=Sum(
                    "amount", filter=Q(status__in=(status.IN_REVIEW, status.PENDING, status.SENT, status.REJECTED))
                ),
                to_cancel=Sum("amount", filter=Q(status=status.CANCEL_PENDING)),
                total=Sum("amount"),
            )
            .order_by("professional_id")
        )
        lines = tuple(
            ProfessionalMonth(
                row["professional_id"],
                row["receipts"],
                *(int(row[name] or 0) for name in ("issued", "to_issue", "to_cancel", "total")),
            )
            for row in found
        )
        sums = (
            sum(getattr(line, name) for line in lines)
            for name in ("receipts", "issued", "to_issue", "to_cancel", "total")
        )
        return MonthSummary(year, month, lines, *sums)

    @service_method(read_only=True, since="0.6.0")
    def period_receipts(self, *, actor: Any, start: date, end: date) -> PeriodReceipts:
        """How many receipts of the payments of the days ``start`` to ``end`` there are, and how many still wait (#231).

        Autorização: a de ``receipts``.
        Erros: NotFound sem livro legível; InvalidInput para período invertido ou de mais de um ano.
        Efeitos: nenhum.
        """
        from datetime import timedelta

        from django.db.models import Count, Q

        from skeleton.access.policies import authorized_queryset

        if type(start) is not date or type(end) is not date or not 0 <= (end - start).days <= PERIOD_MAX_DAYS:
            raise InvalidInput({"start": [gettext("Informe um período válido, de até um ano.")]})
        first, last = _day_start(actor, start), _day_start(actor, end + timedelta(days=1))
        status = HealthReceipt.Status
        waiting = (status.IN_REVIEW, status.PENDING, status.SENT, status.REJECTED)
        aside = Q(status__in=(status.DISCARDED, status.CANCELLED))
        found = list(
            _visible(actor)
            .filter(paid_at__gte=first, paid_at__lt=last)
            .order_by()
            .values("professional_id")
            .annotate(
                receipts=Count("pk", filter=~aside),
                set_aside=Count("pk", filter=aside),
                to_issue=Count("pk", filter=Q(status__in=waiting)),
                to_cancel=Count("pk", filter=Q(status=status.CANCEL_PENDING)),
            )
            .order_by("professional_id")
        )
        notices = authorized_queryset(PaymentNotice, user=actor, action="read").filter(
            book=_book(actor), status=PaymentNotice.Status.NEW, created_at__gte=first, created_at__lt=last
        )
        return PeriodReceipts(
            *(sum(row[name] for row in found) for name in ("receipts", "to_issue", "to_cancel")),
            notices.count(),
            sum(row["set_aside"] for row in found if row["receipts"]),
            tuple(row["professional_id"] for row in found if row["receipts"]),
        )

    @service_method(read_only=True, since="0.6.0")
    def period_receipt_lines(self, *, actor: Any, start: date, end: date) -> tuple[ReceiptInfo, ...]:
        """Every receipt of the payments of the days ``start`` to ``end``, by professional and payment (#231).

        The lines of the month report's file for a period of up to 31 days, never a part of them:
        ``receipts`` plus ``set_aside`` of ``period_receipts``.
        Autorização: a de ``receipts``.
        Erros: NotFound sem livro legível; InvalidInput para período invertido ou de mais de 31 dias.
        Efeitos: nenhum.
        """
        from datetime import timedelta

        professionals = self.period_receipts(actor=actor, start=start, end=end).professionals
        if (end - start).days >= 31:
            raise InvalidInput({"end": [gettext("O arquivo leva até 31 dias.")]})
        rows = _visible(actor).filter(
            paid_at__gte=_day_start(actor, start), paid_at__lt=_day_start(actor, end + timedelta(days=1))
        )
        return tuple(line for item in professionals for line in _read_all(rows.filter(professional_id=item)))
