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

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

from django.db import transaction
from django.db.models import Case, F, Value, When
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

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
from .models import (
    Authorization,
    Batch,
    BatchGuide,
    ClinicalIndication,
    EligibilityCheck,
    Gloss,
    Guide,
    GuideReceipt,
    InsuranceBook,
    Operator,
    OperatorWebservice,
    PriceItem,
    PriceTable,
    ProfessionalCode,
    Statement,
    StatementGuide,
    TussProcedure,
)

APP_LABEL = "med_insurance"
BOOK_TABLE = "med_insurance.insurancebook"
GUIDE_SEQUENCE = "med_insurance.guide"
BATCH_SEQUENCE = "med_insurance.batch"
ISSUED_EVENT = "med_insurance.guide_issued"
RECONCILED_EVENT = "med_insurance.guide_reconciled"
# The guide's fields every guide event carries: its state after the change, never the patient,
# the card, the professional, the procedure nor the guide's number (#110).
GUIDE_EVENT_FIELDS = (
    "operator",
    "operator_name",
    "performed_on",
    "kind",
    "status",
    "amount",
    "received_amount",
    "glossed_amount",
)
PAYMENT_METHODS = ("bank_transfer", "pix", "other")
REPORT_SUMS = ("guides", "billed", "received", "glossed", "pending")
ISSUE_LIMIT = 50
# ``issue_guides`` looks at up to ``SCAN_FACTOR`` times its limit (at most ``SCAN_MAX``) of pending guides.
SCAN_FACTOR = 10
SCAN_MAX = 200
MAX_AMOUNT = 100_000_000


# ------------------------------------------------------------------------------------ DTOs


@dataclass(frozen=True, slots=True)
class BookInfo:
    """The book; ``provider_*`` and ``cnes`` are the clinic as the TISS batch names it (#108)."""

    sysid: UUID
    name: str
    writable: bool
    revision: int
    provider_cnpj: str = ""
    provider_name: str = ""
    cnes: str = ""


@dataclass(frozen=True, slots=True)
class ProviderInput:
    """The clinic in the TISS batch: its CNPJ, its name (up to 70) and the CNES of the establishment."""

    cnpj: str
    name: str
    cnes: str


@dataclass(frozen=True, slots=True)
class OperatorInput:
    """An operator: the ANS registration (6 digits), the name, the CNPJ and the payment term in days."""

    ans_code: str
    name: str
    cnpj: str
    payment_days: int = 30
    # ``codigoPrestadorNaOperadora`` (#108), up to 14 characters; empty, the batch uses the CNPJ.
    provider_code: str = ""


@dataclass(frozen=True, slots=True)
class OperatorInfo:
    sysid: UUID
    ans_code: str
    name: str
    cnpj: str
    payment_days: int
    is_active: bool
    revision: int
    provider_code: str = ""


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
    card_chosen_by: UUID | None = None
    card_chosen_at: datetime | None = None
    analysis: str = ""
    released_amount: int = 0
    glossed_amount: int = 0
    analysed_on: date | None = None
    received_amount: int = 0
    authorization_code: str = field(default="", repr=False)
    authorized_on: date | None = None
    authorization_valid_until: date | None = None
    operator_guide_number: str = ""


@dataclass(frozen=True, slots=True)
class IssueResult:
    """What ``issue_guides`` did: guides issued, still pending with a reason, unreadable, and left over."""

    issued: int
    waiting: int
    unreadable: int
    remaining: int


@dataclass(frozen=True, slots=True)
class ProfessionalCodeInfo:
    """The CBO-S the app keeps for a professional of the schedule (``dm_CBOS`` of the TISS)."""

    sysid: UUID
    professional_id: UUID
    cbos: str
    label: str
    revision: int


@dataclass(frozen=True, slots=True)
class BatchInfo:
    """A TISS batch: closed (its file can be downloaded) or cancelled (its guides freed)."""

    sysid: UUID
    operator_id: UUID
    operator_name: str
    kind: str
    status: str
    number: str
    period_start: date
    period_end: date
    guide_count: int
    total: int
    tiss_hash: str
    created_at: datetime
    revision: int


@dataclass(frozen=True, slots=True)
class BatchDetail:
    batch: BatchInfo
    guides: tuple[GuideInfo, ...]


@dataclass(frozen=True, slots=True)
class StatementInfo:
    """An operator's statement of account analysis, imported (#109); values in centavos."""

    sysid: UUID
    operator_id: UUID
    operator_name: str
    number: str
    issued_on: date
    informed: int
    processed: int
    released: int
    glossed: int
    guide_count: int
    unmatched_count: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class GlossInfo:
    """A glosa: ``item`` 0 is a reason for the whole guide; ``reason`` the label of ``dm_tipoGlosa``."""

    sysid: UUID
    guide_id: UUID
    guide_number: str
    item: int
    procedure_code: str
    code: str
    reason: str
    amount: int
    appeal_text: str
    appealed_at: datetime | None
    appealed_by: UUID | None
    revision: int


@dataclass(frozen=True, slots=True)
class StatementGuideInfo:
    guide: GuideInfo
    situation: str
    situation_label: str
    informed: int
    released: int
    glossed: int
    glosses: tuple[GlossInfo, ...]


@dataclass(frozen=True, slots=True)
class StatementDetail:
    statement: StatementInfo
    guides: tuple[StatementGuideInfo, ...]


@dataclass(frozen=True, slots=True)
class StatementImport:
    """What an import did: the statements of the file, how many were new, repeated, and the guides."""

    statements: tuple[StatementInfo, ...]
    created: int
    repeated: int
    matched: int
    unmatched: int


@dataclass(frozen=True, slots=True)
class WebserviceInfo:
    """The operator's TISS webservice: the address and the login; of the password, only whether there is one."""

    sysid: UUID
    operator_id: UUID
    eligibility_url: str
    login: str
    has_password: bool
    is_active: bool
    revision: int
    authorization_url: str = ""
    authorization_status_url: str = ""


@dataclass(frozen=True, slots=True)
class EligibilityInfo:
    """One eligibility check of an appointment's card: the result, never the operator's answer.

    ``reason`` is the codes of a denial (``dm_tipoGlosa``) or of a refusal (``refused:<code>``), or the
    app's reason of a failure; ``reason_label`` says it for the reception.
    """

    sysid: UUID
    appointment_id: UUID
    operator_id: UUID
    status: str
    reason: str
    reason_label: str
    card_valid_until: date | None
    requested_at: datetime
    answered_at: datetime | None


@dataclass(frozen=True, slots=True)
class EligibilityPanel:
    """The eligibility of an appointment's card, as the panel of the appointment shows it.

    ``blocked`` says why it cannot be checked (``not_insurance``, ``no_card``, ``no_operator``,
    ``no_webservice``), empty when it can.
    """

    organization_id: UUID
    operator_name: str
    blocked: str
    latest: EligibilityInfo | None


@dataclass(frozen=True, slots=True)
class AuthorizationInfo:
    """The prior authorization of an appointment's procedure (#241): never the clinical indication.

    ``has_indication`` only says that the professional sent one. ``waiting`` is true while the last
    call to the operator (the request or its situation) has no answer yet;
    ``authorization_code`` is the ``senha`` of an approval.
    """

    sysid: UUID
    appointment_id: UUID
    operator_id: UUID
    status: str
    reason: str
    reason_label: str
    procedure_code: str
    procedure_term: str
    guide_number: str
    operator_guide_number: str
    authorization_code: str
    authorized_on: date | None
    valid_until: date | None
    has_indication: bool
    waiting: bool
    asked_at: datetime
    answered_at: datetime | None


@dataclass(frozen=True, slots=True)
class AuthorizationPanel:
    """The prior authorization as the panel of the appointment shows it to the actor.

    ``blocked`` says why it cannot be asked (``not_insurance``, ``no_card``, ``no_operator``,
    ``no_webservice``, ``no_procedure``, ``no_billing_data``, ``guide_issued``, ``already_open``), empty when it can.
    ``writes_indication`` is true only for the professional of the appointment; ``indication`` is what
    that professional sent, and empty for anyone else.
    """

    organization_id: UUID
    operator_name: str
    blocked: str
    latest: AuthorizationInfo | None
    can_refresh: bool
    writes_indication: bool
    indication: str = field(default="", repr=False)


@dataclass(frozen=True, slots=True)
class ReceiptLine:
    """A guide of a statement to receive: what the statement released, what was received, the charge's
    balance and the amount proposed (``min(max(released - received, 0), balance)``), in centavos.

    ``acceptable`` is what is left to accept of the guide's glosa (#254): what its latest statement glossed
    less what the Finance already wrote off, up to the balance. ``charge_revision`` is the CAS of ``accept_gloss``.
    """

    guide: GuideInfo
    released: int
    received: int
    balance: int
    proposed: int
    done: bool
    glossed: int = 0
    written_off: int = 0
    acceptable: int = 0
    charge_revision: int = 0


@dataclass(frozen=True, slots=True)
class ReceiptResult:
    registered: int
    repeated: int
    amount: int


@dataclass(frozen=True, slots=True)
class ReconciliationRow:
    """An operator's guides issued in the period: billed, received, glossed and pending, in centavos."""

    operator_id: UUID
    operator_name: str
    guides: int
    billed: int
    received: int
    glossed: int
    pending: int


@dataclass(frozen=True, slots=True)
class ReconciliationReport:
    start: date
    end: date
    rows: tuple[ReconciliationRow, ...]
    total: ReconciliationRow


@dataclass(frozen=True, slots=True)
class BatchFile:
    """The XML of a batch: a file name with no personal data, the bytes and their SHA-256."""

    filename: str
    content: bytes
    sha256: str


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
    elif model is Gloss:
        row = rows.filter(pk=as_uuid(sysid, field=field_name), statement__book=book).first()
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
    return OperatorInfo(
        row.pk, row.ans_code, row.name, row.cnpj, row.payment_days, row.is_active, row.revision, row.provider_code
    )


def book_info(row: InsuranceBook, writable: bool) -> BookInfo:
    return BookInfo(row.pk, row.name, writable, row.revision, row.provider_cnpj, row.provider_name, row.cnes)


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
        row.card_chosen_by,
        as_utc(row.card_chosen_at) if row.card_chosen_at else None,
        row.analysis,
        row.released_amount,
        row.glossed_amount,
        row.analysed_on,
        row.received_amount,
        row.authorization_code,
        row.authorized_on,
        row.authorization_valid_until,
        row.operator_guide_number,
    )


def _operator_data(data: object) -> tuple[str, str, str, int, str]:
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
    code = data.provider_code.strip() if isinstance(data.provider_code, str) else None
    if code is None or len(code) > 14 or (code and not code.isascii()):
        raise InvalidInput({"provider_code": [gettext("Use até 14 caracteres, sem acento.")]})
    return ans, name, cnpj, data.payment_days, code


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


def publish_guide(actor: Any, row: Guide, event_type: str) -> None:
    """Publish ``event_type`` about the guide with its state after the change, in the caller's transaction."""
    from skeleton.service_api.events import EventService

    EventService().publish(
        actor=actor,
        event_type=event_type,
        record_id=row.pk,
        data=(
            ("operator", str(row.operator_id) if row.operator_id else ""),
            ("operator_name", row.operator_name),
            ("performed_on", row.performed_on.isoformat()),
            ("kind", row.kind),
            ("status", row.status),
            ("amount", row.amount),
            ("received_amount", row.received_amount),
            ("glossed_amount", row.glossed_amount),
        ),
    )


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
        approval = _open_authorization(row, result) if not isinstance(result, str) else None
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
            "number": row.number
            or (approval.guide_number if approval is not None else "")
            or SequenceService().next_number(actor=actor, key=GUIDE_SEQUENCE).formatted,
            "operator_id": result.operator.sysid,
            "operator_name": result.operator.name[:120],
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
            **(_authorization_values(approval, row.performed_on) if approval is not None else {}),
        }
        for field, value in values.items():
            setattr(row, field, value)
        row.save(update_fields=set(values))
        publish_guide(actor, row, ISSUED_EVENT)
        return "issued"


def _open_authorization(row: Guide, result: services.Assembly) -> Authorization | None:
    """The authorization asked for this visit, of the same operator, card and procedure (#241)."""
    from .jobs import OPEN

    return Authorization.objects.filter(
        book_id=row.book_id,
        appointment_id=row.appointment_id,
        operator_id=result.operator.sysid,
        card_number=result.card_number,
        procedure_code=result.procedure_code,
        status__in=OPEN,
    ).first()


def _authorization_values(approval: Authorization, performed_on: date) -> dict[str, Any]:
    """What an approval valid on the day of the visit writes on the guide; nothing otherwise."""
    if approval.status != Authorization.Status.APPROVED:
        return {}
    if approval.valid_until is not None and approval.valid_until < performed_on:
        return {}
    return {
        "authorization_code": approval.authorization_code,
        "authorized_on": approval.authorized_on,
        "authorization_valid_until": approval.valid_until,
        "operator_guide_number": approval.operator_guide_number,
    }


def apply_authorization(approval: Authorization) -> None:
    """Write an approval that came after the guide was issued on that guide (#241).

    Never on a guide that has been in a batch, even a cancelled one: a batch's file is rebuilt from
    its guides and must match what was closed (ADR 7).
    """
    row = (
        Guide.objects.select_for_update()
        .filter(
            appointment_id=approval.appointment_id,
            status=Guide.Status.ISSUED,
            operator_id=approval.operator_id,
            card_number=approval.card_number,
            procedure_code=approval.procedure_code,
        )
        .first()
    )
    if row is None or BatchGuide.objects.filter(guide=row).exists():
        return
    values = _authorization_values(approval, row.performed_on)
    if values:
        for name, value in values.items():
            setattr(row, name, value)
        row.save(update_fields=set(values))


def _clinic_zone() -> Any:
    from zoneinfo import ZoneInfo

    from applications.med_patients.service_api import clinic_timezone

    return ZoneInfo(clinic_timezone(actor=_context_actor()).name)


def _missing(row: Guide, codes: dict[UUID, str], ufs: dict[str, str]) -> str:
    """What the batch needs and the issued guide lacks, in words; empty when nothing."""
    if not row.council_code or not row.council_number:
        return gettext("falta o conselho do profissional")
    if len(row.council_number) > 15:
        return gettext("o número do conselho passa de 15 caracteres")
    if row.council_state not in ufs:
        return gettext("falta a UF do conselho do profissional")
    if row.professional_id is None or row.professional_id not in codes:
        return gettext("falta o CBO-S do profissional")
    if not row.card_number or len(row.card_number) > 20:
        return gettext("falta o número da carteirinha")
    if not services.is_tuss_code(row.procedure_code):
        return gettext("o procedimento não é um código TUSS")
    return ""


def _batch_data(batch: Batch, links: list[BatchGuide], guides: list[Guide]) -> Any:
    """The frozen data the batch's file writes, in the order of its guides."""
    from .tiss import batch as tiss_batch
    from .tiss import domains

    ufs = domains.uf_codes()
    return tiss_batch.BatchData(
        number=batch.number,
        kind=batch.kind,
        operator_ans=batch.operator_ans,
        provider_code=batch.provider_code,
        provider_cnpj=batch.provider_cnpj,
        provider_name=batch.provider_name,
        cnes=batch.cnes,
        transaction_date=batch.transaction_date,
        transaction_time=batch.transaction_time,
        consultation_type=batch.consultation_type,
        service_type=batch.service_type,
        guides=tuple(
            tiss_batch.GuideData(
                number=row.number,
                card_number=row.card_number,
                performed_on=row.performed_on,
                procedure_code=row.procedure_code,
                procedure_term=row.procedure_term,
                amount=row.amount,
                professional_name=row.professional_name,
                council_code=row.council_code,
                council_number=row.council_number,
                council_uf=ufs.get(row.council_state, ""),
                cbos=link.cbos,
                operator_guide_number=row.operator_guide_number,
                authorized_on=row.authorized_on,
                authorization_code=row.authorization_code,
                authorization_valid_until=row.authorization_valid_until,
            )
            for link, row in zip(links, guides, strict=True)
        ),
    )


def _batch_info(row: Batch, operator_name: str | None = None) -> BatchInfo:
    return BatchInfo(
        row.pk,
        row.operator_id,
        operator_name if operator_name is not None else row.operator.name,
        row.kind,
        row.status,
        row.number,
        row.period_start,
        row.period_end,
        row.guide_count,
        row.total,
        row.tiss_hash,
        as_utc(row.created_at),
        row.revision,
    )


def _statement_info(row: Statement, operator_name: str | None = None) -> StatementInfo:
    return StatementInfo(
        row.pk,
        row.operator_id,
        operator_name if operator_name is not None else row.operator.name,
        row.number,
        row.issued_on,
        row.informed,
        row.processed,
        row.released,
        row.glossed,
        row.guide_count,
        row.unmatched_count,
        as_utc(row.created_at),
    )


def _gloss_info(row: Gloss, guide: Guide, reasons: dict[str, str]) -> GlossInfo:
    return GlossInfo(
        row.pk,
        guide.pk,
        guide.number,
        row.item,
        row.procedure_code,
        row.code,
        reasons.get(row.code, row.code),
        row.amount,
        row.appeal_text,
        as_utc(row.appealed_at) if row.appealed_at else None,
        row.appealed_by,
        row.revision,
    )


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
            return book_info(existing, True)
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
        return book_info(book, True)

    @service_method(read_only=True, since="0.4.0")
    def book(self, *, actor: Any) -> BookInfo:
        """The organization's book, and whether the actor writes it.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        book = _book(actor)
        return book_info(book, _queryset(InsuranceBook, actor, "update").exists())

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
        ans, name, cnpj, days, code = _operator_data(data)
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
            provider_code=code,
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
        ans, name, cnpj, days, code = _operator_data(data)
        if type(is_active) is not bool:
            raise InvalidInput({"is_active": [gettext("Diga se a operadora está ativa.")]})
        if Operator.objects.filter(book=row.book, ans_code=ans).exclude(pk=row.pk).exists():
            raise Conflict("integrity_conflict", gettext("Já existe uma operadora com este registro ANS."))
        values = {
            "ans_code": ans,
            "name": name,
            "cnpj": cnpj,
            "payment_days": days,
            "provider_code": code,
            "is_active": is_active,
        }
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
            .values_list("pk", "appointment_id", "patient_id", "coverage_id")[: min(SCAN_MAX, limit * SCAN_FACTOR)]
        )
        issued = waiting = unreadable = 0
        for guide_id, appointment_id, patient_id, chosen in list(queue):
            if issued >= limit:
                break
            try:
                appointment = scheduling.appointment(actor=actor, appointment_id=appointment_id).appointment
                cards = patients.coverages(actor=actor, patient_id=patient_id)
            except (NotFound, Forbidden):
                unreadable += 1
                Guide.objects.filter(pk=guide_id).update(tried_at=timezone.now())
                continue
            wanted = chosen or appointment.coverage_id
            coverage = next((card for card in cards if card.sysid == wanted), None)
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
    def choose_card(self, *, actor: Any, guide_id: UUID, coverage_id: UUID, expected_revision: int) -> GuideInfo:
        """Choose the patient's card for a pending guide and issue it (#107): the visit booked without one.

        The appointment keeps the card it was booked by (none, or one since expired); the person who
        bills picks one of the patient's cards, read as that person, valid on the day of the visit.
        The guide records the card, who chose it and when (and the audit of the record keeps the
        change), then goes by ``complete_guide``, the path of the event and of ``issue_guides``: it
        is issued with its charge, or waits with the new reason.
        Autorização: alteração no livro; leitura do paciente; alteração no caixa padrão.
        Erros: NotFound (guia ou paciente ilegível, outra organização); Forbidden; InvalidInput
        (``coverage_id`` de outro paciente ou vencida no dia); Conflict("stale_revision"),
        Conflict("not_pending").
        Efeitos: grava a carteirinha escolhida e tenta emitir a guia e a conta.
        """
        from applications.med_patients.service_api import PatientService

        book = _book(actor, write=True)
        row = _row(actor, Guide, guide_id, "guide_id", write=True, lock=True)
        _check_revision(row, expected_revision)
        if row.status != Guide.Status.PENDING:
            raise Conflict("not_pending")
        wanted = as_uuid(coverage_id, field="coverage_id")
        cards = PatientService().coverages(actor=actor, patient_id=row.patient_id)
        card = next((item for item in cards if item.sysid == wanted and item.patient_id == row.patient_id), None)
        if card is None:
            raise InvalidInput({"coverage_id": [gettext("Escolha uma carteirinha deste paciente.")]})
        if card.valid_until is not None and card.valid_until < row.performed_on:
            raise InvalidInput({"coverage_id": [gettext("A carteirinha estava vencida no dia da consulta.")]})
        row.coverage_id = card.sysid
        row.card_chosen_by = actor.pk
        row.card_chosen_at = timezone.now()
        row.save(update_fields={"coverage_id", "card_chosen_by", "card_chosen_at"})
        professional = _professional(actor, row.professional_id)
        complete_guide(row.pk, actor=actor, coverage=card, professional=professional, views=_views(book))
        return guide_info(Guide.objects.select_related("operator").get(pk=row.pk))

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

    # ---------------------------------------------------------------- the clinic in the TISS (#108)

    @service_method(read_only=False, since="0.4.0")
    def update_provider(self, *, actor: Any, data: ProviderInput, expected_revision: int) -> BookInfo:
        """Set the clinic as the TISS batch names it: the CNPJ, the name and the CNES, with CAS.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput (CNPJ, nome de até 70, CNES de 7 dígitos);
        Conflict("stale_revision").
        Efeitos: grava o livro; os lotes já fechados guardam o que tinham.
        """
        book = _book(actor, write=True)
        book = InsuranceBook.objects.select_for_update().get(pk=book.pk)
        _check_revision(book, expected_revision)
        if not isinstance(data, ProviderInput):
            raise InvalidInput({"data": [gettext("Informe os dados da clínica.")]})
        cnpj = services.digits(data.cnpj if isinstance(data.cnpj, str) else "")
        if not services.is_cnpj(cnpj):
            raise InvalidInput({"cnpj": [gettext("Informe um CNPJ válido.")]})
        name = _text(data.name, "name", 70)
        cnes = services.digits(data.cnes if isinstance(data.cnes, str) else "")
        if len(cnes) != 7:
            raise InvalidInput({"cnes": [gettext("O CNES tem 7 dígitos.")]})
        values = {"provider_cnpj": cnpj, "provider_name": name, "cnes": cnes}
        changed = {field for field, value in values.items() if getattr(book, field) != value}
        if changed:
            for field in changed:
                setattr(book, field, values[field])
            book.save(update_fields=changed)
        return book_info(book, True)

    @service_method(read_only=True, since="0.4.0")
    def professional_codes(self, *, actor: Any) -> tuple[ProfessionalCodeInfo, ...]:
        """The CBO-S of each professional the app knows.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        from .tiss import domains

        book = _book(actor)
        labels = domains.cbos()
        return tuple(
            ProfessionalCodeInfo(row.pk, row.professional_id, row.cbos, labels.get(row.cbos, row.cbos), row.revision)
            for row in _queryset(ProfessionalCode, actor).filter(book=book)
        )

    @service_method(read_only=False, since="0.4.0")
    def set_cbos(
        self, *, actor: Any, professional_id: UUID, cbos: str, expected_revision: int | None = None
    ) -> ProfessionalCodeInfo:
        """Set the CBO-S of a professional of the schedule: ``expected_revision`` ``None`` creates it.

        The code must be one of ``dm_CBOS`` of the TISS 04.03.00 schema. The professional is read
        through ``SchedulingService.professional`` as the actor.
        Autorização: alteração no livro; leitura do consultório.
        Erros: NotFound; Forbidden; InvalidInput (código fora da lista); Conflict("stale_revision",
        "already_set").
        Efeitos: grava o código; os lotes já fechados guardam o que tinham.
        """
        from applications.med_scheduling.service_api import SchedulingService

        from .tiss import domains

        book = _book(actor, write=True)
        professional = SchedulingService().professional(
            actor=actor, professional_id=as_uuid(professional_id, field="professional_id")
        )
        code = cbos.strip() if isinstance(cbos, str) else ""
        labels = domains.cbos()
        if code not in labels:
            raise InvalidInput({"cbos": [gettext("Escolha um CBO-S da lista do TISS.")]})
        row = ProfessionalCode.objects.select_for_update().filter(book=book, professional_id=professional.sysid).first()
        if expected_revision is None:
            if row is not None:
                if row.cbos == code:
                    return ProfessionalCodeInfo(row.pk, row.professional_id, row.cbos, labels[code], row.revision)
                raise Conflict("already_set")
            row = ProfessionalCode(
                organization_id=book.organization_id, book=book, professional_id=professional.sysid, cbos=code
            )
            row.save()
        else:
            if row is None:
                raise NotFound()
            _check_revision(row, expected_revision)
            if row.cbos != code:
                row.cbos = code
                row.save(update_fields={"cbos"})
        return ProfessionalCodeInfo(row.pk, row.professional_id, row.cbos, labels[code], row.revision)

    # ---------------------------------------------------------------- batches (#108)

    @service_method(read_only=False, since="0.4.0")
    def build_batch(
        self,
        *,
        actor: Any,
        operator_id: UUID,
        kind: str,
        period_start: date,
        period_end: date,
        consultation_type: str = "",
        service_type: str = "",
        idempotency_key: str,
    ) -> BatchInfo:
        """Build and close the TISS batch of an operator, a kind of guide and a period (#108).

        It takes the issued guides of the operator and kind performed in the period that are in no
        live batch, the oldest first, up to 100 (the rest go in the next batch). The consultation
        batch takes ``consultation_type`` (``tipoConsulta``, 1–4) and the SP/SADT one
        ``service_type`` (``tipoAtendimento`` with a label in the schema). Before closing, the
        councils still missing are read as the actor, every guide is checked for what the file
        needs and the XML is validated against the TISS 04.03.00 schema: a guide that lacks
        something blocks the batch with a reason that names it and the field. Closing freezes the
        clinic's identification, the CBO-S and the file's SHA-256 and TISS hash.
        Autorização: alteração no livro; leitura do consultório.
        Erros: NotFound; Forbidden; InvalidInput (período, tipo, ``guides`` com o motivo de cada guia,
        ``xml`` com a linha e o elemento); Conflict("no_guides"), Conflict("guide_in_batch").
        Efeitos: grava o lote e as guias dele; a mesma chave do mesmo ator devolve o lote já fechado.
        """
        from django.db import IntegrityError

        from skeleton.service_api.sequences import SequenceService

        from .tiss import batch as tiss_batch
        from .tiss import domains, validation

        book = _book(actor, write=True)
        sysid = _sysid(actor, "batch", idempotency_key)
        existing = Batch.objects.filter(pk=sysid).first()
        if existing is not None:
            return _batch_info(existing)
        operator = _row(actor, Operator, operator_id, "operator_id", write=True)
        if kind not in Guide.Kind.values:
            raise InvalidInput({"kind": [gettext("Escolha guia de consulta ou SP/SADT.")]})
        if not isinstance(period_start, date) or not isinstance(period_end, date) or period_end < period_start:
            raise InvalidInput({"period_end": [gettext("Informe um período com o fim depois do início.")]})
        if (period_end - period_start).days > 366:
            raise InvalidInput({"period_end": [gettext("Use um período de até um ano.")]})
        if kind == Guide.Kind.CONSULTATION:
            if consultation_type not in dict(domains.CONSULTATION_TYPES):
                raise InvalidInput({"consultation_type": [gettext("Escolha o tipo de consulta.")]})
            service_type = ""
        else:
            if service_type not in dict(domains.service_types()):
                raise InvalidInput({"service_type": [gettext("Escolha o tipo de atendimento.")]})
            consultation_type = ""
        candidates = list(
            Guide.objects.filter(
                book=book,
                status=Guide.Status.ISSUED,
                operator=operator,
                kind=kind,
                performed_on__gte=period_start,
                performed_on__lte=period_end,
            )
            .exclude(
                pk__in=BatchGuide.objects.filter(organization_id=book.organization_id, live=True).values("guide_id")
            )
            .order_by("performed_on", "number")
            .values_list("pk", flat=True)[: tiss_batch.MAX_GUIDES]
        )
        if not candidates:
            raise Conflict("no_guides", gettext("Nenhuma guia emitida desta operadora e tipo no período."))
        fill_councils(actor, book, tuple(candidates))
        problems = []
        if len(book.cnes) != 7:
            problems.append(gettext("Falta o CNES da clínica, nos dados do faturamento."))
        if not operator.provider_code and not book.provider_cnpj:
            problems.append(gettext("Falta o CNPJ da clínica ou o código dela na operadora."))
        if kind == Guide.Kind.SADT and not book.provider_name:
            problems.append(gettext("Falta o nome da clínica, que a guia SP/SADT leva como solicitante."))
        codes = dict(ProfessionalCode.objects.filter(book=book).values_list("professional_id", "cbos"))
        ufs = domains.uf_codes()
        with transaction.atomic():
            rows = list(Guide.objects.select_for_update().filter(pk__in=candidates).order_by("performed_on", "number"))
            guides = []
            for row in rows:
                missing = _missing(row, codes, ufs)
                if missing:
                    problems.append(
                        gettext("Guia %(number)s: %(missing)s.") % {"number": row.number, "missing": missing}
                    )
                    continue
                guides.append(row)
            if problems:
                raise InvalidInput({"guides": problems[:50]})
            moment = timezone.localtime(timezone.now(), _clinic_zone())
            number = SequenceService().next_number(actor=actor, key=BATCH_SEQUENCE).formatted
            batch = Batch(
                sysid=sysid,
                organization_id=book.organization_id,
                book=book,
                operator=operator,
                kind=kind,
                number=number,
                period_start=period_start,
                period_end=period_end,
                operator_ans=operator.ans_code,
                provider_code=operator.provider_code,
                provider_cnpj=book.provider_cnpj,
                provider_name=book.provider_name,
                cnes=book.cnes,
                transaction_date=moment.date(),
                transaction_time=moment.time().replace(microsecond=0),
                consultation_type=consultation_type,
                service_type=service_type,
                guide_count=len(guides),
                total=sum(row.amount for row in guides),
                closed_by=actor.pk,
            )
            links = [
                BatchGuide(
                    organization_id=book.organization_id,
                    batch=batch,
                    guide=row,
                    position=index,
                    cbos=codes[row.professional_id],
                )
                for index, row in enumerate(guides, start=1)
            ]
            content = tiss_batch.build(_batch_data(batch, links, guides))
            try:
                validation.validate(content)
            except validation.TissXmlError as error:
                raise InvalidInput({"xml": [str(issue) for issue in error.issues]}) from None
            tree = validation.parse(content)
            batch.tiss_hash = tree.getroot().findtext(
                f"{{{validation.NAMESPACE}}}epilogo/{{{validation.NAMESPACE}}}hash"
            )
            batch.xml_sha256 = hashlib.sha256(content).hexdigest()
            try:
                with transaction.atomic():
                    batch.save()
                    for link in links:
                        link.save()
            except IntegrityError:
                raise Conflict(
                    "guide_in_batch", gettext("Uma das guias entrou em outro lote; monte de novo.")
                ) from None
        return _batch_info(batch, operator.name)

    @service_method(read_only=True, since="0.4.0")
    def batches(self, *, actor: Any, limit: int = 50) -> tuple[BatchInfo, ...]:
        """The batches of the book, the newest first, up to ``limit`` (1–200).

        Autorização: leitura do livro.
        Erros: NotFound; InvalidInput para ``limit``.
        Efeitos: nenhum.
        """
        if type(limit) is not int or not 1 <= limit <= 200:
            raise InvalidInput({"limit": [gettext("Use de 1 a 200.")]})
        book = _book(actor)
        names = dict(Operator.objects.filter(book=book).values_list("sysid", "name"))
        rows = _queryset(Batch, actor).filter(book=book).order_by("-created_at", "sysid")[:limit]
        return tuple(_batch_info(row, names.get(row.operator_id, "")) for row in rows)

    @service_method(read_only=True, since="0.4.0")
    def batch(self, *, actor: Any, batch_id: UUID) -> BatchDetail:
        """A batch and its guides, in their order.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        row = _row(actor, Batch, batch_id, "batch_id")
        names = dict(Operator.objects.filter(book=row.book).values_list("sysid", "name"))
        ids = list(BatchGuide.objects.filter(batch=row).order_by("position").values_list("guide_id", flat=True))
        found = {guide.pk: guide for guide in Guide.objects.filter(organization_id=row.organization_id, pk__in=ids)}
        guides = tuple(guide_info(found[pk], names) for pk in ids if pk in found)
        return BatchDetail(_batch_info(row, names.get(row.operator_id, "")), guides)

    @service_method(read_only=False, since="0.4.0")
    def cancel_batch(self, *, actor: Any, batch_id: UUID, expected_revision: int) -> BatchInfo:
        """Cancel a closed batch, with CAS: its guides are free for another batch, and it keeps its record.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("stale_revision"), Conflict("not_closed").
        Efeitos: grava a situação e libera as guias.
        """
        row = _row(actor, Batch, batch_id, "batch_id", write=True, lock=True)
        _check_revision(row, expected_revision)
        if row.status != Batch.Status.CLOSED:
            raise Conflict("not_closed")
        row.status = Batch.Status.CANCELLED
        row.cancelled_at = timezone.now()
        row.cancelled_by = actor.pk
        row.save(update_fields={"status", "cancelled_at", "cancelled_by"})
        for link in BatchGuide.objects.select_for_update().filter(batch=row, live=True):
            link.live = False
            link.save(update_fields={"live"})
        return _batch_info(row)

    @service_method(read_only=True, since="0.4.0")
    def batch_file(self, *, actor: Any, batch_id: UUID) -> BatchFile:
        """The XML of a closed batch, rebuilt from its frozen data and checked against the recorded SHA-256.

        The file has health data: only who writes the book downloads it, checked at every call, and
        the name carries only the batch's number and the operator's ANS registration.
        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("not_closed"), Conflict("batch_changed") se o arquivo
        refeito não bate com o resumo gravado.
        Efeitos: nenhum.
        """
        from .tiss import batch as tiss_batch

        row = _row(actor, Batch, batch_id, "batch_id", write=True)
        if row.status != Batch.Status.CLOSED:
            raise Conflict("not_closed")
        links = list(BatchGuide.objects.filter(batch=row).order_by("position"))
        found = {
            guide.pk: guide
            for guide in Guide.objects.filter(
                organization_id=row.organization_id, pk__in=[link.guide_id for link in links]
            )
        }
        content = tiss_batch.build(_batch_data(row, links, [found[link.guide_id] for link in links]))
        digest = hashlib.sha256(content).hexdigest()
        if digest != row.xml_sha256:
            raise Conflict("batch_changed")
        return BatchFile(f"tiss-lote-{row.number}-ans-{row.operator_ans}.xml", content, digest)

    # ---------------------------------------------------------------- statements and glosas (#109)

    @service_method(read_only=False, since="0.4.0")
    def import_statement(self, *, actor: Any, operator_id: UUID, content: bytes) -> StatementImport:
        """Import an operator's statement of account analysis (TISS ``demonstrativoAnaliseConta``).

        The file is validated by the XSD (``tiss/statement.py``; errors give line and element, never
        the value), must be of the operator chosen (its ANS registration) and addressed to this
        clinic (the CNPJ of the book or the clinic's code at the operator). Each statement of the file
        is kept once per operator and number: the same statement again changes nothing, the same
        number with other content is refused. Each of its guides is matched by the guide's number
        and card among the operator's issued guides; the guide gets the situation, the released and
        glossed values and the glosas, by item, with their TISS reason, and is marked paid, glossed
        in part, glossed or in analysis by the latest statement (``services.analysis``). A guide of
        the file that is not of this operator is counted as unmatched and left alone. The file is not
        kept.
        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput (``file``: não é um demonstrativo, de outra
        operadora ou de outro prestador); Conflict("statement_changed").
        Efeitos: grava os demonstrativos, as guias de cada um e as glosas; atualiza a análise das guias.
        """
        from .tiss import statement as tiss_statement
        from .tiss.validation import TissXmlError

        book = _book(actor, write=True)
        operator = _row(actor, Operator, operator_id, "operator_id")
        if not isinstance(content, bytes):
            raise InvalidInput({"file": [gettext("Envie o arquivo XML do demonstrativo.")]})
        try:
            found = tiss_statement.parse(content)
        except TissXmlError as error:
            raise InvalidInput({"file": [str(issue) for issue in error.issues]}) from None
        ours = {value for value in (book.provider_cnpj, operator.provider_code) if value}
        if not ours:
            raise InvalidInput({"file": [gettext("Informe o CNPJ da clínica nos dados do faturamento.")]})
        for item in found:
            if item.operator_ans != operator.ans_code:
                raise InvalidInput({"file": [gettext("O demonstrativo é de outra operadora (registro ANS).")]})
            if item.provider not in ours:
                raise InvalidInput({"file": [gettext("O demonstrativo é de outro prestador.")]})
        statements: list[Statement] = []
        created = repeated = matched = unmatched = 0
        for item in found:
            existing = Statement.objects.filter(book=book, operator=operator, number=item.number[:20]).first()
            if existing is not None:
                if existing.digest != item.digest:
                    raise Conflict("statement_changed")
                statements.append(existing)
                repeated += 1
                continue
            numbers = {guide.number for guide in item.guides}
            guides = {
                row.number: row
                for row in Guide.objects.select_for_update().filter(
                    book=book, operator=operator, status=Guide.Status.ISSUED, number__in=numbers
                )
            }
            pairs = [
                (result, guides[result.number])
                for result in item.guides
                if result.number in guides and guides[result.number].card_number == result.card_number
            ]
            row = Statement(
                organization_id=book.organization_id,
                book=book,
                operator=operator,
                number=item.number[:20],
                issued_on=item.issued_on,
                informed=item.informed,
                processed=item.processed,
                released=item.released,
                glossed=item.glossed,
                guide_count=len(pairs),
                unmatched_count=len(item.guides) - len(pairs),
                digest=item.digest,
                imported_by=actor.pk,
            )
            row.save()
            for result, guide in pairs:
                link = StatementGuide(
                    organization_id=book.organization_id,
                    statement=row,
                    guide=guide,
                    protocol=result.protocol[:12],
                    operator_number=result.operator_number[:20],
                    situation=result.situation[:2],
                    informed=result.informed,
                    processed=result.processed,
                    released=result.released,
                    glossed=result.glossed,
                )
                link.save()
                for gloss in result.glosses:
                    Gloss(
                        organization_id=book.organization_id,
                        statement=row,
                        statement_guide=link,
                        item=gloss.item,
                        procedure_code=gloss.procedure_code[:10],
                        code=gloss.code,
                        amount=gloss.amount,
                    ).save()
                if guide.analysed_on is None or guide.analysed_on <= item.issued_on:
                    guide.analysis = services.analysis(result.situation, guide.amount, result.released, result.glossed)
                    guide.released_amount = result.released
                    guide.glossed_amount = result.glossed
                    guide.analysed_on = item.issued_on
                    guide.save(update_fields={"analysis", "released_amount", "glossed_amount", "analysed_on"})
                    publish_guide(actor, guide, RECONCILED_EVENT)
            statements.append(row)
            created += 1
            matched += len(pairs)
            unmatched += row.unmatched_count
        return StatementImport(
            tuple(_statement_info(row, operator.name) for row in statements), created, repeated, matched, unmatched
        )

    @service_method(read_only=True, since="0.4.0")
    def statements(self, *, actor: Any, limit: int = 50) -> tuple[StatementInfo, ...]:
        """The imported statements, the most recent first.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        book = _book(actor)
        rows = _queryset(Statement, actor).filter(book=book).select_related("operator")
        return tuple(_statement_info(row) for row in rows[: max(1, min(int(limit), 200))])

    @service_method(read_only=True, since="0.4.0")
    def statement(self, *, actor: Any, statement_id: UUID) -> StatementDetail:
        """A statement, its guides with the operator's situation and values, and their glosas.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        from .tiss import domains

        row = _row(actor, Statement, statement_id, "statement_id")
        links = list(
            StatementGuide.objects.filter(organization_id=row.organization_id, statement=row).select_related(
                "guide", "guide__operator"
            )
        )
        glosses: dict[UUID, list[Gloss]] = {}
        for gloss in Gloss.objects.filter(organization_id=row.organization_id, statement=row):
            glosses.setdefault(gloss.statement_guide_id, []).append(gloss)
        reasons, situations = domains.gloss_reasons(), domains.protocol_situations()
        guides = tuple(
            StatementGuideInfo(
                guide_info(link.guide),
                link.situation,
                situations.get(link.situation, link.situation),
                link.informed,
                link.released,
                link.glossed,
                tuple(_gloss_info(gloss, link.guide, reasons) for gloss in glosses.get(link.pk, ())),
            )
            for link in links
        )
        return StatementDetail(_statement_info(row), guides)

    @service_method(read_only=True, since="0.4.0")
    def guide_glosses(self, *, actor: Any, guide_id: UUID) -> tuple[GlossInfo, ...]:
        """The glosas of a guide in every statement, the most recent statement first.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        from .tiss import domains

        guide = _row(actor, Guide, guide_id, "guide_id")
        rows = Gloss.objects.filter(organization_id=guide.organization_id, statement_guide__guide=guide).order_by(
            "-statement__issued_on", "item", "sysid"
        )
        reasons = domains.gloss_reasons()
        return tuple(_gloss_info(row, guide, reasons) for row in rows)

    @service_method(read_only=False, since="0.4.0")
    def appeal_gloss(self, *, actor: Any, gloss_id: UUID, text: str, expected_revision: int) -> GlossInfo:
        """Record the appeal of a glosa (``recursoGlosa``): the justification, who wrote it and when.

        The appeal goes to the operator by its portal; its answer comes in a later statement of the
        guide, which updates the guide's analysis. An appeal is written once.
        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput (texto vazio ou acima de 500 caracteres);
        Conflict("stale_revision"), Conflict("already_appealed").
        Efeitos: grava o recurso na glosa.
        """
        from .tiss import domains

        row = _row(actor, Gloss, gloss_id, "gloss_id", write=True, lock=True)
        _check_revision(row, expected_revision)
        if row.appealed_at is not None:
            raise Conflict("already_appealed")
        value = _text(text, "text", 500)
        row.appeal_text = value
        row.appealed_at = timezone.now()
        row.appealed_by = actor.pk
        row.save(update_fields={"appeal_text", "appealed_at", "appealed_by"})
        guide = Guide.objects.get(organization_id=row.organization_id, pk=row.statement_guide.guide_id)
        return _gloss_info(row, guide, domains.gloss_reasons())

    # ---------------------------------------------------------------- receipts and reconciliation (#110)

    @service_method(read_only=True, since="0.4.0")
    def receipt_lines(self, *, actor: Any, statement_id: UUID) -> tuple[ReceiptLine, ...]:
        """The guides of a statement to receive, with the amount proposed for each one.

        The proposal is what the statement released less what was already received for the guide,
        never above the balance of its charge (read as the actor from the Finance). A statement
        after an appeal may bring the whole value or only the difference: the person changes it.
        Autorização: leitura do livro e do caixa.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        from applications.med_finance.service_api import FinanceService

        row = _row(actor, Statement, statement_id, "statement_id")
        links = list(
            StatementGuide.objects.filter(organization_id=row.organization_id, statement=row).select_related(
                "guide", "guide__operator"
            )
        )
        done = set(
            GuideReceipt.objects.filter(
                organization_id=row.organization_id, statement=row, reversed_at__isnull=True
            ).values_list("statement_guide_id", flat=True)
        )
        charges = {
            item.sysid: item
            for item in FinanceService().charges_by_id(
                actor=actor, charge_ids=tuple(link.guide.charge_id for link in links if link.guide.charge_id)
            )
        }
        lines = []
        for link in links:
            guide = link.guide
            charge = charges.get(guide.charge_id)
            balance = charge.balance if charge is not None else 0
            written_off = charge.written_off_total if charge is not None else 0
            proposed = 0 if link.pk in done else min(max(link.released - guide.received_amount, 0), balance)
            lines.append(
                ReceiptLine(
                    guide_info(guide),
                    link.released,
                    guide.received_amount,
                    balance,
                    proposed,
                    link.pk in done,
                    guide.glossed_amount,
                    written_off,
                    services.acceptable_gloss(guide.glossed_amount, written_off, balance),
                    charge.revision if charge is not None else 0,
                )
            )
        return tuple(lines)

    @service_method(read_only=False, since="0.4.0")
    def receive_statement(
        self,
        *,
        actor: Any,
        statement_id: UUID,
        amounts: tuple[tuple[UUID, int], ...],
        method: str = "bank_transfer",
        idempotency_key: str,
    ) -> ReceiptResult:
        """Register what the operator deposited for the guides of a statement, as payments of their charges.

        ``amounts`` is ``(guide_id, centavos)`` for guides of the statement; 0 skips a guide. Each one
        goes to the Finance as the actor (``register_payment``, no receipt to the patient), once per
        statement and guide: confirming again registers nothing more, unless the earlier receipt was
        reversed in the Finance (a deposit typed wrong is received again). All or nothing: an amount above
        the balance of the guide's charge refuses the whole confirmation, naming the guide.
        Autorização: alteração no livro; alteração no caixa da conta.
        Erros: NotFound; Forbidden; InvalidInput (``amounts``: guia fora do demonstrativo, valor
        inválido ou acima do saldo; ``method``); Conflict("no_open_session") sem caixa aberto;
        Conflict("stale_revision") se a conta mudou.
        Efeitos: registra os pagamentos no Financeiro, os recebimentos da guia e publica
        ``med_insurance.guide_reconciled`` de cada guia.
        """
        from applications.med_finance.service_api import FinanceService

        _key(idempotency_key)
        if method not in PAYMENT_METHODS:
            raise InvalidInput({"method": [gettext("Use transferência, Pix ou outro.")]})
        book = _book(actor, write=True)
        row = _row(actor, Statement, statement_id, "statement_id", write=True, lock=True)
        if not isinstance(amounts, tuple) or len(amounts) > 1000:
            raise InvalidInput({"amounts": [gettext("Informe o valor de cada guia.")]})
        links = {
            link.guide_id: link
            for link in StatementGuide.objects.filter(
                organization_id=row.organization_id, statement=row
            ).select_related("guide")
        }
        done = set(
            GuideReceipt.objects.filter(
                organization_id=row.organization_id, statement=row, reversed_at__isnull=True
            ).values_list("statement_guide_id", flat=True)
        )
        finance = FinanceService()
        wanted: list[tuple[StatementGuide, int]] = []
        problems: list[str] = []
        for guide_id, amount in amounts:
            link = links.get(as_uuid(guide_id, field="amounts"))
            if link is None or type(amount) is not int or amount < 0 or amount > MAX_AMOUNT:
                raise InvalidInput({"amounts": [gettext("Informe valores das guias deste demonstrativo.")]})
            if amount and link.pk not in done:
                wanted.append((link, amount))
        charges = {
            item.sysid: item
            for item in finance.charges_by_id(
                actor=actor, charge_ids=tuple(link.guide.charge_id for link, _ in wanted if link.guide.charge_id)
            )
        }
        for link, amount in wanted:
            charge = charges.get(link.guide.charge_id)
            if charge is None or amount > charge.balance:
                problems.append(
                    gettext("Guia %(number)s: o valor passa o saldo da conta.") % {"number": link.guide.number}
                )
        if problems:
            raise InvalidInput({"amounts": problems})
        total = 0
        for link, amount in wanted:
            charge = charges[link.guide.charge_id]
            # A receipt reversed in the Finance frees the guide: the next one is another payment.
            earlier = GuideReceipt.objects.filter(organization_id=row.organization_id, statement_guide=link).count()
            payment = finance.register_payment(
                actor=actor,
                charge_id=charge.sysid,
                method=method,
                amount=amount,
                expected_revision=charge.revision,
                idempotency_key=f"insurance-receipt-{link.pk}-{earlier}",
                issue_receipt=False,
            )
            GuideReceipt(
                organization_id=book.organization_id,
                guide=link.guide,
                statement=row,
                statement_guide=link,
                amount=amount,
                method=method,
                payment_id=payment.sysid,
                received_by=actor.pk,
            ).save()
            guide = Guide.objects.select_for_update().get(organization_id=book.organization_id, pk=link.guide_id)
            guide.received_amount += amount
            guide.save(update_fields={"received_amount"})
            publish_guide(actor, guide, RECONCILED_EVENT)
            total += amount
        return ReceiptResult(len(wanted), len(amounts) - len(wanted), total)

    @service_method(read_only=False, since="0.5.0")
    def accept_gloss(
        self, *, actor: Any, statement_id: UUID, guide_id: UUID, amount: int, expected_revision: int
    ) -> ReceiptLine:
        """Accept the glosa of a guide, or ``amount`` of it: the Finance writes it off the guide's charge (#254).

        The clinic will not receive it, so it leaves the open charges and is never counted as received.
        The Finance keeps who wrote it off and the reason (the statement's number, nothing of the
        patient); nothing is copied here, and undoing it is the reversal in the charge's page.
        Autorização: alteração no livro; alteração no caixa da conta.
        Erros: NotFound (demonstrativo ou guia fora dele); Forbidden; InvalidInput (``amount``: valor
        inválido, ou acima da glosa ainda não baixada ou do saldo); Conflict("stale_revision") com a
        revisão da conta (``charge_revision``); Conflict("write_offs_not_enabled") sem a conta de baixas
        no caixa.
        Efeitos: registra a baixa no Financeiro (``write_off_charge``).
        """
        from applications.med_finance.service_api import FinanceService

        _book(actor, write=True)
        row = _row(actor, Statement, statement_id, "statement_id", write=True, lock=True)
        lines = {line.guide.sysid: line for line in self.receipt_lines(actor=actor, statement_id=row.pk)}
        line = lines.get(as_uuid(guide_id, field="guide_id"))
        if line is None:
            raise NotFound()
        if line.guide.charge_id is None or line.charge_revision != expected_revision:
            raise Conflict("stale_revision")
        if type(amount) is not int or not 1 <= amount <= line.acceptable:
            raise InvalidInput(
                {
                    "amount": [
                        gettext("Guia %(number)s: informe até o valor da glosa ainda não baixado.")
                        % {"number": line.guide.number}
                    ]
                }
            )
        FinanceService().write_off_charge(
            actor=actor,
            charge_id=line.guide.charge_id,
            amount=amount,
            reason=gettext("Glosa aceita, demonstrativo %(number)s") % {"number": row.number},
            expected_revision=expected_revision,
            idempotency_key=f"insurance-gloss-{line.guide.sysid}-{expected_revision}",
        )
        lines = {item.guide.sysid: item for item in self.receipt_lines(actor=actor, statement_id=row.pk)}
        return lines[line.guide.sysid]

    @service_method(read_only=True, since="0.4.0")
    def reconciliation(
        self, *, actor: Any, start: date, end: date, operator_id: UUID | None = None
    ) -> ReconciliationReport:
        """Billed, received, glossed and pending per operator, of the guides issued for visits in the period.

        Each total adds up the guides: billed is the guide's amount, received what this app registered
        in the Finance (less reversals), glossed what the latest statement glossed, and pending
        ``max(billed - received - glossed, 0)`` per guide. The glossed part stays open in the Finance until ``accept_gloss``.
        Autorização: leitura do livro.
        Erros: NotFound; InvalidInput para período inválido ou acima de 366 dias.
        Efeitos: nenhum.
        """
        if not isinstance(start, date) or not isinstance(end, date) or end < start or (end - start).days > 366:
            raise InvalidInput({"end": [gettext("Informe um período de até um ano.")]})
        book = _book(actor)
        rows = _queryset(Guide, actor).filter(
            book=book, status=Guide.Status.ISSUED, performed_on__gte=start, performed_on__lte=end
        )
        if operator_id is not None:
            rows = rows.filter(operator_id=as_uuid(operator_id, field="operator_id"))
        names = {item.pk: item.name for item in _queryset(Operator, actor).filter(book=book)}
        sums: dict[UUID, list[int]] = {}
        for operator, amount, received, glossed in rows.values_list(
            "operator_id", "amount", "received_amount", "glossed_amount"
        ):
            line = sums.setdefault(operator, [0, 0, 0, 0, 0])
            line[0] += 1
            line[1] += amount
            line[2] += received
            line[3] += glossed
            line[4] += services.pending(amount, received, glossed)
        found = tuple(
            ReconciliationRow(key, names.get(key, ""), *values)
            for key, values in sorted(sums.items(), key=lambda item: names.get(item[0], ""))
        )
        total = ReconciliationRow(
            book.pk, gettext("Total"), *(sum(getattr(item, name) for item in found) for name in REPORT_SUMS)
        )
        return ReconciliationReport(start, end, found, total)

    # ---------------------------------------------------------------- the operator's webservice (#111)

    @service_method(read_only=True, since="0.4.0")
    def webservice(self, *, actor: Any, operator_id: UUID) -> WebserviceInfo | None:
        """The operator's TISS webservice, or ``None``; the password never comes back.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        operator = _row(actor, Operator, operator_id, "operator_id")
        row = _queryset(OperatorWebservice, actor).filter(operator=operator).first()
        return _webservice_info(row) if row is not None else None

    @service_method(read_only=False, since="0.4.0")
    def configure_webservice(
        self,
        *,
        actor: Any,
        operator_id: UUID,
        eligibility_url: str,
        login: str,
        password: str,
        is_active: bool,
        expected_revision: int | None,
        authorization_url: str | None = None,
        authorization_status_url: str | None = None,
    ) -> WebserviceInfo:
        """Set the addresses of the operations, the login and the password of the operator (ADR 6).

        An address is ``https://`` with a host and no credentials in it. ``authorization_url`` and
        ``authorization_status_url`` (#241) are for the operator that offers them: empty, it does not;
        ``None`` keeps the current. The password is ciphered;
        an empty one keeps the current (it is required the first time). ``expected_revision`` is
        ``None`` to create. The host must also be in the app's manifest, by an issue after the
        operator's homologation: until then the check is refused by the core ("host_not_declared").
        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput (``eligibility_url``, ``authorization_url``,
        ``authorization_status_url``, ``login``, ``password``);
        Conflict("stale_revision").
        Efeitos: grava o webservice; nada sai em evento.
        """
        book = _book(actor, write=True)
        operator = _row(actor, Operator, operator_id, "operator_id", write=True, lock=True)
        addresses = {"eligibility_url": _operator_url(eligibility_url, "eligibility_url")}
        for name, value in (
            ("authorization_url", authorization_url),
            ("authorization_status_url", authorization_status_url),
        ):
            if value is not None:
                addresses[name] = _operator_url(value, name, required=False)
        login_name = login.strip() if isinstance(login, str) else ""
        if not 1 <= len(login_name) <= 20 or not login_name.isascii() or not login_name.isprintable():
            raise InvalidInput({"login": [gettext("Use de 1 a 20 caracteres, sem acento.")]})
        if not isinstance(password, str) or len(password) > 100:
            raise InvalidInput({"password": [gettext("Use até 100 caracteres.")]})
        if type(is_active) is not bool:
            raise InvalidInput({"is_active": [gettext("Informe se o webservice está ativo.")]})
        row = OperatorWebservice.objects.select_for_update().filter(operator=operator).first()
        if row is None:
            if expected_revision is not None:
                raise Conflict("stale_revision")
            if not password:
                raise InvalidInput({"password": [gettext("Informe a senha do prestador na operadora.")]})
            row = OperatorWebservice(organization_id=book.organization_id, operator=operator)
        else:
            _check_revision(row, expected_revision)
        for field_name, address in addresses.items():
            setattr(row, field_name, address)
        row.login, row.is_active = login_name, is_active
        if password:
            row.password = password
        row.save()
        row.refresh_from_db()
        return _webservice_info(row)

    # ---------------------------------------------------------------- the eligibility check (#111)

    @service_method(read_only=True, since="0.4.0")
    def appointment_eligibility(self, *, actor: Any, appointment_id: UUID) -> EligibilityPanel:
        """The eligibility of the appointment's card: the last check and whether a new one can be asked.

        Autorização: leitura do livro e da consulta (e do paciente, para a carteirinha).
        Erros: NotFound para livro ou consulta ilegíveis.
        Efeitos: nenhum.
        """
        book = _book(actor)
        appointment, coverage, operator, blocked = _eligibility_target(actor, book, appointment_id)
        del appointment, coverage
        latest = (
            _queryset(EligibilityCheck, actor)
            .filter(book=book, appointment_id=as_uuid(appointment_id, field="appointment_id"))
            .first()
        )
        return EligibilityPanel(
            book.organization_id,
            operator.name if operator is not None else "",
            blocked,
            _eligibility_info(latest) if latest is not None else None,
        )

    @service_method(read_only=False, since="0.4.0")
    def request_eligibility(self, *, actor: Any, appointment_id: UUID, idempotency_key: str) -> None:
        """Ask the operator, by its webservice, whether the appointment's card is eligible (ADR 6).

        The reception asks it: who reads the book and the appointment. The check is recorded and the
        operator called in a system job of the core; the panel shows "Consultando" until the answer.
        The same key asks once.
        Autorização: leitura do livro, da consulta e do paciente.
        Erros: NotFound; InvalidInput para a chave; Conflict("not_insurance", "no_card", "no_operator",
        "no_webservice").
        Efeitos: enfileira o job ``med_insurance.check_eligibility``, que grava a consulta e enfileira
        ``med_insurance.call_eligibility``, que chama a operadora (efeito externo).
        """
        from skeleton.service_api.jobs import JobService

        from .jobs import ELIGIBILITY_JOB

        key = _key(idempotency_key)
        book = _book(actor)
        appointment, coverage, operator, blocked = _eligibility_target(actor, book, appointment_id)
        if blocked:
            raise Conflict(blocked)
        JobService().enqueue(
            actor=actor,
            job_type=ELIGIBILITY_JOB,
            payload=(
                ("appointment_id", str(appointment.sysid)),
                ("patient_id", str(appointment.patient_id)),
                ("coverage_id", str(coverage.sysid)),
                ("operator_id", str(operator.sysid)),
                ("requested_by", str(actor.pk)),
                ("request", key),
            ),
            idempotency_key=f"insurance-eligibility:{appointment.sysid}:{key}",
        )

    # ---------------------------------------------------------------- the prior authorization (#241)

    @service_method(read_only=True, since="0.5.0")
    def appointment_authorization(self, *, actor: Any, appointment_id: UUID) -> AuthorizationPanel:
        """The prior authorization of the appointment's procedure, and what the actor can do about it.

        The professional of the appointment gets it without reading the book: only the operator's name
        and the situation of this appointment. The clinical indication comes only to who wrote it.
        Autorização: leitura da consulta e do paciente, e do livro ou ser o profissional da consulta.
        Erros: NotFound para consulta ilegível ou quem não é nem um nem outro.
        Efeitos: nenhum.
        """
        from .jobs import WAITING, is_stale

        target = _authorization_target(actor, appointment_id)
        latest = target.latest
        info = _authorization_info(latest) if latest is not None else None
        text = ""
        if latest is not None and latest.indication_id is not None:
            text = (
                _queryset(ClinicalIndication, actor).filter(pk=latest.indication_id).values_list("text", flat=True)
            ).first() or ""
        return AuthorizationPanel(
            target.book.organization_id,
            target.operator.name if target.operator is not None else "",
            target.blocked,
            info,
            latest is not None
            and latest.status in WAITING
            and (not info.waiting or is_stale(latest))
            and _webservice_url(latest.operator_id, "authorization_status_url") != "",
            target.is_professional,
            text,
        )

    @service_method(read_only=False, since="0.5.0")
    def request_authorization(
        self, *, actor: Any, appointment_id: UUID, idempotency_key: str, indication: str = ""
    ) -> None:
        """Ask the operator to authorize the appointment's procedure, by its webservice (ADR 11).

        The reception asks without any clinical data. ``indication`` (up to 500 characters) is health
        data that goes to the operator: only the professional of the appointment gives it, and it is
        kept in a record only that person reads. The request is recorded and sent in system jobs of
        the core; the same key asks once, and an appointment has one open authorization.
        Autorização: leitura da consulta e do paciente, e do livro ou ser o profissional da consulta;
        com ``indication``, ser o profissional da consulta e ``create`` na tabela da indicação.
        Erros: NotFound; Forbidden para a indicação de quem não é o profissional; InvalidInput
        (``indication``, a chave); Conflict("not_insurance", "no_card", "no_operator", "no_webservice",
        "no_procedure", "no_billing_data", "guide_issued", "already_open").
        Efeitos: grava a indicação e enfileira o job ``med_insurance.request_authorization``, que grava
        o pedido e enfileira ``med_insurance.call_authorization``, que chama a operadora (efeito externo).
        """
        from skeleton.access.policies import has_table_permission
        from skeleton.service_api.jobs import JobService

        from .jobs import AUTHORIZATION_JOB

        request = uuid.uuid5(uuid.NAMESPACE_URL, _key(idempotency_key)).hex
        text = _text(indication, "indication", 500, required=False)
        target = _authorization_target(actor, appointment_id)
        if text and not (
            target.is_professional and has_table_permission(ClinicalIndication, user=actor, action="create")
        ):
            raise Forbidden()
        appointment = target.appointment
        note_id = _sysid(actor, "indication", f"{appointment.sysid}:{request}") if text else None
        if target.blocked == "already_open" and target.latest.pk == _authorization_id(
            target.book, appointment, request
        ):
            return  # the same request again
        if target.blocked:
            raise Conflict(target.blocked)
        with transaction.atomic():
            if note_id is not None and not ClinicalIndication.objects.filter(pk=note_id).exists():
                ClinicalIndication(
                    sysid=note_id,
                    organization_id=target.book.organization_id,
                    owner_id=actor.pk,
                    visibility="private",
                    appointment_id=appointment.sysid,
                    patient_id=appointment.patient_id,
                    text=text,
                ).save()
            JobService().enqueue(
                actor=actor,
                job_type=AUTHORIZATION_JOB,
                payload=(
                    ("appointment_id", str(appointment.sysid)),
                    ("patient_id", str(appointment.patient_id)),
                    ("coverage_id", str(target.coverage.sysid)),
                    ("operator_id", str(target.operator.sysid)),
                    ("procedure_code", target.procedure_code),
                    ("council_code", target.professional["council_code"]),
                    ("council_number", target.professional["council_number"]),
                    ("council_state", target.professional["council_state"]),
                    ("cbos", target.cbos),
                    ("indication_id", str(note_id or "")),
                    ("requested_by", str(actor.pk)),
                    ("request", request),
                ),
                idempotency_key=f"insurance-authorization:{appointment.sysid}:{request}",
            )

    @service_method(read_only=False, since="0.5.0")
    def refresh_authorization(self, *, actor: Any, appointment_id: UUID, idempotency_key: str) -> None:
        """Ask the operator the situation of the appointment's authorization, still to be decided (ADR 11).

        Autorização: a de ``appointment_authorization``.
        Erros: NotFound; InvalidInput para a chave; Conflict("not_waiting") quando não há autorização a
        decidir, Conflict("no_webservice") quando a operadora não tem o endereço da situação.
        Efeitos: enfileira o job ``med_insurance.refresh_authorization``, que chama a operadora (efeito externo).
        """
        from skeleton.service_api.jobs import JobService

        from .jobs import REFRESH_JOB, WAITING

        request = uuid.uuid5(uuid.NAMESPACE_URL, _key(idempotency_key)).hex
        latest = _authorization_target(actor, appointment_id).latest
        if latest is None or latest.status not in WAITING:
            raise Conflict("not_waiting")
        if not _webservice_url(latest.operator_id, "authorization_status_url"):
            raise Conflict("no_webservice")
        JobService().enqueue(
            actor=actor,
            job_type=REFRESH_JOB,
            payload=(("authorization_id", str(latest.pk)), ("request", request)),
            idempotency_key=f"insurance-authorization-refresh:{latest.pk}:{request}",
        )


ELIGIBILITY_REASONS = {
    "unavailable": gettext_lazy("A operadora não respondeu. Tente de novo mais tarde."),
    "host_not_declared": gettext_lazy("O endereço desta operadora ainda não foi liberado no Medvita."),
    "refused_host": gettext_lazy("O endereço da operadora foi recusado."),
    "invalid_url": gettext_lazy("O endereço da operadora é inválido."),
    "invalid_answer": gettext_lazy("A resposta da operadora não segue o padrão TISS."),
    "other_card": gettext_lazy("A resposta da operadora é de outra carteirinha."),
    "no_webservice": gettext_lazy("A operadora está sem webservice configurado."),
    "no_provider": gettext_lazy("Falta o CNPJ da clínica nos dados do faturamento."),
    "invalid_request": gettext_lazy("O pedido não segue o padrão TISS: confira os dados do faturamento."),
    "other_guide": gettext_lazy("A resposta da operadora é de outra guia."),
    "other_operator": gettext_lazy("A resposta não é da operadora desta carteirinha."),
}
TISS_FAULTS = {
    "LoginInvalido": gettext_lazy("login ou senha do prestador recusados"),
    "DestinatarioInvalido": gettext_lazy("operadora de destino recusada"),
    "RemetenteInvalido": gettext_lazy("clínica não reconhecida pela operadora"),
    "VersaoInvalida": gettext_lazy("versão do TISS recusada"),
    "HashInvalido": gettext_lazy("hash da mensagem recusado"),
    "SchemaInvalido": gettext_lazy("mensagem fora do esquema"),
}


def _reason_label(status: str, reason: str) -> str:
    """The reason of a check for the reception: the TISS label of each code, or the app's text."""
    from .tiss import domains

    if not reason:
        return ""
    if reason in ELIGIBILITY_REASONS:
        return str(ELIGIBILITY_REASONS[reason])
    refused = reason.startswith("refused:")
    labels = domains.gloss_reasons()
    codes = reason.removeprefix("refused:").split(",")
    text = "; ".join(str(TISS_FAULTS.get(code) or labels.get(code) or code) for code in codes if code)
    if refused:
        return gettext("A operadora recusou o pedido: %(reason)s.") % {"reason": text}
    return text


def _eligibility_info(row: EligibilityCheck) -> EligibilityInfo:
    from .jobs import STALE_AFTER

    status, reason = row.status, row.reason
    if status == EligibilityCheck.Status.QUEUED and row.created_at < timezone.now() - STALE_AFTER:
        status, reason = EligibilityCheck.Status.FAILED, "unavailable"  # the core stopped trying long ago
    return EligibilityInfo(
        row.pk,
        row.appointment_id,
        row.operator_id,
        status,
        reason,
        _reason_label(status, reason),
        row.card_valid_until,
        as_utc(row.created_at),
        as_utc(row.answered_at) if row.answered_at else None,
    )


def _webservice_info(row: OperatorWebservice) -> WebserviceInfo:
    return WebserviceInfo(
        row.pk,
        row.operator_id,
        row.eligibility_url,
        row.login,
        bool(row.password),
        row.is_active,
        row.revision,
        row.authorization_url,
        row.authorization_status_url,
    )


def _operator_url(value: object, field_name: str, *, required: bool = True) -> str:
    """An operator's address: ``https://``, a host, no credentials; empty only when not ``required``."""
    from urllib.parse import urlsplit

    url = value.strip() if isinstance(value, str) else ""
    if not url and not required and isinstance(value, str):
        return ""
    parts = urlsplit(url) if url else None
    if (
        parts is None
        or len(url) > 300
        or parts.scheme != "https"
        or not parts.hostname
        or "@" in parts.netloc
        or any(char.isspace() for char in url)
    ):
        raise InvalidInput({field_name: [gettext("Use o endereço https:// da operadora, sem usuário nem senha.")]})
    return url


def _webservice_url(operator_id: UUID, field_name: str) -> str:
    """The address of an operation of the operator's active webservice, or empty."""
    row = OperatorWebservice.objects.filter(operator_id=operator_id, is_active=True).first()
    return getattr(row, field_name) if row is not None and row.password else ""


def _eligibility_target(actor: Any, book: InsuranceBook, appointment_id: object) -> tuple[Any, Any, Any, str]:
    """The appointment, its card and the card's operator as the actor reads them, and why it cannot be checked."""
    from applications.med_patients.service_api import PatientService
    from applications.med_scheduling.service_api import SchedulingService

    appointment = (
        SchedulingService()
        .appointment(actor=actor, appointment_id=as_uuid(appointment_id, field="appointment_id"))
        .appointment
    )
    if appointment.payment_kind != "insurance":
        return appointment, None, None, "not_insurance"
    if appointment.coverage_id is None:
        return appointment, None, None, "no_card"
    try:
        coverage = PatientService().coverage(actor=actor, coverage_id=appointment.coverage_id)
    except NotFound:
        return appointment, None, None, "no_card"
    if coverage.patient_id != appointment.patient_id or not coverage.card_number:
        return appointment, None, None, "no_card"
    operators = _views(book)[0]
    found = services.operator_for(coverage, operators)
    if found is None:
        return appointment, coverage, None, "no_operator"
    operator = Operator.objects.get(pk=found.sysid)
    service = OperatorWebservice.objects.filter(operator=operator, is_active=True).first()
    if service is None or not service.password:
        return appointment, coverage, operator, "no_webservice"
    return appointment, coverage, operator, ""


@dataclass(frozen=True, slots=True)
class _AuthorizationTarget:
    """An appointment, what its authorization request needs and why it cannot be asked (``blocked``)."""

    book: InsuranceBook
    appointment: Any
    is_professional: bool
    latest: Authorization | None
    blocked: str
    coverage: Any = None
    operator: Operator | None = None
    procedure_code: str = ""
    professional: dict[str, str] = field(default_factory=dict)
    cbos: str = ""


def _authorization_id(book: InsuranceBook, appointment: Any, request: str) -> UUID:
    from .jobs import check_id

    return check_id(book.organization_id, appointment.sysid, f"authorization:{request}")


def _is_professional(actor: Any, professional_id: UUID | None) -> bool:
    """Whether the actor is the professional of the appointment and may hold a clinical indication."""
    from applications.med_scheduling.service_api import SchedulingService
    from skeleton.access.policies import has_table_permission

    if professional_id is None or not has_table_permission(ClinicalIndication, user=actor, action="read"):
        return False
    mine = SchedulingService().my_professional(actor=actor)
    return mine is not None and mine.sysid == professional_id


def _authorization_target(actor: Any, appointment_id: object) -> _AuthorizationTarget:
    """What the actor may ask of the operator about the appointment (ADR 11).

    Who does not read the book passes only as the professional of the appointment: the book is then
    read for this appointment alone, and nothing of it leaves but the operator's name.
    """
    from applications.med_scheduling.service_api import SchedulingService

    from .jobs import OPEN, is_stale
    from .tiss import domains

    appointment = (
        SchedulingService()
        .appointment(actor=actor, appointment_id=as_uuid(appointment_id, field="appointment_id"))
        .appointment
    )
    mine = _is_professional(actor, appointment.professional_id)
    book = InsuranceBook.objects.order_by("created_at").first() if mine else _book(actor)
    if book is None:
        raise NotFound()
    latest = Authorization.objects.filter(book=book, appointment_id=appointment.sysid).first()
    _appointment, coverage, operator, blocked = _eligibility_target(actor, book, appointment.sysid)
    del _appointment
    code = (appointment.billing_code or "").strip()
    professional: dict[str, str] = {}
    cbos = ""
    if not blocked:
        professional = _professional(actor, appointment.professional_id)
        cbos = (
            ProfessionalCode.objects.filter(book=book, professional_id=appointment.professional_id)
            .values_list("cbos", flat=True)
            .first()
            or ""
        )
        complete = (
            book.provider_name
            and cbos
            and professional["council_code"]
            and 1 <= len(professional["council_number"]) <= 15
            and professional["council_state"] in domains.uf_codes()
        )
        if not _webservice_url(operator.pk, "authorization_url"):
            blocked = "no_webservice"
        elif latest is not None and latest.status in OPEN and not (latest.status == "queued" and is_stale(latest)):
            blocked = "already_open"
        elif Guide.objects.filter(appointment_id=appointment.sysid, status=Guide.Status.ISSUED).exists():
            blocked = "guide_issued"
        elif not services.is_tuss_code(code) or not TussProcedure.objects.filter(code=code).exists():
            blocked = "no_procedure"
        elif not complete:
            blocked = "no_billing_data"
    return _AuthorizationTarget(book, appointment, mine, latest, blocked, coverage, operator, code, professional, cbos)


def _authorization_info(row: Authorization) -> AuthorizationInfo:
    from .jobs import is_stale

    status, reason = row.status, row.reason
    waiting = row.answered_at is None or row.answered_at < row.asked_at
    if waiting and is_stale(row):
        waiting, reason = False, "unavailable"  # the core stopped trying long ago
        if status == Authorization.Status.QUEUED:
            status = Authorization.Status.FAILED
    return AuthorizationInfo(
        row.pk,
        row.appointment_id,
        row.operator_id,
        status,
        reason,
        _reason_label(status, reason),
        row.procedure_code,
        row.procedure_term,
        row.guide_number,
        row.operator_guide_number,
        row.authorization_code,
        row.authorized_on,
        row.valid_until,
        row.indication_id is not None,
        waiting,
        as_utc(row.asked_at),
        as_utc(row.answered_at) if row.answered_at else None,
    )
