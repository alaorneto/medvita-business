"""InsuranceService: the operators, their TUSS price tables, the patient's cards and the TISS guides.

The contract of the suite: keyword-only methods with ``actor``, frozen DTOs, ``expected_revision``
on changes, ``idempotency_key`` on creations. The finance (who bills) writes the book
(``InsuranceBook``) and the reception reads it; the patient, the cards, the appointment and the
charges are read and made through the services of Medvita Core, never their tables. Money is in
integer centavos.

A completed appointment paid by a health plan reaches the app by the schedule's event, whose
consumer runs without an actor: it creates the guide and issues it at once, reading the card the
appointment was booked by (``PatientService.coverage``), copying it into the guide with the
operator, the procedure and the price, and making the charge with this app as its origin
(``FinanceService.create_charge_by_origin``). What cannot be completed stays pending with its
reason; ``issue_guides``, run by the person who bills, is the retry by the same path (ADR 1).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

from django.db import transaction
from django.db.models import Case, F, Value, When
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

from . import services
from .models import Guide, InsuranceBook, Operator, PriceItem, PriceTable, TussProcedure

APP_LABEL = "med_insurance"
BOOK_TABLE = "med_insurance.insurancebook"
GUIDE_SEQUENCE = "med_insurance.guide"
ISSUE_LIMIT = 50
# ``issue_guides`` looks at up to ``SCAN_FACTOR`` times its limit (at most ``SCAN_MAX``) of pending guides.
SCAN_FACTOR = 10
SCAN_MAX = 200
MAX_AMOUNT = 100_000_000


# ------------------------------------------------------------------------------------ DTOs


@dataclass(frozen=True, slots=True)
class BookInfo:
    sysid: UUID
    name: str
    writable: bool
    revision: int


@dataclass(frozen=True, slots=True)
class OperatorInput:
    """An operator: the ANS registration (6 digits), the name, the CNPJ and the payment term in days."""

    ans_code: str
    name: str
    cnpj: str
    payment_days: int = 30


@dataclass(frozen=True, slots=True)
class OperatorInfo:
    sysid: UUID
    ans_code: str
    name: str
    cnpj: str
    payment_days: int
    is_active: bool
    revision: int


@dataclass(frozen=True, slots=True)
class PriceTableInfo:
    """A price table of an operator; an empty ``plan_name`` serves every plan of it."""

    sysid: UUID
    operator_id: UUID
    name: str
    plan_name: str
    is_active: bool
    items: int
    revision: int


@dataclass(frozen=True, slots=True)
class PriceItemInfo:
    sysid: UUID
    table_id: UUID
    code: str
    term: str
    amount: int
    revision: int


@dataclass(frozen=True, slots=True)
class PriceTableDetail:
    table: PriceTableInfo
    items: tuple[PriceItemInfo, ...]


@dataclass(frozen=True, slots=True)
class ProcedureInfo:
    """A procedure of the global TUSS table."""

    code: str
    term: str
    version: str
    listed: bool
    valid_from: date | None
    valid_until: date | None


@dataclass(frozen=True, slots=True)
class CardInfo:
    """A health plan card of the patient, kept by Medvita Core, and the operator of this app it goes to.

    ``operator_id`` and ``operator_name`` are empty when no registered operator matches the card or
    the actor does not read the book (``linked`` says whether the book was read).
    """

    coverage_id: UUID
    insurer_name: str
    insurer_code: str
    plan_name: str
    card_number: str
    holder_name: str
    valid_until: date | None
    is_primary: bool
    operator_id: UUID | None
    operator_name: str
    linked: bool


@dataclass(frozen=True, slots=True)
class GuideInfo:
    """A guide; ``status`` is pending, issued or discarded, ``reason`` why a pending one waits.

    ``council_code`` is the TISS ``conselhoProfissional`` (06 CRM...) and ``council_state`` the UF in letters.
    """

    sysid: UUID
    appointment_id: UUID
    patient_id: UUID
    kind: str
    status: str
    reason: str
    number: str
    performed_on: date
    procedure_code: str
    procedure_term: str
    operator_id: UUID | None
    operator_name: str
    card_number: str
    plan_name: str
    professional_name: str
    council_code: str
    council_number: str
    council_state: str
    amount: int
    charge_id: UUID | None
    issued_at: datetime | None
    revision: int


@dataclass(frozen=True, slots=True)
class IssueResult:
    """What ``issue_guides`` did: guides issued, still pending with a reason, unreadable, and left over."""

    issued: int
    waiting: int
    unreadable: int
    remaining: int


# ------------------------------------------------------------------------------------ helpers


def _key(value: object, field_name: str = "idempotency_key") -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 200:
        raise InvalidInput({field_name: [gettext("Use uma chave de 1 a 200 caracteres.")]})
    return value


def _check_revision(row: Any, expected_revision: object) -> None:
    if type(expected_revision) is not int or expected_revision < 1:
        raise InvalidInput({"expected_revision": [gettext("Informe a revisão inteira do registro.")]})
    if row.revision != expected_revision:
        raise Conflict("stale_revision")


def _context_actor() -> Any:
    from django.contrib.auth import get_user_model

    from skeleton.tenancy.context import current_context

    context = current_context()
    if context.actor is None:
        return None
    return get_user_model().objects.filter(pk=context.actor).first()


def _today() -> date:
    from applications.med_patients.service_api import clinic_today

    return clinic_today(actor=_context_actor())


def _sysid(actor: Any, kind: str, key: str) -> UUID:
    from skeleton.tenancy.context import current_context

    organization = current_context().organization_id
    return uuid.uuid5(uuid.NAMESPACE_URL, f"med-insurance:{kind}:{organization}:{actor.pk}:{_key(key)}")


def _queryset(model: type, actor: Any, action: str = "read") -> Any:
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        return authorized_queryset(model, user=actor, action=action)
    except PermissionDenied:
        return model.objects.none()


def _book(actor: Any, *, write: bool = False) -> InsuranceBook:
    """The organization's book: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    found = _queryset(InsuranceBook, actor, "update" if write else "read").first()
    if found is None and write and _queryset(InsuranceBook, actor).exists():
        raise Forbidden()
    if found is None:
        raise NotFound()
    return found


def _row(actor: Any, model: type, sysid: object, field_name: str, *, write: bool = False, lock: bool = False) -> Any:
    book = _book(actor, write=write)
    rows = _queryset(model, actor)
    if lock:
        rows = rows.select_for_update()
    if model is PriceItem:
        row = rows.filter(pk=as_uuid(sysid, field=field_name), table__book=book).first()
    else:
        row = rows.filter(pk=as_uuid(sysid, field=field_name), book=book).first()
    if row is None:
        raise NotFound()
    return row


def _text(value: object, field_name: str, limit: int, *, required: bool = True) -> str:
    if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
        raise InvalidInput({field_name: [gettext("Use até %(n)s caracteres.") % {"n": limit}]})
    return " ".join(value.split())


def _amount(value: object) -> int:
    if type(value) is not int or not 1 <= value <= MAX_AMOUNT:
        raise InvalidInput({"amount": [gettext("Informe um valor maior que zero.")]})
    return value


def _terms(codes: set[str]) -> dict[str, str]:
    return dict(TussProcedure.objects.filter(code__in=codes).values_list("code", "term"))


def _term_views(codes: set[str]) -> dict[str, services.TermView]:
    return {
        row.code: services.TermView(row.term, row.valid_from, row.valid_until)
        for row in TussProcedure.objects.filter(code__in=codes)
    }


def operator_info(row: Operator) -> OperatorInfo:
    return OperatorInfo(row.pk, row.ans_code, row.name, row.cnpj, row.payment_days, row.is_active, row.revision)


def table_info(row: PriceTable) -> PriceTableInfo:
    count = PriceItem.objects.filter(table=row).count()
    return PriceTableInfo(row.pk, row.operator_id, row.name, row.plan_name, row.is_active, count, row.revision)


def guide_info(row: Guide, operators: dict[UUID, str] | None = None) -> GuideInfo:
    if operators is not None:
        operator_name = operators.get(row.operator_id, "") if row.operator_id else ""
    else:
        operator_name = row.operator.name if row.operator_id else ""
    return GuideInfo(
        row.pk,
        row.appointment_id,
        row.patient_id,
        row.kind,
        row.status,
        row.reason,
        row.number,
        row.performed_on,
        row.procedure_code,
        row.procedure_term,
        row.operator_id,
        operator_name,
        row.card_number,
        row.plan_name,
        row.professional_name,
        row.council_code,
        row.council_number,
        row.council_state,
        row.amount,
        row.charge_id,
        as_utc(row.issued_at) if row.issued_at else None,
        row.revision,
    )


def _operator_data(data: object) -> tuple[str, str, str, int]:
    if not isinstance(data, OperatorInput):
        raise InvalidInput({"data": [gettext("Informe a operadora.")]})
    ans = services.digits(data.ans_code if isinstance(data.ans_code, str) else "")
    if not services.is_ans_code(ans):
        raise InvalidInput({"ans_code": [gettext("O registro ANS tem 6 dígitos.")]})
    name = _text(data.name, "name", 120)
    cnpj = services.digits(data.cnpj if isinstance(data.cnpj, str) else "")
    if not services.is_cnpj(cnpj):
        raise InvalidInput({"cnpj": [gettext("Informe um CNPJ válido.")]})
    if type(data.payment_days) is not int or not 0 <= data.payment_days <= 180:
        raise InvalidInput({"payment_days": [gettext("Use de 0 a 180 dias.")]})
    return ans, name, cnpj, data.payment_days


def _views(book: InsuranceBook) -> tuple[list[services.OperatorView], list[services.TableView]]:
    """The active operators and tables of the book, with their prices, as the assembly takes them."""
    operators = [
        services.OperatorView(row.pk, row.ans_code, row.name, row.cnpj, row.payment_days)
        for row in Operator.objects.filter(book=book, is_active=True)
    ]
    prices: dict[UUID, dict[str, int]] = {}
    for table_id, code, amount in PriceItem.objects.filter(
        table__book=book, table__is_active=True, table__operator__is_active=True
    ).values_list("table_id", "code", "amount"):
        prices.setdefault(table_id, {})[code] = amount
    tables = [
        services.TableView(row.pk, row.operator_id, row.plan_key, prices.get(row.pk, {}))
        for row in PriceTable.objects.filter(book=book, is_active=True)
    ]
    return operators, tables


_NO_PROFESSIONAL = {"professional_name": "", "council_code": "", "council_number": "", "council_state": ""}


def _professional(actor: Any, professional_id: UUID | None) -> dict[str, str]:
    """The professional's name and council as the guide keeps them, read as ``actor``; empty if unreadable."""
    from applications.med_scheduling.service_api import SchedulingService

    if professional_id is None:
        return dict(_NO_PROFESSIONAL)
    try:
        info = SchedulingService().professional(actor=actor, professional_id=professional_id)
    except (NotFound, Forbidden):
        return dict(_NO_PROFESSIONAL)
    number = (info.council_number or "")[:20]
    return {
        "professional_name": info.display_name[:200],
        "council_code": services.council_code(info.council) if number else "",
        "council_number": number,
        "council_state": (info.council_state or "")[:2].upper() if number else "",
    }


def fill_councils(actor: Any, book: InsuranceBook, guide_ids: tuple[UUID, ...] | None = None) -> int:
    """Copy the council into the issued guides that lack it, read as ``actor`` (the consumer cannot read it).

    Only the professional's name, code, number and UF change: the rest of an issued guide is frozen.
    ``guide_ids`` narrows it to those guides (a batch); otherwise up to ``SCAN_MAX`` of the book.
    """
    rows = Guide.objects.filter(book=book, status=Guide.Status.ISSUED, council_number="", professional_id__isnull=False)
    if guide_ids is not None:
        rows = rows.filter(pk__in=guide_ids)
    found = 0
    cache: dict[UUID, dict[str, str]] = {}
    for guide_id, professional_id in list(rows.values_list("pk", "professional_id")[:SCAN_MAX]):
        if professional_id not in cache:
            cache[professional_id] = _professional(actor, professional_id)
        values = cache[professional_id]
        if not values["council_number"]:
            continue
        Guide.objects.filter(pk=guide_id, council_number="").update(**values)
        found += 1
    return found


def _charge(actor: Any, row: Guide, result: services.Assembly) -> UUID:
    """The operator's charge of the guide, at the default desk, by the origin ``guide:<sysid>``: made once."""
    from applications.med_finance.service_api import ChargeItemInput, FinanceService

    finance = FinanceService()
    items = (
        ChargeItemInput(code=result.procedure_code, description=result.procedure_term[:200], unit_amount=result.amount),
    )
    common = {
        "patient_id": row.patient_id,
        "items": items,
        "payer_name": result.operator.name,
        "payer_document": result.operator.cnpj,
        "due_date": _today() + timedelta(days=result.operator.payment_days),
        "origin_app": APP_LABEL,
        "origin_key": f"guide:{row.pk}",
        "note": gettext("Convênio %(name)s") % {"name": result.operator.name},
    }
    if actor is None:
        return finance.create_charge_by_origin(actor=None, **common).sysid
    return finance.create_charge(actor=actor, idempotency_key=f"guide-{row.pk}", **common).charge.sysid


def complete_guide(
    guide_id: UUID,
    *,
    actor: Any,
    coverage: Any,
    professional: dict[str, str],
    views: tuple[list[services.OperatorView], list[services.TableView]],
) -> str:
    """Issue one pending guide, or record why it waits: the one path of the consumer and of ``issue_guides``.

    ``actor`` is ``None`` for the consumer (system context; the charge by
    ``create_charge_by_origin``) or the person who bills; ``coverage`` the card the appointment was
    booked by, read by the caller, or ``None``. Returns "issued", "done" (no longer pending) or the
    reason. A refusal of the Finance runs in a savepoint and becomes the reason: it never breaks the
    caller's transaction nor makes the consumer retry.
    """
    from skeleton.service_api.sequences import SequenceService

    with transaction.atomic():
        row = Guide.objects.select_for_update().filter(pk=guide_id).first()
        if row is None or row.status != Guide.Status.PENDING:
            return "done"
        operators, tables = views
        result = services.assemble(
            procedure_code=row.procedure_code,
            performed_on=row.performed_on,
            coverage=coverage,
            operators=operators,
            tables=tables,
            terms=_term_views({row.procedure_code}),
        )
        row.tried_at = timezone.now()
        if not isinstance(result, str):
            try:
                with transaction.atomic():
                    charge_id = _charge(actor, row, result)
            except (InvalidInput, NotFound, Forbidden):
                result = "finance_refused"
            except Conflict as error:
                result = f"finance:{error.code}"[:40]
        if isinstance(result, str):
            row.reason = result
            row.save(update_fields={"reason", "tried_at"})
            return result
        values = {
            "status": Guide.Status.ISSUED,
            "reason": "",
            "tried_at": row.tried_at,
            "kind": result.kind,
            "number": row.number or SequenceService().next_number(actor=actor, key=GUIDE_SEQUENCE).formatted,
            "operator_id": result.operator.sysid,
            "coverage_id": result.coverage_id,
            "card_number": result.card_number,
            "plan_name": result.plan_name[:120],
            "card_valid_until": result.card_valid_until,
            "procedure_term": result.procedure_term,
            **{key: value for key, value in professional.items() if value or not getattr(row, key)},
            "amount": result.amount,
            "charge_id": charge_id,
            "issued_at": timezone.now(),
            "issued_by": actor.pk if actor is not None else None,
        }
        for field, value in values.items():
            setattr(row, field, value)
        row.save(update_fields=set(values))
        return "issued"


# ------------------------------------------------------------------------------------ service


class InsuranceService(ServiceAPI):
    """Operators, TUSS price tables, the patient's cards and the TISS guides of the clinic."""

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
        """Create the organization's book and give it to the groups chosen.

        Autorização: a capacidade ``access.manage`` e ``create`` na tabela do livro.
        Erros: Forbidden; InvalidInput para chave ou grupos inválidos; Conflict("already_set_up") se
        já existe um livro criado com outra chave.
        Efeitos: cria o livro e concede leitura (e alteração aos que alteram). A mesma chave devolve o já criado.
        """
        from skeleton.access.policies import has_table_permission
        from skeleton.service_api.access import AccessService
        from skeleton.tenancy.context import current_context

        _key(idempotency_key)
        for name, value in (("writer_group_ids", writer_group_ids), ("reader_group_ids", reader_group_ids)):
            if not isinstance(value, tuple) or len(value) > 20:
                raise InvalidInput({name: [gettext("Informe até 20 grupos.")]})
        writers = tuple(dict.fromkeys(as_uuid(item, field="writer_group_ids") for item in writer_group_ids))
        readers = tuple(
            item
            for item in dict.fromkeys(as_uuid(i, field="reader_group_ids") for i in reader_group_ids)
            if item not in writers
        )
        access = AccessService()
        if "access.manage" not in access.capabilities(actor=actor):
            raise Forbidden()
        if not has_table_permission(InsuranceBook, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-insurance:book:{organization}:{idempotency_key}")
        existing = InsuranceBook.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up")
            return BookInfo(existing.pk, existing.name, True, existing.revision)
        book = InsuranceBook(
            sysid=sysid,
            organization_id=organization,
            owner_id=actor.pk,
            visibility="private",
            name=gettext("Convênios"),
        )
        book.save()
        for group, actions in [(item, ("read", "update")) for item in writers] + [
            (item, ("read",)) for item in readers
        ]:
            for action in actions:
                access.grant_record_access(
                    actor=actor, table_key=BOOK_TABLE, record_id=book.pk, action=action, group_id=group
                )
        return BookInfo(book.pk, book.name, True, book.revision)

    @service_method(read_only=True, since="0.4.0")
    def book(self, *, actor: Any) -> BookInfo:
        """The organization's book, and whether the actor writes it.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        book = _book(actor)
        return BookInfo(book.pk, book.name, _queryset(InsuranceBook, actor, "update").exists(), book.revision)

    @service_method(read_only=True, since="0.4.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has its book (the setup step).

        Autorização: vínculo ativo do ator; não revela o livro.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        return InsuranceBook.objects.exists()

    # ---------------------------------------------------------------- TUSS

    @service_method(read_only=True, since="0.4.0")
    def procedures(self, *, actor: Any, codes: tuple[str, ...]) -> tuple[ProcedureInfo, ...]:
        """The TUSS procedures of ``codes`` (up to 200) in the global table, in the order of the table.

        Autorização: vínculo ativo do ator; a tabela é pública, da ANS.
        Erros: InvalidInput para mais de 200 códigos.
        Efeitos: nenhum.
        """
        if not isinstance(codes, tuple) or len(codes) > 200 or not all(isinstance(item, str) for item in codes):
            raise InvalidInput({"codes": [gettext("Informe até 200 códigos.")]})
        rows = TussProcedure.objects.filter(code__in=set(codes))
        return tuple(
            ProcedureInfo(row.code, row.term, row.version, row.listed, row.valid_from, row.valid_until) for row in rows
        )

    @service_method(read_only=True, since="0.4.0")
    def tuss_size(self, *, actor: Any) -> int:
        """How many TUSS procedures the installation has loaded (zero: ``load_insurance_tuss`` not run).

        Autorização: vínculo ativo do ator.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        return TussProcedure.objects.filter(listed=True).count()

    # ---------------------------------------------------------------- operators

    @service_method(read_only=True, since="0.4.0")
    def operators(self, *, actor: Any, active_only: bool = False) -> tuple[OperatorInfo, ...]:
        """The operators of the book, by name.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        book = _book(actor)
        rows = _queryset(Operator, actor).filter(book=book)
        if active_only:
            rows = rows.filter(is_active=True)
        return tuple(operator_info(row) for row in rows)

    @service_method(read_only=True, since="0.4.0")
    def operator(self, *, actor: Any, operator_id: UUID) -> OperatorInfo:
        """One operator.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        return operator_info(_row(actor, Operator, operator_id, "operator_id"))

    @service_method(read_only=False, since="0.4.0")
    def add_operator(self, *, actor: Any, data: OperatorInput, idempotency_key: str) -> OperatorInfo:
        """Register an operator by its ANS registration.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput (registro ANS, nome, CNPJ, prazo);
        Conflict("integrity_conflict") para registro ANS já cadastrado.
        Efeitos: grava a operadora; a mesma chave do mesmo ator devolve a já criada.
        """
        book = _book(actor, write=True)
        sysid = _sysid(actor, "operator", idempotency_key)
        existing = Operator.objects.filter(pk=sysid).first()
        if existing is not None:
            return operator_info(existing)
        ans, name, cnpj, days = _operator_data(data)
        if Operator.objects.filter(book=book, ans_code=ans).exists():
            raise Conflict("integrity_conflict", gettext("Já existe uma operadora com este registro ANS."))
        row = Operator(
            sysid=sysid,
            organization_id=book.organization_id,
            book=book,
            ans_code=ans,
            name=name,
            cnpj=cnpj,
            payment_days=days,
        )
        row.save()
        return operator_info(row)

    @service_method(read_only=False, since="0.4.0")
    def update_operator(
        self, *, actor: Any, operator_id: UUID, data: OperatorInput, is_active: bool, expected_revision: int
    ) -> OperatorInfo:
        """Replace the data of an operator, or turn it off (its guides stay), with CAS.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput; Conflict("stale_revision", "integrity_conflict").
        Efeitos: grava a operadora.
        """
        row = _row(actor, Operator, operator_id, "operator_id", write=True, lock=True)
        _check_revision(row, expected_revision)
        ans, name, cnpj, days = _operator_data(data)
        if type(is_active) is not bool:
            raise InvalidInput({"is_active": [gettext("Diga se a operadora está ativa.")]})
        if Operator.objects.filter(book=row.book, ans_code=ans).exclude(pk=row.pk).exists():
            raise Conflict("integrity_conflict", gettext("Já existe uma operadora com este registro ANS."))
        values = {"ans_code": ans, "name": name, "cnpj": cnpj, "payment_days": days, "is_active": is_active}
        changed = {field for field, value in values.items() if getattr(row, field) != value}
        if changed:
            for field in changed:
                setattr(row, field, values[field])
            row.save(update_fields=changed)
        return operator_info(row)

    # ---------------------------------------------------------------- price tables

    @service_method(read_only=True, since="0.4.0")
    def price_tables(self, *, actor: Any, operator_id: UUID) -> tuple[PriceTableInfo, ...]:
        """The price tables of an operator, the general one (every plan) first.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        operator = _row(actor, Operator, operator_id, "operator_id")
        return tuple(table_info(row) for row in _queryset(PriceTable, actor).filter(operator=operator))

    @service_method(read_only=True, since="0.4.0")
    def price_table(self, *, actor: Any, table_id: UUID) -> PriceTableDetail:
        """A price table with its procedures and values, by TUSS code.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        row = _row(actor, PriceTable, table_id, "table_id")
        items = list(PriceItem.objects.filter(table=row))
        terms = _terms({item.code for item in items})
        return PriceTableDetail(
            table_info(row),
            tuple(
                PriceItemInfo(item.pk, row.pk, item.code, terms.get(item.code, ""), item.amount, item.revision)
                for item in items
            ),
        )

    @service_method(read_only=False, since="0.4.0")
    def add_price_table(
        self, *, actor: Any, operator_id: UUID, name: str, plan_name: str = "", idempotency_key: str
    ) -> PriceTableInfo:
        """A price table of an operator, for one plan (as the patient's card names it) or for every plan.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput; Conflict("integrity_conflict") para outra tabela
        ativa do mesmo plano.
        Efeitos: grava a tabela; a mesma chave do mesmo ator devolve a já criada.
        """
        operator = _row(actor, Operator, operator_id, "operator_id", write=True)
        sysid = _sysid(actor, "table", idempotency_key)
        existing = PriceTable.objects.filter(pk=sysid).first()
        if existing is not None:
            return table_info(existing)
        label = _text(name, "name", 120)
        plan = _text(plan_name, "plan_name", 120, required=False)
        key = services.fold(plan)
        if PriceTable.objects.filter(operator=operator, plan_key=key, is_active=True).exists():
            raise Conflict("integrity_conflict", gettext("A operadora já tem uma tabela ativa para este plano."))
        row = PriceTable(
            sysid=sysid,
            organization_id=operator.organization_id,
            book=operator.book,
            operator=operator,
            name=label,
            plan_name=plan,
            plan_key=key,
        )
        row.save()
        return table_info(row)

    @service_method(read_only=False, since="0.4.0")
    def set_price_table_active(
        self, *, actor: Any, table_id: UUID, active: bool, expected_revision: int
    ) -> PriceTableInfo:
        """Turn a price table off (it stops pricing new guides) or on again, with CAS.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput; Conflict("stale_revision", "integrity_conflict").
        Efeitos: grava a tabela.
        """
        row = _row(actor, PriceTable, table_id, "table_id", write=True, lock=True)
        _check_revision(row, expected_revision)
        if type(active) is not bool:
            raise InvalidInput({"active": [gettext("Diga se a tabela está ativa.")]})
        if active and not row.is_active:
            others = PriceTable.objects.filter(operator=row.operator, plan_key=row.plan_key, is_active=True)
            if others.exclude(pk=row.pk).exists():
                raise Conflict("integrity_conflict", gettext("A operadora já tem uma tabela ativa para este plano."))
        if row.is_active != active:
            row.is_active = active
            row.save(update_fields={"is_active"})
        return table_info(row)

    @service_method(read_only=False, since="0.4.0")
    def add_price(self, *, actor: Any, table_id: UUID, code: str, amount: int, idempotency_key: str) -> PriceItemInfo:
        """The value of a TUSS procedure in a table.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput para código fora da tabela TUSS carregada ou valor;
        Conflict("already_priced") para procedimento já na tabela.
        Efeitos: grava o preço; a mesma chave do mesmo ator devolve o já criado.
        """
        table = _row(actor, PriceTable, table_id, "table_id", write=True)
        sysid = _sysid(actor, "price", idempotency_key)
        existing = PriceItem.objects.filter(pk=sysid).first()
        if existing is not None:
            terms = _terms({existing.code})
            return PriceItemInfo(
                existing.pk, table.pk, existing.code, terms.get(existing.code, ""), existing.amount, existing.revision
            )
        text = services.digits(code if isinstance(code, str) else "")
        procedure = TussProcedure.objects.filter(code=text).first() if services.is_tuss_code(text) else None
        if procedure is None:
            raise InvalidInput({"code": [gettext("Use um código da tabela TUSS carregada (8 dígitos).")]})
        value = _amount(amount)
        if PriceItem.objects.filter(table=table, code=text).exists():
            raise Conflict("already_priced", gettext("O procedimento já está na tabela."))
        row = PriceItem(sysid=sysid, organization_id=table.organization_id, table=table, code=text, amount=value)
        row.save()
        return PriceItemInfo(row.pk, table.pk, row.code, procedure.term, row.amount, row.revision)

    @service_method(read_only=False, since="0.4.0")
    def update_price(self, *, actor: Any, item_id: UUID, amount: int, expected_revision: int) -> PriceItemInfo:
        """Change the value of a procedure in a table, with CAS; issued guides keep the value they had.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput; Conflict("stale_revision").
        Efeitos: grava o preço.
        """
        row = _row(actor, PriceItem, item_id, "item_id", write=True, lock=True)
        _check_revision(row, expected_revision)
        value = _amount(amount)
        if row.amount != value:
            row.amount = value
            row.save(update_fields={"amount"})
        return PriceItemInfo(row.pk, row.table_id, row.code, _terms({row.code}).get(row.code, ""), value, row.revision)

    @service_method(read_only=False, since="0.4.0")
    def remove_price(self, *, actor: Any, item_id: UUID, expected_revision: int) -> None:
        """Take a procedure out of a table (tombstone), with CAS.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("stale_revision").
        Efeitos: exclusão lógica do preço.
        """
        row = _row(actor, PriceItem, item_id, "item_id", write=True, lock=True)
        _check_revision(row, expected_revision)
        row.delete()

    # ---------------------------------------------------------------- the patient's cards

    @service_method(read_only=True, since="0.4.0")
    def patient_cards(self, *, actor: Any, patient_id: UUID) -> tuple[CardInfo, ...]:
        """The health plan cards Medvita Core keeps for the patient, each with the operator it goes to.

        Autorização: leitura do cadastro do paciente (``PatientService.coverages``); a operadora só
        para quem lê o livro.
        Erros: NotFound para paciente ilegível.
        Efeitos: nenhum.
        """
        from applications.med_patients.service_api import PatientService

        rows = PatientService().coverages(actor=actor, patient_id=as_uuid(patient_id, field="patient_id"))
        try:
            book = _book(actor)
        except NotFound:
            book = None
        operators = []
        if book is not None:
            operators = [
                services.OperatorView(row.pk, row.ans_code, row.name, row.cnpj, row.payment_days)
                for row in _queryset(Operator, actor).filter(book=book, is_active=True)
            ]
        cards = []
        for row in rows:
            found = services.operator_for(row, operators) if book is not None else None
            cards.append(
                CardInfo(
                    row.sysid,
                    row.insurer_name,
                    row.insurer_code,
                    row.plan_name,
                    row.card_number,
                    row.holder_name,
                    row.valid_until,
                    row.is_primary,
                    found.sysid if found else None,
                    found.name if found else "",
                    book is not None,
                )
            )
        return tuple(cards)

    # ---------------------------------------------------------------- guides

    @service_method(read_only=True, since="0.4.0")
    def guides(self, *, actor: Any, status: str = "", limit: int = 200) -> tuple[GuideInfo, ...]:
        """The guides of the book, the most recent appointment first, of one ``status`` or all.

        Autorização: leitura do livro.
        Erros: NotFound; InvalidInput para situação desconhecida ou ``limit`` fora de 1–200.
        Efeitos: nenhum.
        """
        if status and status not in Guide.Status.values:
            raise InvalidInput({"status": [gettext("Situação desconhecida.")]})
        if type(limit) is not int or not 1 <= limit <= 200:
            raise InvalidInput({"limit": [gettext("Use de 1 a 200.")]})
        book = _book(actor)
        rows = _queryset(Guide, actor).filter(book=book)
        if status:
            rows = rows.filter(status=status)
        names = dict(Operator.objects.filter(book=book).values_list("sysid", "name"))
        return tuple(guide_info(row, names) for row in rows[:limit])

    @service_method(read_only=True, since="0.4.0")
    def guide(self, *, actor: Any, guide_id: UUID) -> GuideInfo:
        """One guide.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        return guide_info(_row(actor, Guide, guide_id, "guide_id"))

    @service_method(read_only=True, since="0.4.0")
    def appointment_guide(self, *, actor: Any, appointment_id: UUID) -> GuideInfo | None:
        """The guide of an appointment, or ``None``: the operator, the plan and the price it was billed by.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        book = _book(actor)
        row = (
            _queryset(Guide, actor)
            .filter(book=book, appointment_id=as_uuid(appointment_id, field="appointment_id"))
            .first()
        )
        return guide_info(row) if row is not None else None

    @service_method(read_only=True, since="0.4.0")
    def pending_count(self, *, actor: Any) -> int:
        """How many guides wait to be issued.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        book = _book(actor)
        return _queryset(Guide, actor).filter(book=book, status=Guide.Status.PENDING).count()

    @service_method(read_only=False, since="0.4.0")
    def issue_guides(self, *, actor: Any, limit: int = ISSUE_LIMIT) -> IssueResult:
        """Issue again the pending guides the actor can complete, once their cause is fixed (#107).

        The consumer of the completed appointment already tried each guide (ADR 1); this is the
        retry by the person who bills, by the same path (``complete_guide``). For each one, the
        appointment is read as the actor (``SchedulingService.appointment``) for the card it was
        booked by, and the card from ``PatientService.coverages``; the charge is made at the default
        desk with the operator as payer and ``guide:<sysid>`` as origin, so issuing again never makes
        a second one. The queue takes first the guides with no reason, then the least recently
        tried, and scans past those still stuck until ``limit`` are issued or ``SCAN_FACTOR`` times
        ``limit`` (at most ``SCAN_MAX``) were looked at: stuck guides never block the newer ones.
        One whose appointment or patient the actor does not read is left for someone who does. The
        issued guides with no council yet (the consumer cannot read it) get it from
        ``SchedulingService.professional``.
        Autorização: alteração no livro; leitura da consulta e do paciente; alteração no caixa padrão.
        Erros: NotFound; Forbidden; InvalidInput para ``limit`` fora de 1–50.
        Efeitos: emite as guias e cria as contas; a recusa do Financeiro fica na guia como motivo.
        """
        from applications.med_patients.service_api import PatientService
        from applications.med_scheduling.service_api import SchedulingService

        if type(limit) is not int or not 1 <= limit <= ISSUE_LIMIT:
            raise InvalidInput({"limit": [gettext("Use de 1 a 50.")]})
        book = _book(actor, write=True)
        views = _views(book)
        scheduling, patients = SchedulingService(), PatientService()
        queue = (
            Guide.objects.filter(book=book, status=Guide.Status.PENDING)
            .annotate(stuck=Case(When(reason="", then=Value(0)), default=Value(1)))
            .order_by("stuck", F("tried_at").asc(nulls_first=True), "performed_on", "created_at")
            .values_list("pk", "appointment_id", "patient_id")[: min(SCAN_MAX, limit * SCAN_FACTOR)]
        )
        issued = waiting = unreadable = 0
        for guide_id, appointment_id, patient_id in list(queue):
            if issued >= limit:
                break
            try:
                appointment = scheduling.appointment(actor=actor, appointment_id=appointment_id).appointment
                cards = patients.coverages(actor=actor, patient_id=patient_id)
            except (NotFound, Forbidden):
                unreadable += 1
                Guide.objects.filter(pk=guide_id).update(tried_at=timezone.now())
                continue
            coverage = next((card for card in cards if card.sysid == appointment.coverage_id), None)
            professional = _professional(actor, appointment.professional_id)
            outcome = complete_guide(guide_id, actor=actor, coverage=coverage, professional=professional, views=views)
            if outcome == "issued":
                issued += 1
            elif outcome != "done":
                waiting += 1
        fill_councils(actor, book)
        remaining = Guide.objects.filter(book=book, status=Guide.Status.PENDING).count()
        return IssueResult(issued, waiting, unreadable, remaining)

    @service_method(read_only=False, since="0.4.0")
    def discard_guide(self, *, actor: Any, guide_id: UUID, expected_revision: int) -> GuideInfo:
        """Discard a pending guide (the appointment was not to be billed to the health plan), with CAS.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("stale_revision"), Conflict("not_pending") para guia emitida.
        Efeitos: grava a situação; a guia descartada não é emitida.
        """
        row = _row(actor, Guide, guide_id, "guide_id", write=True, lock=True)
        _check_revision(row, expected_revision)
        if row.status != Guide.Status.PENDING:
            raise Conflict("not_pending")
        row.status = Guide.Status.DISCARDED
        row.save(update_fields={"status"})
        return guide_info(row)
