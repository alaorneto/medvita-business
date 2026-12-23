"""PackagesService: packages of sessions, recurring plans and quotes, each one turned into charges of the finance.

The contract of the suite: keyword-only methods with ``actor``, frozen DTOs, ``expected_revision``
on changes, ``idempotency_key`` on creations. The reception and the finance work on the book
(``PackageBook``); the patient, the appointment type and the charges are read and made through the
services of Medvita Core, never their tables. Money is in integer centavos.

The charge of a package and of a quote is made at the desk by the person who sells (her desk
permission); the charge of a cycle of a plan is made by the app's job in the system, by the
finance's ``create_charge_by_origin``, with the cycle as its origin, so a job that runs twice
makes one charge.
"""

from __future__ import annotations

import calendar
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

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

from .models import Cycle, Membership, PackageBook, PatientPackage, Product, Quote, QuoteItem, SessionUse

APP_LABEL = "med_packages"
BOOK_TABLE = "med_packages.packagebook"
QUOTE_SEQUENCE = "med_packages.quote"
CYCLE_JOB = "med_packages.cycle"
MAX_ITEMS = 30
MAX_SESSIONS = 200
PAGE_SIZE = 25
# A package or a quote about to lose its validity asks for a call this many days before.
EXPIRING_DAYS = 7


# ------------------------------------------------------------------------------------ DTOs


@dataclass(frozen=True, slots=True)
class BookInfo:
    sysid: UUID
    name: str
    writable: bool
    revision: int


@dataclass(frozen=True, slots=True)
class ProductInput:
    """A package (``sessions`` and optionally ``validity_days`` and ``appointment_type_id``) or a plan (``interval_months``)."""

    kind: str
    name: str
    amount: int
    code: str = ""
    sessions: int = 0
    validity_days: int = 0
    appointment_type_id: UUID | None = None
    interval_months: int = 0


@dataclass(frozen=True, slots=True)
class ProductInfo:
    sysid: UUID
    kind: str
    name: str
    code: str
    amount: int
    sessions: int
    validity_days: int
    appointment_type_id: UUID | None
    interval_months: int
    is_active: bool
    revision: int


@dataclass(frozen=True, slots=True)
class PackageInfo:
    """A patient's package; ``state`` is active, exhausted, expired or cancelled.

    ``attention`` (since 0.6.0) of an active one is ``expiring`` (its validity ends in 7 days or
    less), ``ending`` (one session left) or empty.
    """

    sysid: UUID
    patient_id: UUID
    product_id: UUID
    name: str
    sessions_total: int
    sessions_used: int
    sessions_left: int
    amount: int
    appointment_type_id: UUID | None
    purchased_on: date
    expires_on: date | None
    charge_id: UUID | None
    state: str
    revision: int
    attention: str = ""


@dataclass(frozen=True, slots=True)
class SoldPackages:
    """A page of the packages sold to every patient (#231), and how many ask for a call."""

    items: tuple[PackageInfo, ...]
    total: int
    page: int
    pages: int
    ending: int
    expiring: int


@dataclass(frozen=True, slots=True)
class PackageSales:
    """What the clinic sold of packages in a period: how many, and their total in centavos."""

    count: int
    amount: int


@dataclass(frozen=True, slots=True)
class CycleInfo:
    number: int
    starts_on: date
    ends_on: date
    charge_id: UUID | None
    error: str


@dataclass(frozen=True, slots=True)
class MembershipInfo:
    sysid: UUID
    patient_id: UUID
    product_id: UUID
    name: str
    amount: int
    interval_months: int
    starts_on: date
    status: str
    cancelled_on: date | None
    next_cycle_on: date | None
    cycles: tuple[CycleInfo, ...]
    revision: int


@dataclass(frozen=True, slots=True)
class QuoteItemInput:
    """A line: ``price_item_id`` of the price list, or a free ``description`` with ``unit_amount``."""

    quantity: int = 1
    price_item_id: UUID | None = None
    description: str = ""
    unit_amount: int | None = None
    discount_amount: int = 0


@dataclass(frozen=True, slots=True)
class QuoteItemInfo:
    code: str
    description: str
    quantity: int
    unit_amount: int
    discount_amount: int
    total: int


@dataclass(frozen=True, slots=True)
class QuoteInfo:
    """A quote; ``state`` is open, expired, approved or cancelled."""

    sysid: UUID
    patient_id: UUID
    code: str
    issued_on: date
    valid_until: date
    note: str
    total: int
    state: str
    approved_at: datetime | None
    approved_by_id: UUID | None
    approval_via: str
    charge_id: UUID | None
    items: tuple[QuoteItemInfo, ...]
    revision: int


@dataclass(frozen=True, slots=True)
class QuotePage:
    """A page of the quotes of every patient (#231), without their lines (``items`` of each is empty)."""

    items: tuple[QuoteInfo, ...]
    total: int
    page: int
    pages: int


@dataclass(frozen=True, slots=True)
class PatientSummary:
    """What the patient's tab shows (#64)."""

    packages: tuple[PackageInfo, ...]
    memberships: tuple[MembershipInfo, ...]
    quotes: tuple[QuoteInfo, ...]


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


def _date(value: object, field_name: str) -> date:
    if not isinstance(value, date) or isinstance(value, datetime):
        raise InvalidInput({field_name: [gettext("Informe uma data.")]})
    return value


def _sysid(actor: Any, kind: str, key: str) -> UUID:
    from skeleton.tenancy.context import current_context

    organization = current_context().organization_id
    return uuid.uuid5(uuid.NAMESPACE_URL, f"med-packages:{kind}:{organization}:{actor.pk}:{_key(key)}")


def _queryset(model: type, actor: Any, action: str = "read") -> Any:
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        return authorized_queryset(model, user=actor, action=action)
    except PermissionDenied:
        return model.objects.none()


def _book(actor: Any, *, write: bool = False) -> PackageBook:
    """The organization's book: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    found = _queryset(PackageBook, actor, "update" if write else "read").first()
    if found is None and write and _queryset(PackageBook, actor).exists():
        raise Forbidden()
    if found is None:
        raise NotFound()
    return found


def _row(actor: Any, model: type, sysid: object, field_name: str, *, write: bool = False) -> Any:
    book = _book(actor, write=write)
    row = _queryset(model, actor).filter(pk=as_uuid(sysid, field=field_name), book=book).first()
    if row is None:
        raise NotFound()
    return row


def _patient(actor: Any, patient_id: object) -> UUID:
    """The patient the actor reads, by the patients' service; ``NotFound`` otherwise."""
    from applications.med_patients.service_api import PatientService

    return PatientService().header(actor=actor, patient_id=as_uuid(patient_id, field="patient_id")).sysid


def _found_patients(actor: Any, query: object) -> tuple[UUID, ...] | None:
    """The patients a search finds, by the patients' service (at most 100); ``None`` without a search."""
    from applications.med_patients.service_api import PatientService

    if not isinstance(query, str) or len(query) > 100:
        raise InvalidInput({"query": [gettext("Use até 100 caracteres.")]})
    if not query.strip():
        return None
    return tuple(item.sysid for item in PatientService().search(actor=actor, query=query.strip(), page_size=100).items)


def _page(rows: Any, page: object) -> tuple[Any, int, int, int]:
    """The rows of a page, how many there are, the page and how many pages."""
    if type(page) is not int or page < 1:
        raise InvalidInput({"page": [gettext("Informe a página.")]})
    total = rows.count()
    pages = max((total + PAGE_SIZE - 1) // PAGE_SIZE, 1)
    page = min(page, pages)
    return rows[(page - 1) * PAGE_SIZE : page * PAGE_SIZE], total, page, pages


def _text(value: object, field_name: str, limit: int, *, required: bool = True) -> str:
    if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
        raise InvalidInput({field_name: [gettext("Use até %(n)s caracteres.") % {"n": limit}]})
    return value.strip()


def _int(value: object, field_name: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise InvalidInput({field_name: [gettext("Use um número de %(low)s a %(high)s.") % {"low": low, "high": high}]})
    return value


def add_months(day: date, months: int) -> date:
    """The same day ``months`` later, the month's last day when it has fewer (31/01 + 1 = 28 or 29/02)."""
    total = day.month - 1 + months
    year, month = day.year + total // 12, total % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def cycle_window(starts_on: date, interval_months: int, number: int) -> tuple[date, date]:
    """The days of cycle ``number`` (1-based): from its start to the day before the next one."""
    first = add_months(starts_on, interval_months * (number - 1))
    return first, add_months(starts_on, interval_months * number) - timedelta(days=1)


def package_state(row: PatientPackage, used: int, today: date) -> str:
    if row.status == PatientPackage.Status.CANCELLED:
        return "cancelled"
    if used >= row.sessions_total:
        return "exhausted"
    if row.expires_on is not None and today > row.expires_on:
        return "expired"
    return "active"


def quote_state(row: Quote, today: date) -> str:
    if row.status != Quote.Status.OPEN:
        return row.status
    return "expired" if today > row.valid_until else "open"


def product_info(row: Product) -> ProductInfo:
    return ProductInfo(
        row.pk,
        row.kind,
        row.name,
        row.code,
        row.amount,
        row.sessions,
        row.validity_days,
        row.appointment_type_id,
        row.interval_months,
        row.is_active,
        row.revision,
    )


def package_attention(state: str, left: int, used: int, expires_on: date | None, today: date) -> str:
    """Why an active package asks for a call: its validity ends first, then its sessions."""
    if state != "active":
        return ""
    if expires_on is not None and expires_on <= today + timedelta(days=EXPIRING_DAYS):
        return "expiring"
    return "ending" if left == 1 and used else ""


def with_used(rows: Any) -> Any:
    """The packages with ``used``, their sessions used, in the same query."""
    from django.db.models import Count, IntegerField, OuterRef, Subquery
    from django.db.models.functions import Coalesce

    uses = (
        SessionUse.objects.filter(package=OuterRef("pk"))
        .order_by()
        .values("package")
        .annotate(total=Count("pk"))
        .values("total")
    )
    return rows.annotate(used=Coalesce(Subquery(uses, output_field=IntegerField()), 0))


def package_info(row: PatientPackage, today: date) -> PackageInfo:
    used = getattr(row, "used", None)
    if used is None:
        used = SessionUse.objects.filter(package=row).count()
    state, left = package_state(row, used, today), max(row.sessions_total - used, 0)
    return PackageInfo(
        row.pk,
        row.patient_id,
        row.product_id,
        row.name,
        row.sessions_total,
        used,
        left,
        row.amount,
        row.appointment_type_id,
        row.purchased_on,
        row.expires_on,
        row.charge_id,
        state,
        row.revision,
        package_attention(state, left, used, row.expires_on, today),
    )


def _grouped(rows: Any, parent: str) -> dict[UUID, list[Any]]:
    found: dict[UUID, list[Any]] = {}
    for row in rows:
        found.setdefault(getattr(row, parent), []).append(row)
    return found


def membership_info(row: Membership, cycle_rows: Any = None) -> MembershipInfo:
    """``cycle_rows`` are its cycles when a list read them all at once."""
    cycles = tuple(
        CycleInfo(item.number, item.starts_on, item.ends_on, item.charge_id, item.error)
        for item in (Cycle.objects.filter(membership=row) if cycle_rows is None else cycle_rows)
    )
    following = None
    if row.status == Membership.Status.ACTIVE:
        following = cycle_window(row.starts_on, row.interval_months, len(cycles) + 1)[0]
    return MembershipInfo(
        row.pk,
        row.patient_id,
        row.product_id,
        row.name,
        row.amount,
        row.interval_months,
        row.starts_on,
        row.status,
        row.cancelled_on,
        following,
        cycles,
        row.revision,
    )


def quote_info(row: Quote, today: date, item_rows: Any = None) -> QuoteInfo:
    """``item_rows`` are its lines when a list read them all at once (or leaves them out)."""
    items = tuple(
        QuoteItemInfo(
            item.code,
            item.description,
            item.quantity,
            item.unit_amount,
            item.discount_amount,
            item.quantity * item.unit_amount - item.discount_amount,
        )
        for item in (QuoteItem.objects.filter(quote=row) if item_rows is None else item_rows)
    )
    return QuoteInfo(
        row.pk,
        row.patient_id,
        row.code,
        row.issued_on,
        row.valid_until,
        row.note,
        row.total,
        quote_state(row, today),
        as_utc(row.approved_at) if row.approved_at else None,
        row.approved_by_id,
        row.approval_via,
        row.charge_id,
        items,
        row.revision,
    )


def _charge(actor: Any, *, patient_id: UUID, items: tuple[Any, ...], origin_key: str, key: str) -> UUID:
    """A charge of the patient at the actor's default desk, with this app as its origin."""
    from django.db import transaction

    from applications.med_finance.service_api import FinanceService

    with transaction.atomic():
        detail = FinanceService().create_charge(
            actor=actor,
            patient_id=patient_id,
            items=items,
            origin_app=APP_LABEL,
            origin_key=origin_key,
            idempotency_key=key,
        )
    return detail.charge.sysid


def schedule_cycle(actor: Any, membership: Membership, number: int) -> None:
    """Ask the core for the job of cycle ``number``, to run on the day the cycle starts."""
    from zoneinfo import ZoneInfo

    from applications.med_patients.service_api import clinic_timezone
    from skeleton.service_api.jobs import JobService

    first, _ = cycle_window(membership.starts_on, membership.interval_months, number)
    zone = ZoneInfo(clinic_timezone(actor=actor).name)
    JobService().enqueue(
        actor=actor,
        job_type=CYCLE_JOB,
        payload=(("membership_id", str(membership.pk)),),
        idempotency_key=f"cycle:{membership.pk}:{number}",
        run_after=datetime(first.year, first.month, first.day, 6, tzinfo=zone),
    )


# ------------------------------------------------------------------------------------ service


class PackagesService(ServiceAPI):
    """Packages of sessions, recurring plans and quotes of the clinic's patients."""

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
        if not has_table_permission(PackageBook, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-packages:book:{organization}:{idempotency_key}")
        existing = PackageBook.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up")
            return BookInfo(existing.pk, existing.name, True, existing.revision)
        book = PackageBook(
            sysid=sysid, organization_id=organization, owner_id=actor.pk, visibility="private", name=gettext("Pacotes")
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
        return BookInfo(book.pk, book.name, _queryset(PackageBook, actor, "update").exists(), book.revision)

    @service_method(read_only=True, since="0.4.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has its book (the setup step).

        Autorização: vínculo ativo do ator; não revela o livro.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        return PackageBook.objects.exists()

    # ---------------------------------------------------------------- products

    @service_method(read_only=True, since="0.4.0")
    def products(self, *, actor: Any, kind: str | None = None, active_only: bool = False) -> tuple[ProductInfo, ...]:
        """The packages and plans the clinic sells.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        rows = _queryset(Product, actor).filter(book=_book(actor))
        if kind is not None:
            rows = rows.filter(kind=kind)
        if active_only:
            rows = rows.filter(is_active=True)
        return tuple(product_info(row) for row in rows[:200])

    @service_method(read_only=False, since="0.4.0")
    def add_product(self, *, actor: Any, data: ProductInput, idempotency_key: str) -> ProductInfo:
        """A package of sessions (#61) or a recurring plan (#62) to sell.

        Autorização: alteração no livro; leitura da agenda para o tipo de consulta.
        Erros: NotFound; Forbidden; InvalidInput para tipo, nome, código, valor, sessões (1 a 200),
        validade (até 1.095 dias), intervalo (1 a 12 meses) ou tipo de consulta ilegível.
        Efeitos: grava o produto. A mesma chave devolve o já criado.
        """
        from applications.med_scheduling.service_api import SchedulingService

        book = _book(actor, write=True)
        sysid = _sysid(actor, "product", idempotency_key)
        existing = Product.objects.filter(pk=sysid).first()
        if existing is not None:
            return product_info(existing)
        if not isinstance(data, ProductInput) or data.kind not in Product.Kind.values:
            raise InvalidInput({"kind": [gettext("Escolha pacote de sessões ou plano recorrente.")]})
        values: dict[str, Any] = {
            "kind": data.kind,
            "name": _text(data.name, "name", 120),
            "code": _text(data.code, "code", 40, required=False),
            "amount": _int(data.amount, "amount", 1, 100_000_000),
        }
        if data.kind == Product.Kind.PACKAGE:
            values["sessions"] = _int(data.sessions, "sessions", 1, MAX_SESSIONS)
            values["validity_days"] = _int(data.validity_days, "validity_days", 0, 1095)
            if data.appointment_type_id is not None:
                wanted = as_uuid(data.appointment_type_id, field="appointment_type_id")
                kinds = {item.sysid for item in SchedulingService().appointment_types(actor=actor, active_only=False)}
                if wanted not in kinds:
                    raise InvalidInput(
                        {"appointment_type_id": [gettext("Escolha um tipo de consulta do consultório.")]}
                    )
                values["appointment_type_id"] = wanted
        else:
            values["interval_months"] = _int(data.interval_months, "interval_months", 1, 12)
        row = Product(sysid=sysid, organization_id=book.organization_id, book=book, **values)
        row.save()
        return product_info(row)

    @service_method(read_only=False, since="0.4.0")
    def set_product_active(self, *, actor: Any, product_id: UUID, active: bool, expected_revision: int) -> ProductInfo:
        """Stop selling a product, or sell it again; what was sold stays as it is.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("stale_revision").
        Efeitos: grava ``is_active``.
        """
        row = _row(actor, Product, product_id, "product_id", write=True)
        _check_revision(row, expected_revision)
        row.is_active = bool(active)
        row.save(update_fields={"is_active"})
        return product_info(row)

    # ---------------------------------------------------------------- packages

    @service_method(read_only=False, since="0.4.0")
    def sell_package(self, *, actor: Any, patient_id: UUID, product_id: UUID, idempotency_key: str) -> PackageInfo:
        """Sell a package to a patient: its charge at the desk, then a session per completed visit (#61).

        Autorização: alteração no livro; leitura do paciente; alteração no caixa padrão.
        Erros: NotFound; Forbidden; InvalidInput para produto inativo ou que não é pacote, e os
        erros da conta do financeiro; Conflict("ledger_rejected").
        Efeitos: grava o pacote e cria a conta confirmada com a origem da app. A mesma chave devolve o já vendido.
        """
        from applications.med_finance.service_api import ChargeItemInput

        book = _book(actor, write=True)
        sysid = _sysid(actor, "package", idempotency_key)
        existing = PatientPackage.objects.filter(pk=sysid).first()
        if existing is not None:
            return package_info(existing, _today())
        patient = _patient(actor, patient_id)
        product = _row(actor, Product, product_id, "product_id")
        if product.kind != Product.Kind.PACKAGE or not product.is_active:
            raise InvalidInput({"product_id": [gettext("Escolha um pacote de sessões à venda.")]})
        today = _today()
        row = PatientPackage(
            sysid=sysid,
            organization_id=book.organization_id,
            book=book,
            product=product,
            patient_id=patient,
            name=product.name,
            sessions_total=product.sessions,
            amount=product.amount,
            appointment_type_id=product.appointment_type_id,
            purchased_on=today,
            expires_on=today + timedelta(days=product.validity_days) if product.validity_days else None,
        )
        row.save()
        item = ChargeItemInput(
            code=product.code,
            description=gettext("%(name)s (%(n)s sessões)") % {"name": product.name, "n": product.sessions},
            unit_amount=product.amount,
        )
        row.charge_id = _charge(
            actor, patient_id=patient, items=(item,), origin_key=f"package:{row.pk}", key=f"package-{row.pk}"
        )
        row.save(update_fields={"charge_id"})
        return package_info(row, today)

    @service_method(read_only=True, since="0.4.0")
    def packages(self, *, actor: Any, patient_id: UUID) -> tuple[PackageInfo, ...]:
        """A patient's packages, the latest first, with the sessions left.

        Autorização: leitura do livro e do paciente.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        book = _book(actor)
        patient = _patient(actor, patient_id)
        today = _today()
        rows = with_used(_queryset(PatientPackage, actor).filter(book=book, patient_id=patient))
        return tuple(package_info(row, today) for row in rows[:100])

    @service_method(read_only=True, since="0.6.0")
    def package(self, *, actor: Any, package_id: UUID) -> PackageInfo:
        """One package sold (#231).

        Autorização: leitura do livro e do paciente.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        row = _row(actor, PatientPackage, package_id, "package_id")
        _patient(actor, row.patient_id)
        return package_info(row, _today())

    @service_method(read_only=True, since="0.6.0")
    def sold_packages(self, *, actor: Any, attention: str = "", query: str = "", page: int = 1) -> SoldPackages:
        """The packages sold to every patient, 25 a page: the ones in use first, by the end of the validity (#231).

        ``attention`` keeps only the ones ``expiring`` or ``ending``; ``query`` is a search of the
        registry (name, CPF, code or phone), never kept.
        Autorização: leitura do livro; a busca só acha pacientes que o ator lê. Quem lê o livro vê o
        pacote de um paciente que não lê sem o nome dele (``patient_id`` só).
        Erros: NotFound sem livro legível; InvalidInput para filtro, busca ou página inválidos.
        Efeitos: nenhum.
        """
        from django.db.models import BooleanField, Case, F, Q, Value, When

        if attention not in ("", "expiring", "ending"):
            raise InvalidInput({"attention": [gettext("Escolha um filtro da lista.")]})
        book, today = _book(actor), _today()
        active = Q(status=PatientPackage.Status.ACTIVE, used__lt=F("sessions_total")) & (
            Q(expires_on__isnull=True) | Q(expires_on__gte=today)
        )
        expiring = active & Q(expires_on__lte=today + timedelta(days=EXPIRING_DAYS))
        ending = (
            active
            & Q(used__gte=1, used=F("sessions_total") - 1)
            & ~Q(expires_on__isnull=False, expires_on__lte=today + timedelta(days=EXPIRING_DAYS))
        )
        rows = with_used(_queryset(PatientPackage, actor).filter(book=book))
        counts = (rows.filter(ending).count(), rows.filter(expiring).count())
        found = _found_patients(actor, query)
        if found is not None:
            rows = rows.filter(patient_id__in=found)
        if attention:
            rows = rows.filter(expiring if attention == "expiring" else ending)
        rows = rows.annotate(
            in_use=Case(When(active, then=Value(True)), default=Value(False), output_field=BooleanField())
        ).order_by("-in_use", F("expires_on").asc(nulls_last=True), "-purchased_on", "sysid")
        items, total, page, pages = _page(rows, page)
        return SoldPackages(tuple(package_info(row, today) for row in items), total, page, pages, *counts)

    @service_method(read_only=True, since="0.6.0")
    def sales(self, *, actor: Any, start: date, end: date) -> PackageSales:
        """How many packages were sold from ``start`` to ``end`` and their total; the cancelled ones left out (#231).

        Autorização: leitura do livro.
        Erros: NotFound; InvalidInput para datas inválidas ou mais de 366 dias.
        Efeitos: nenhum.
        """
        from django.db.models import Count, Sum

        first, last = _date(start, "start"), _date(end, "end")
        if not timedelta() <= last - first <= timedelta(days=366):
            raise InvalidInput({"end": [gettext("Escolha um período de até um ano.")]})
        found = (
            _queryset(PatientPackage, actor)
            .filter(book=_book(actor), purchased_on__range=(first, last))
            .exclude(status=PatientPackage.Status.CANCELLED)
            .aggregate(count=Count("pk"), amount=Sum("amount"))
        )
        return PackageSales(found["count"], found["amount"] or 0)

    @service_method(read_only=False, since="0.4.0")
    def cancel_package(self, *, actor: Any, package_id: UUID, expected_revision: int) -> PackageInfo:
        """Cancel a package: no session is used from it any more. The charge is the finance's to settle.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("stale_revision", "already_cancelled").
        Efeitos: grava a situação.
        """
        row = _row(actor, PatientPackage, package_id, "package_id", write=True)
        _check_revision(row, expected_revision)
        if row.status == PatientPackage.Status.CANCELLED:
            raise Conflict("already_cancelled")
        row.status = PatientPackage.Status.CANCELLED
        row.save(update_fields={"status"})
        return package_info(row, _today())

    # ---------------------------------------------------------------- plans

    @service_method(read_only=False, since="0.4.0")
    def join_plan(
        self, *, actor: Any, patient_id: UUID, product_id: UUID, starts_on: date, idempotency_key: str
    ) -> MembershipInfo:
        """Put a patient in a recurring plan: a charge per cycle from ``starts_on`` until cancelled (#62).

        Autorização: alteração no livro; leitura do paciente.
        Erros: NotFound; Forbidden; InvalidInput para produto inativo ou que não é plano, ou início
        mais de 31 dias antes de hoje; Conflict("already_member") com adesão ativa ao mesmo plano.
        Efeitos: grava a adesão e pede ao núcleo a tarefa do primeiro ciclo, no dia em que começa.
        A mesma chave devolve a já feita.
        """
        book = _book(actor, write=True)
        sysid = _sysid(actor, "membership", idempotency_key)
        existing = Membership.objects.filter(pk=sysid).first()
        if existing is not None:
            return membership_info(existing)
        patient = _patient(actor, patient_id)
        product = _row(actor, Product, product_id, "product_id")
        if product.kind != Product.Kind.PLAN or not product.is_active:
            raise InvalidInput({"product_id": [gettext("Escolha um plano recorrente à venda.")]})
        start = _date(starts_on, "starts_on")
        if start < _today() - timedelta(days=31):
            raise InvalidInput({"starts_on": [gettext("O plano começa até 31 dias antes de hoje.")]})
        if Membership.objects.filter(
            book=book, patient_id=patient, product=product, status=Membership.Status.ACTIVE
        ).exists():
            raise Conflict("already_member")
        row = Membership(
            sysid=sysid,
            organization_id=book.organization_id,
            book=book,
            product=product,
            patient_id=patient,
            name=product.name,
            amount=product.amount,
            interval_months=product.interval_months,
            starts_on=start,
        )
        row.save()
        schedule_cycle(actor, row, 1)
        return membership_info(row)

    @service_method(read_only=False, since="0.4.0")
    def cancel_membership(self, *, actor: Any, membership_id: UUID, expected_revision: int) -> MembershipInfo:
        """Cancel a membership: no cycle after today gets a charge; the ones made stay.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("stale_revision", "already_cancelled").
        Efeitos: grava a situação e o dia.
        """
        row = _row(actor, Membership, membership_id, "membership_id", write=True)
        _check_revision(row, expected_revision)
        if row.status == Membership.Status.CANCELLED:
            raise Conflict("already_cancelled")
        row.status, row.cancelled_on = Membership.Status.CANCELLED, _today()
        row.save(update_fields={"status", "cancelled_on"})
        return membership_info(row)

    @service_method(read_only=True, since="0.4.0")
    def memberships(self, *, actor: Any, patient_id: UUID) -> tuple[MembershipInfo, ...]:
        """A patient's memberships, with their cycles.

        Autorização: leitura do livro e do paciente.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        book = _book(actor)
        patient = _patient(actor, patient_id)
        rows = list(_queryset(Membership, actor).filter(book=book, patient_id=patient)[:100])
        cycles = _grouped(Cycle.objects.filter(membership__in=[row.pk for row in rows]), "membership_id")
        return tuple(membership_info(row, cycles.get(row.pk, [])) for row in rows)

    @service_method(read_only=True, since="0.6.0")
    def membership(self, *, actor: Any, membership_id: UUID) -> MembershipInfo:
        """One membership, with its cycles (#231).

        Autorização: leitura do livro e do paciente.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        row = _row(actor, Membership, membership_id, "membership_id")
        _patient(actor, row.patient_id)
        return membership_info(row)

    # ---------------------------------------------------------------- quotes

    @service_method(read_only=False, since="0.4.0")
    def create_quote(
        self,
        *,
        actor: Any,
        patient_id: UUID,
        items: tuple[QuoteItemInput, ...],
        valid_until: date,
        note: str = "",
        idempotency_key: str,
    ) -> QuoteInfo:
        """A quote of procedures for a patient, priced from the price list in force today (#63).

        Autorização: alteração no livro; leitura do paciente e da tabela de preços.
        Erros: NotFound; Forbidden; InvalidInput para itens (1 a 30), item da tabela ilegível ou
        inativo, descrição, quantidade, valor, desconto maior que a linha, validade antes de hoje
        ou depois de 1 ano, ou nota.
        Efeitos: grava o orçamento numerado e as linhas. A mesma chave devolve o já criado.
        """
        from applications.med_finance.service_api import FinanceService
        from skeleton.service_api.sequences import SequenceService

        book = _book(actor, write=True)
        sysid = _sysid(actor, "quote", idempotency_key)
        existing = Quote.objects.filter(pk=sysid).first()
        if existing is not None:
            return quote_info(existing, _today())
        patient = _patient(actor, patient_id)
        today = _today()
        until = _date(valid_until, "valid_until")
        if until < today or until > today + timedelta(days=366):
            raise InvalidInput({"valid_until": [gettext("A validade vai de hoje a um ano.")]})
        text = _text(note, "note", 300, required=False)
        if not isinstance(items, tuple) or not 1 <= len(items) <= MAX_ITEMS:
            raise InvalidInput({"items": [gettext("Informe de 1 a 30 itens.")]})
        prices = {item.sysid: item for item in FinanceService().price_items(actor=actor)}
        lines = []
        for item in items:
            if not isinstance(item, QuoteItemInput):
                raise InvalidInput({"items": [gettext("Informe os itens do orçamento.")]})
            quantity = _int(item.quantity, "items", 1, 999)
            if item.price_item_id is not None:
                price = prices.get(as_uuid(item.price_item_id, field="items"))
                if price is None or not price.is_active:
                    raise InvalidInput({"items": [gettext("Escolha itens ativos da tabela de preços.")]})
                code, description, unit = price.code, price.description, price.amount
            else:
                code, description = "", _text(item.description, "items", 200)
                unit = _int(item.unit_amount, "items", 1, 100_000_000)
            discount = _int(item.discount_amount, "items", 0, 100_000_000)
            if discount >= quantity * unit:
                raise InvalidInput({"items": [gettext("O desconto é menor que o valor da linha.")]})
            lines.append((code, description, quantity, unit, discount))
        row = Quote(
            sysid=sysid,
            organization_id=book.organization_id,
            book=book,
            patient_id=patient,
            code=SequenceService().next_number(actor=actor, key=QUOTE_SEQUENCE).formatted,
            issued_on=today,
            valid_until=until,
            note=text,
            total=sum(quantity * unit - discount for _, _, quantity, unit, discount in lines),
        )
        row.save()
        for position, (code, description, quantity, unit, discount) in enumerate(lines, start=1):
            QuoteItem(
                organization_id=book.organization_id,
                quote=row,
                position=position,
                code=code,
                description=description,
                quantity=quantity,
                unit_amount=unit,
                discount_amount=discount,
            ).save()
        return quote_info(row, today)

    @service_method(read_only=True, since="0.4.0")
    def quotes(self, *, actor: Any, patient_id: UUID | None = None) -> tuple[QuoteInfo, ...]:
        """The quotes, of a patient or all, the latest first.

        Autorização: leitura do livro (e do paciente, quando informado).
        Erros: NotFound.
        Efeitos: nenhum.
        """
        rows = _queryset(Quote, actor).filter(book=_book(actor))
        if patient_id is not None:
            rows = rows.filter(patient_id=_patient(actor, patient_id))
        today, rows = _today(), list(rows[:200])
        items = _grouped(QuoteItem.objects.filter(quote__in=[row.pk for row in rows]), "quote_id")
        return tuple(quote_info(row, today, items.get(row.pk, [])) for row in rows)

    @service_method(read_only=True, since="0.6.0")
    def quote_page(self, *, actor: Any, state: str = "open", query: str = "", page: int = 1) -> QuotePage:
        """The quotes of every patient in a state, 25 a page, without their lines (#231).

        ``state`` is ``open`` (the first to expire first), ``approved``, ``expired`` or ``cancelled``;
        ``query`` is the quote's number or a search of the registry, never kept.
        Autorização: leitura do livro; a busca só acha pacientes que o ator lê.
        Erros: NotFound sem livro legível; InvalidInput para situação, busca ou página inválidas.
        Efeitos: nenhum.
        """
        from django.db.models import Q

        if state not in ("open", "approved", "expired", "cancelled"):
            raise InvalidInput({"state": [gettext("Escolha uma situação da lista.")]})
        today = _today()
        rows = _queryset(Quote, actor).filter(book=_book(actor))
        if state in ("open", "expired"):
            limit = {"valid_until__gte": today} if state == "open" else {"valid_until__lt": today}
            rows = rows.filter(status=Quote.Status.OPEN, **limit)
        else:
            rows = rows.filter(status=state)
        found = _found_patients(actor, query)
        if found is not None:
            rows = rows.filter(Q(patient_id__in=found) | Q(code__iexact=query.strip()))
        rows = rows.order_by("valid_until", "sysid") if state == "open" else rows.order_by("-issued_on", "-code")
        items, total, page, pages = _page(rows, page)
        return QuotePage(tuple(quote_info(row, today, ()) for row in items), total, page, pages)

    @service_method(read_only=True, since="0.4.0")
    def quote(self, *, actor: Any, quote_id: UUID) -> QuoteInfo:
        """One quote, with its lines.

        Autorização: leitura do livro e do paciente.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        row = _row(actor, Quote, quote_id, "quote_id")
        _patient(actor, row.patient_id)
        return quote_info(row, _today())

    @service_method(read_only=False, since="0.4.0")
    def approve_quote(self, *, actor: Any, quote_id: UUID, approval_via: str, expected_revision: int) -> QuoteInfo:
        """Record the patient's approval and turn the quote into a charge with the same lines (#63).

        ``approval_via`` says how the patient approved (in person, by phone, by message).
        Autorização: alteração no livro; leitura do paciente; alteração no caixa padrão.
        Erros: NotFound; Forbidden; InvalidInput sem o modo da aprovação; Conflict("stale_revision"),
        Conflict("expired") para orçamento vencido, Conflict("not_open") para aprovado ou cancelado,
        e os erros da conta do financeiro.
        Efeitos: grava a aprovação (quem, quando e como) e cria a conta confirmada com a origem da app.
        """
        from applications.med_finance.service_api import ChargeItemInput

        row = _row(actor, Quote, quote_id, "quote_id", write=True)
        _check_revision(row, expected_revision)
        via = _text(approval_via, "approval_via", 120)
        today = _today()
        state = quote_state(row, today)
        if state == "expired":
            raise Conflict("expired")
        if state != "open":
            raise Conflict("not_open")
        items = tuple(
            ChargeItemInput(
                code=item.code,
                description=item.description,
                quantity=item.quantity,
                unit_amount=item.unit_amount,
                discount_amount=item.discount_amount,
            )
            for item in QuoteItem.objects.filter(quote=row)
        )
        row.charge_id = _charge(
            actor, patient_id=row.patient_id, items=items, origin_key=f"quote:{row.pk}", key=f"quote-{row.pk}"
        )
        row.status, row.approved_at, row.approved_by_id, row.approval_via = (
            Quote.Status.APPROVED,
            timezone.now(),
            actor.pk,
            via,
        )
        row.save(update_fields={"charge_id", "status", "approved_at", "approved_by_id", "approval_via"})
        return quote_info(row, today)

    @service_method(read_only=False, since="0.4.0")
    def cancel_quote(self, *, actor: Any, quote_id: UUID, expected_revision: int) -> QuoteInfo:
        """Cancel an open (or expired) quote.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; Conflict("stale_revision", "not_open").
        Efeitos: grava a situação.
        """
        row = _row(actor, Quote, quote_id, "quote_id", write=True)
        _check_revision(row, expected_revision)
        if row.status != Quote.Status.OPEN:
            raise Conflict("not_open")
        row.status = Quote.Status.CANCELLED
        row.save(update_fields={"status"})
        return quote_info(row, _today())

    # ---------------------------------------------------------------- the patient's tab

    @service_method(read_only=True, since="0.4.0")
    def patient_summary(self, *, actor: Any, patient_id: UUID) -> PatientSummary:
        """The packages, plans and quotes of a patient, for the tab of the patient page (#64).

        Autorização: leitura do livro e do paciente.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        return PatientSummary(
            self.packages(actor=actor, patient_id=patient_id),
            self.memberships(actor=actor, patient_id=patient_id),
            self.quotes(actor=actor, patient_id=patient_id),
        )
