"""Service API of the Interoperabilidade app: the book, the RNDS settings, the vaccines and the doses sent.

Authorization (``docs/spec.md``): the book is the container (``read``/``update``). A dose belongs
to a chart of the Prontuário, and the chart decides the rest through ``RecordsService``: a dose is
read only by who reads the chart's archive (and the read goes to the chart's trail), and registered,
sent or corrected only by who changes the book and writes the archive. The RNDS settings ask for
``update`` on the book and the organization's administration (``access.manage``).

The patient's CPF or CNS and the professional's CNS are read from Medvita Core as the actor when the
dose is registered or sent again, kept on the record for the job, and never in a DTO, an event, a
log, an error or a URL. A refusal keeps the RNDS's code, never its text.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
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

from . import codes, jobs, services
from .models import InteropBook, RndsSettings, Vaccine, VaccineRecord

APP_LABEL = "med_interop"
BOOK_TABLE = "med_interop.interopbook"
RECORD_TABLE = "med_interop.vaccinerecord"
# Where the export is recorded in the chart's trail (``record_read(action="export")``).
EXPORT_VIA = "med_interop.fhir_export"
LIST_LIMIT = 100

__all__ = [
    "BookInfo",
    "ChartExport",
    "InteropService",
    "RecordInfo",
    "SettingsInfo",
    "VaccineInfo",
]


# --------------------------------------------------------------------------------------- DTOs


@dataclass(frozen=True, slots=True)
class BookInfo:
    sysid: UUID
    name: str
    writable: bool
    revision: int


@dataclass(frozen=True, slots=True)
class SettingsInfo:
    """The establishment at the RNDS; the A1 only by its ``sysid`` in the vault."""

    sysid: UUID
    cnes: str
    requester_id: str
    environment: str
    uf: str
    certificate_id: UUID | None
    complete: bool
    revision: int


@dataclass(frozen=True, slots=True)
class VaccineInfo:
    sysid: UUID
    name: str
    immunobiological_code: str
    manufacturer_code: str
    active: bool
    revision: int


@dataclass(frozen=True, slots=True)
class RecordInfo:
    """A dose as its readers see it: health data, for the pages of who reads the chart only.

    ``missing`` names what keeps it from being sent (codes of ``services.MISSING``); ``code`` is
    the RNDS's code of a refusal (``EHR-ERR924``) or of the app (``tls_certificate``). Never the
    patient's CPF or CNS nor the professional's CNS.
    """

    sysid: UUID
    patient_id: UUID
    chart_id: UUID
    professional_id: UUID
    vaccine_id: UUID
    vaccine_name: str
    lot: str
    expiry: date | None
    dose: str
    route: str
    site: str
    strategy: str
    group: str
    maternal: str
    leprosy_contact: bool | None
    applied_at: datetime
    status: str
    missing: tuple[str, ...]
    code: str
    rnds_id: str
    sent_at: datetime | None
    environment: str
    attempts: int
    replaces_id: UUID | None
    replaced_by_id: UUID | None
    revision: int


@dataclass(frozen=True, slots=True)
class ChartExport:
    """The FHIR R4 ``Bundle`` (``collection``) of one chart, as JSON, and the download's name.

    Health data of the patient: hand it only to the actor who asked, never store, log or cache it.
    """

    chart_id: UUID
    filename: str
    content: bytes
    resource_count: int


def _settings_info(row: RndsSettings) -> SettingsInfo:
    return SettingsInfo(
        row.pk,
        row.cnes,
        row.requester_id,
        row.environment,
        row.uf,
        row.certificate_id,
        services.settings_complete(row) and row.certificate_id is not None,
        row.revision,
    )


def _vaccine_info(row: Vaccine) -> VaccineInfo:
    return VaccineInfo(row.pk, row.name, row.immunobiological_code, row.manufacturer_code, row.active, row.revision)


def _record_info(row: VaccineRecord) -> RecordInfo:
    return RecordInfo(
        row.pk,
        row.patient_id,
        row.chart_id,
        row.professional_id,
        row.vaccine_id,
        row.vaccine_name,
        row.lot,
        row.expiry,
        row.dose,
        row.route,
        row.site,
        row.strategy,
        row.group,
        row.maternal,
        row.leprosy_contact,
        as_utc(row.applied_at),
        row.status,
        tuple(item for item in row.missing.split(",") if item),
        row.code,
        row.rnds_id,
        as_utc(row.sent_at) if row.sent_at else None,
        row.environment,
        row.attempts,
        row.replaces_id,
        row.replaced_by_id,
        row.revision,
    )


# ------------------------------------------------------------------------------------ helpers


def _key(value: object, field: str = "idempotency_key") -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 120:
        raise InvalidInput({field: [gettext("Use uma chave de 1 a 120 caracteres.")]})
    return value


def _check_revision(row: Any, expected_revision: object) -> None:
    if type(expected_revision) is not int or expected_revision < 1:
        raise InvalidInput({"expected_revision": [gettext("Informe a revisão inteira do registro.")]})
    if row.revision != expected_revision:
        raise Conflict("stale_revision")


def _book(actor: Any, *, write: bool = False) -> InteropBook:
    """The organization's book: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        found = authorized_queryset(InteropBook, user=actor, action="update" if write else "read").first()
        if found is None and write and authorized_queryset(InteropBook, user=actor, action="read").exists():
            raise Forbidden()
    except PermissionDenied:
        raise NotFound() from None
    if found is None:
        raise NotFound()
    return found


def _writes(actor: Any, book: InteropBook) -> bool:
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        return authorized_queryset(InteropBook, user=actor, action="update").filter(pk=book.pk).exists()
    except PermissionDenied:
        return False


def _records() -> Any:
    from applications.med_records.service_api import RecordsService

    return RecordsService()


def _archives(actor: Any) -> dict[UUID, bool]:
    """The clinical archives the actor reads, and whether each is written: the gate of every dose."""
    return {archive.sysid: archive.writable for archive in _records().archives(actor=actor)}


def _visible(actor: Any, book: InteropBook) -> Any:
    return VaccineRecord.objects.filter(book=book, archive_id__in=list(_archives(actor)))


def _row(actor: Any, record_id: object, *, write: bool = False) -> VaccineRecord:
    """One dose the actor reads (``NotFound`` otherwise); with ``write``, one the actor also writes."""
    book = _book(actor)
    rows = VaccineRecord.objects.filter(book=book)
    if write:
        rows = rows.select_for_update()
    row = rows.filter(pk=as_uuid(record_id, field="record_id")).first()
    archives = _archives(actor)
    if row is None or row.archive_id not in archives:
        raise NotFound()
    if write and (not _writes(actor, book) or not archives[row.archive_id]):
        raise Forbidden()
    return row


def _record_read(actor: Any, row: VaccineRecord) -> None:
    _records().record_read(
        actor=actor, chart_id=row.chart_id, target_app=APP_LABEL, target_table=RECORD_TABLE, target_id=row.pk
    )


def _shown(actor: Any, rows: list[VaccineRecord]) -> tuple[RecordInfo, ...]:
    for row in rows:
        _record_read(actor, row)
    return tuple(_record_info(row) for row in rows)


def _clinic_zone(actor: Any) -> str:
    from applications.med_patients.service_api import clinic_timezone

    return clinic_timezone(actor=actor).name


_SETTINGS = {"cnes": codes.CNES, "requester_id": codes.REQUESTER}


def _settings_values(cnes: object, requester_id: object, environment: object, uf: object) -> dict[str, Any]:
    errors: dict[str, list[str]] = {}
    clean: dict[str, Any] = {}
    for name, value in (("cnes", cnes), ("requester_id", requester_id)):
        text = codes.digits(value) if isinstance(value, str) else ""
        if not _SETTINGS[name].fullmatch(text) or (name == "cnes" and not codes.is_cnes(text)):
            errors[name] = [
                gettext("Informe o CNES com 7 dígitos.")
                if name == "cnes"
                else gettext("Informe o identificador do solicitante, só com números, como a RNDS o mostra.")
            ]
        clean[name] = text
    if environment not in RndsSettings.Environment.values:
        errors["environment"] = [gettext("Escolha um dos ambientes.")]
    clean["environment"] = environment
    state = uf.strip().upper() if isinstance(uf, str) else ""
    if state and state not in codes.UFS:
        errors["uf"] = [gettext("Escolha uma UF.")]
    if environment == RndsSettings.Environment.PRODUCTION and not state:
        errors["uf"] = [gettext("A produção pede a UF do estabelecimento.")]
    clean["uf"] = state
    if errors:
        raise InvalidInput(errors)
    return clean


def _vaccine_values(name: object, immunobiological_code: object, manufacturer_code: object) -> dict[str, str]:
    errors: dict[str, list[str]] = {}
    text = " ".join(name.split()) if isinstance(name, str) else ""
    if not 1 <= len(text) <= 120:
        errors["name"] = [gettext("Informe o nome da vacina, com até 120 caracteres.")]
    code = immunobiological_code.strip() if isinstance(immunobiological_code, str) else ""
    if not codes.IMMUNOBIOLOGICAL.fullmatch(code):
        errors["immunobiological_code"] = [gettext("Use o código da tabela BRImunobiologico (até 6 dígitos).")]
    maker = manufacturer_code.strip() if isinstance(manufacturer_code, str) else ""
    if not codes.MANUFACTURER.fullmatch(maker):
        errors["manufacturer_code"] = [gettext("Use o código da tabela BRFabricantePNI (até 8 dígitos).")]
    if errors:
        raise InvalidInput(errors)
    return {"name": text, "immunobiological_code": code, "manufacturer_code": maker}


_LOT = re.compile(r"[0-9A-Za-z][0-9A-Za-z./\- ]{0,29}")


def _dose_values(values: dict[str, Any], vaccine: Vaccine) -> dict[str, Any]:
    """The dose's fields checked, or ``InvalidInput`` with each wrong field (never its value)."""
    errors: dict[str, list[str]] = {}
    clean: dict[str, Any] = {}
    lot = " ".join(values["lot"].split()) if isinstance(values.get("lot"), str) else ""
    if not _LOT.fullmatch(lot):
        errors["lot"] = [gettext("Informe o lote, com até 30 letras e números.")]
    clean["lot"] = lot
    expiry = values.get("expiry")
    if expiry is not None and (not isinstance(expiry, date) or isinstance(expiry, datetime)):
        errors["expiry"] = [gettext("Informe a validade como data.")]
    clean["expiry"] = expiry
    for name, choices in (
        ("dose", codes.DOSES),
        ("route", codes.ROUTES),
        ("site", codes.SITES),
        ("strategy", codes.STRATEGIES),
        ("group", codes.GROUPS),
        ("maternal", codes.MATERNAL),
    ):
        if values.get(name) not in {code for code, _label in choices}:
            errors[name] = [gettext("Escolha uma das opções.")]
        clean[name] = values.get(name)
    applied_at = values.get("applied_at")
    if not isinstance(applied_at, datetime) or applied_at.tzinfo is None:
        errors["applied_at"] = [gettext("Informe a data e a hora da aplicação.")]
    elif applied_at > timezone.now() + timedelta(minutes=1):
        errors["applied_at"] = [gettext("A aplicação não pode estar no futuro.")]
    clean["applied_at"] = applied_at
    contact = values.get("leprosy_contact")
    if vaccine.immunobiological_code == codes.BCG:
        if type(contact) is not bool:
            errors["leprosy_contact"] = [gettext("Na BCG, informe se a pessoa é contato de hanseníase.")]
        clean["leprosy_contact"] = contact if type(contact) is bool else None
    else:
        clean["leprosy_contact"] = None
    if errors:
        raise InvalidInput(errors)
    return clean


def _vaccine(book: InteropBook, vaccine_id: object, *, active: bool = True) -> Vaccine:
    row = Vaccine.objects.filter(book=book, pk=as_uuid(vaccine_id, field="vaccine_id")).first()
    if row is None or (active and not row.active):
        raise InvalidInput({"vaccine_id": [gettext("Escolha uma vacina ativa da clínica.")]})
    return row


def _professional(actor: Any, professional_id: object) -> Any:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        found = SchedulingService().professional(
            actor=actor, professional_id=as_uuid(professional_id, field="professional_id")
        )
    except NotFound:
        found = None
    if found is None or not found.is_active:
        raise InvalidInput({"professional_id": [gettext("Escolha um profissional ativo da agenda.")]})
    return found


def _take(actor: Any, row: VaccineRecord, book: InteropBook, vaccine: Vaccine, professional: Any) -> tuple[str, ...]:
    """Read again, as the actor, what the RIA-R sends: the patient's CPF or CNS, the CNS and the codes.

    Returns what is missing to send. Called while the dose is not sent: once sent, it is sealed.
    """
    from applications.med_patients.service_api import PatientService

    patient = PatientService().get(actor=actor, patient_id=row.patient_id)
    config = RndsSettings.objects.filter(book=book).first()
    row.patient_identifier = codes.citizen(patient.cpf, patient.national_health_card)
    row.professional_cns = codes.digits(getattr(professional, "cns", ""))
    row.vaccine_code, row.manufacturer_code = vaccine.immunobiological_code, vaccine.manufacturer_code
    row.environment = config.environment if config is not None else ""
    found = services.missing(
        config, patient_identifier=row.patient_identifier, professional_cns=row.professional_cns, vaccine=vaccine
    )
    row.missing = ",".join(found)
    return found


# ------------------------------------------------------------------------------------ service


class InteropService(ServiceAPI):
    """The RIA-R of each dose of vaccine applied in the clinic, sent to the RNDS (``docs/adr.md``, ADR 1)."""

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
        """Create the organization's book of RNDS records and share it with groups.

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
        groups: dict[UUID, tuple[str, ...]] = {}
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
        if not has_table_permission(InteropBook, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-interop:book:{organization}:{idempotency_key}")
        existing = InteropBook.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up")
            return BookInfo(existing.pk, existing.name, True, existing.revision)
        book = InteropBook(
            sysid=sysid,
            organization_id=organization,
            owner_id=actor.pk,
            visibility="private",
            name=gettext("Interoperabilidade"),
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
        found = _book(actor)
        return BookInfo(found.pk, found.name, _writes(actor, found), found.revision)

    @service_method(read_only=True, since="0.4.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has the book, for the clinic setup assistant.

        Autorização: nenhuma além do contexto (só diz se existe).
        Erros: nenhum além do contrato.
        Efeitos: nenhum.
        """
        return InteropBook.objects.exists()

    # ---------------------------------------------------------------- settings

    @service_method(read_only=True, since="0.4.0")
    def settings(self, *, actor: Any) -> SettingsInfo | None:
        """The establishment at the RNDS, or ``None`` before it is set.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        found = RndsSettings.objects.filter(book=_book(actor)).first()
        return _settings_info(found) if found is not None else None

    @service_method(read_only=False, since="0.4.0")
    def configure(
        self,
        *,
        actor: Any,
        cnes: str,
        requester_id: str,
        environment: str,
        uf: str = "",
        certificate_id: UUID | None = None,
        expected_revision: int | None = None,
    ) -> SettingsInfo:
        """Create or change the establishment at the RNDS, with CAS on a change.

        ``certificate_id`` is the clinic's A1 in the vault of the Assinatura digital app, read here by
        its listing as the actor (never its key). The production is refused while the core cannot
        declare the RNDS's hosts of each UF (``docs/spec.md``).
        Autorização: alteração no livro e a capacidade ``access.manage``; o A1 listado pela
        Assinatura digital como o ator.
        Erros: NotFound; Forbidden; InvalidInput por campo; Conflict("stale_revision"),
        ("settings_exist") quando já há configuração e ``expected_revision`` falta,
        ("certificate_unusable") quando o A1 não é do cofre ou não vale, ou
        ("production_unavailable").
        Efeitos: grava a configuração; nada já enviado muda.
        """
        from skeleton.access.policies import require_parent_action
        from skeleton.service_api.access import AccessService

        book = _book(actor, write=True)
        if "access.manage" not in AccessService().capabilities(actor=actor):
            raise Forbidden()
        values = _settings_values(cnes, requester_id, environment, uf)
        if values["environment"] == RndsSettings.Environment.PRODUCTION:
            raise Conflict("production_unavailable")
        values["certificate_id"] = as_uuid(certificate_id, field="certificate_id") if certificate_id else None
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
        current = RndsSettings.objects.select_for_update().filter(book=book).first()
        if current is None:
            require_parent_action(RndsSettings, book, user=actor, action="create")
            row = RndsSettings(organization_id=book.organization_id, book=book, **values)
            try:
                with transaction.atomic():
                    row.save()
            except IntegrityError:
                raise Conflict("settings_exist") from None
            return _settings_info(row)
        if expected_revision is None:
            raise Conflict("settings_exist")
        _check_revision(current, expected_revision)
        changed = {name for name, value in values.items() if getattr(current, name) != value}
        for name in changed:
            setattr(current, name, values[name])
        if changed:
            current.save(update_fields=changed)
        return _settings_info(current)

    # ---------------------------------------------------------------- vaccines

    @service_method(read_only=True, since="0.4.0")
    def vaccines(self, *, actor: Any, active_only: bool = False) -> tuple[VaccineInfo, ...]:
        """The vaccines of the clinic, by name, with their codes in the RNDS tables.

        Autorização: leitura do livro.
        Erros: NotFound sem livro legível.
        Efeitos: nenhum.
        """
        rows = Vaccine.objects.filter(book=_book(actor))
        if active_only:
            rows = rows.filter(active=True)
        return tuple(_vaccine_info(row) for row in rows.order_by("name", "sysid")[:200])

    @service_method(read_only=False, since="0.4.0")
    def add_vaccine(
        self, *, actor: Any, name: str, immunobiological_code: str, manufacturer_code: str, idempotency_key: str
    ) -> VaccineInfo:
        """Add a vaccine the clinic applies, with the codes of ``BRImunobiologico`` and ``BRFabricantePNI``.

        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput por campo; Conflict("vaccine_exists") para outro
        nome igual.
        Efeitos: grava a vacina. A mesma chave devolve a já criada.
        """
        from skeleton.access.policies import require_parent_action

        book = _book(actor, write=True)
        _key(idempotency_key)
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-interop:vaccine:{book.pk}:{idempotency_key}")
        existing = Vaccine.objects.filter(pk=sysid).first()
        if existing is not None:
            return _vaccine_info(existing)
        values = _vaccine_values(name, immunobiological_code, manufacturer_code)
        require_parent_action(Vaccine, book, user=actor, action="create")
        row = Vaccine(sysid=sysid, organization_id=book.organization_id, book=book, **values)
        try:
            with transaction.atomic():
                row.save()
        except IntegrityError:
            raise Conflict("vaccine_exists") from None
        return _vaccine_info(row)

    @service_method(read_only=False, since="0.4.0")
    def update_vaccine(
        self,
        *,
        actor: Any,
        vaccine_id: UUID,
        name: str,
        immunobiological_code: str,
        manufacturer_code: str,
        active: bool,
        expected_revision: int,
    ) -> VaccineInfo:
        """Change a vaccine's name, codes or whether it is offered, with CAS.

        A dose already registered keeps the name; one not yet sent takes the new codes on its next send.
        Autorização: alteração no livro.
        Erros: NotFound; Forbidden; InvalidInput por campo; Conflict("stale_revision") ou ("vaccine_exists").
        Efeitos: grava a vacina; nada já enviado muda.
        """
        book = _book(actor, write=True)
        row = Vaccine.objects.select_for_update().filter(book=book, pk=as_uuid(vaccine_id, field="vaccine_id")).first()
        if row is None:
            raise NotFound()
        _check_revision(row, expected_revision)
        if type(active) is not bool:
            raise InvalidInput({"active": [gettext("Informe se a vacina está ativa.")]})
        values: dict[str, Any] = {**_vaccine_values(name, immunobiological_code, manufacturer_code), "active": active}
        changed = {key for key, value in values.items() if getattr(row, key) != value}
        for key in changed:
            setattr(row, key, values[key])
        if changed:
            try:
                with transaction.atomic():
                    row.save(update_fields=changed)
            except IntegrityError:
                raise Conflict("vaccine_exists") from None
        return _vaccine_info(row)

    # ---------------------------------------------------------------- doses

    @service_method(read_only=True, since="0.4.0")
    def patient_records(self, *, actor: Any, patient_id: UUID) -> tuple[RecordInfo, ...]:
        """The doses of a patient in the archives the actor reads, the latest applied first.

        Autorização: leitura do livro e do arquivo de cada prontuário.
        Erros: NotFound sem livro legível.
        Efeitos: cada dose mostrada vai para a trilha de leitura do prontuário.
        """
        book = _book(actor)
        rows = _visible(actor, book).filter(patient_id=as_uuid(patient_id, field="patient_id"))
        return _shown(actor, list(rows.order_by("-applied_at", "-sysid")[:LIST_LIMIT]))

    @service_method(read_only=True, since="0.4.0")
    def records(self, *, actor: Any, statuses: tuple[str, ...] = (), limit: int = LIST_LIMIT) -> tuple[RecordInfo, ...]:
        """The doses of the archives the actor reads, the latest applied first, optionally of some situations.

        Autorização: leitura do livro e do arquivo de cada prontuário.
        Erros: NotFound; InvalidInput para situação ou limite inválidos.
        Efeitos: cada dose mostrada vai para a trilha de leitura do prontuário.
        """
        if not isinstance(statuses, tuple) or any(item not in VaccineRecord.Status.values for item in statuses):
            raise InvalidInput({"statuses": [gettext("Situação inválida.")]})
        if type(limit) is not int or not 1 <= limit <= LIST_LIMIT:
            raise InvalidInput({"limit": [gettext("Use de 1 a 100.")]})
        rows = _visible(actor, _book(actor))
        if statuses:
            rows = rows.filter(status__in=statuses)
        return _shown(actor, list(rows.order_by("-applied_at", "-sysid")[:limit]))

    @service_method(read_only=True, since="0.4.0")
    def record(self, *, actor: Any, record_id: UUID) -> RecordInfo:
        """One dose.

        Autorização: leitura do livro e do arquivo do prontuário.
        Erros: NotFound para dose inexistente, de outra organização ou ilegível.
        Efeitos: a leitura vai para a trilha do prontuário.
        """
        return _shown(actor, [_row(actor, record_id)])[0]

    @service_method(read_only=False, since="0.4.0")
    def register_dose(
        self,
        *,
        actor: Any,
        patient_id: UUID,
        professional_id: UUID,
        vaccine_id: UUID,
        lot: str,
        applied_at: datetime,
        dose: str,
        route: str,
        site: str,
        expiry: date | None = None,
        strategy: str = codes.DEFAULT_STRATEGY,
        group: str = codes.DEFAULT_GROUP,
        maternal: str = codes.DEFAULT_MATERNAL,
        leprosy_contact: bool | None = None,
        idempotency_key: str,
    ) -> RecordInfo:
        """Register a dose applied in the clinic and send its RIA-R to the RNDS (#40).

        ``professional_id`` is who applied, of the Agenda médica: their CNS goes to the RNDS. The
        dose goes to the patient's chart in the archive the actor writes (opened on the first use).
        With the settings, the A1, the patient's CPF or CNS, the professional's CNS and the vaccine's
        codes, a job sends it; without any of them it waits "a enviar", with what is missing, and is
        never queued. ``leprosy_contact`` is asked only in the BCG (code 15).
        Autorização: alteração no livro e no arquivo do prontuário; o paciente e o profissional
        lidos como o ator.
        Erros: NotFound para paciente ilegível ou livro; Forbidden para quem não altera o livro ou
        não escreve no prontuário; InvalidInput por campo (aplicação no futuro, opção fora da tabela,
        vacina inativa), nunca com o valor.
        Efeitos: grava a dose e, completa, enfileira o envio. A mesma chave do mesmo ator devolve a
        mesma dose.
        """
        book = _book(actor, write=True)
        _key(idempotency_key)
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-interop:record:{book.pk}:{actor.pk}:{idempotency_key}")
        existing = VaccineRecord.objects.filter(pk=sysid).first()
        if existing is not None:
            return _record_info(existing)
        chart = _records().open_chart(actor=actor, patient_id=as_uuid(patient_id, field="patient_id"))
        if not _archives(actor).get(chart.archive_id):
            raise Forbidden()
        vaccine = _vaccine(book, vaccine_id)
        values = _dose_values(
            {
                "lot": lot,
                "expiry": expiry,
                "dose": dose,
                "route": route,
                "site": site,
                "strategy": strategy,
                "group": group,
                "maternal": maternal,
                "applied_at": applied_at,
                "leprosy_contact": leprosy_contact,
            },
            vaccine,
        )
        professional = _professional(actor, professional_id)
        row = VaccineRecord(
            sysid=sysid,
            organization_id=book.organization_id,
            book=book,
            patient_id=chart.patient_id,
            chart_id=chart.sysid,
            archive_id=chart.archive_id,
            professional_id=professional.sysid,
            author=actor.pk,
            vaccine=vaccine,
            vaccine_name=vaccine.name,
            zone=_clinic_zone(actor),
            document_identifier=str(sysid),
            **values,
        )
        return self._queue(actor, row, book, vaccine, professional, new=True)

    def _queue(
        self, actor: Any, row: VaccineRecord, book: InteropBook, vaccine: Vaccine, professional: Any, *, new: bool
    ) -> RecordInfo:
        """Take what the RIA-R sends and queue it, or leave the dose "a enviar" with what is missing."""
        found = _take(actor, row, book, vaccine, professional)
        status = VaccineRecord.Status
        if new:
            row.status = status.SENDING if not found else status.PENDING
            row.queued_at = timezone.now() if not found else None
            try:
                with transaction.atomic():
                    row.save()
            except IntegrityError:  # Another correction of the same dose won the race.
                raise Conflict("correction_pending") from None
        elif found:
            if row.status != status.PENDING:
                services.move(row, status.PENDING)
            row.save(
                update_fields={
                    "patient_identifier",
                    "professional_cns",
                    "vaccine_code",
                    "manufacturer_code",
                    "environment",
                    "missing",
                }
            )
        else:
            services.move(
                row,
                status.SENDING,
                attempts=row.attempts + 1,
                queued_at=timezone.now(),
                code="",
                missing="",
                patient_identifier=row.patient_identifier,
                professional_cns=row.professional_cns,
                vaccine_code=row.vaccine_code,
                manufacturer_code=row.manufacturer_code,
                environment=row.environment,
            )
        if row.status == status.SENDING:
            jobs.enqueue_send(actor, row)
        return _record_info(row)

    @service_method(read_only=False, since="0.4.0")
    def send(self, *, actor: Any, record_id: UUID, expected_revision: int) -> RecordInfo:
        """Send again a dose "a enviar" or refused, once the cause is solved, or a send lost for a day.

        The patient's CPF or CNS, the professional's CNS and the vaccine's codes are read again as the
        actor; still missing something, the dose stays "a enviar" with what is missing.
        Autorização: alteração no livro e no arquivo do prontuário.
        Erros: NotFound; Forbidden; Conflict("stale_revision"), ("invalid_transition") ou
        ("correction_pending") quando outra correção da mesma dose já está a caminho.
        Efeitos: a dose volta à fila e um job a envia, com nova tentativa.
        """
        row = _row(actor, record_id, write=True)
        _check_revision(row, expected_revision)
        status = VaccineRecord.Status
        stale = row.status == status.SENDING and (
            row.queued_at is None or row.queued_at < timezone.now() - timedelta(hours=services.STALE_HOURS)
        )
        if row.status not in (status.PENDING, status.REFUSED) and not stale:
            raise Conflict("invalid_transition")
        if row.replaces_id and row.status == status.REFUSED:
            others = VaccineRecord.objects.filter(replaces_id=row.replaces_id).exclude(pk=row.pk)
            if others.exclude(status=status.REFUSED).exists():
                raise Conflict("correction_pending")
        book = _book(actor)
        vaccine = Vaccine.objects.get(pk=row.vaccine_id)
        professional = _professional(actor, row.professional_id)
        try:
            with transaction.atomic():
                return self._queue(actor, row, book, vaccine, professional, new=False)
        except IntegrityError:
            raise Conflict("correction_pending") from None

    @service_method(read_only=False, since="0.4.0")
    def correct(
        self,
        *,
        actor: Any,
        record_id: UUID,
        expected_revision: int,
        professional_id: UUID,
        vaccine_id: UUID,
        lot: str,
        applied_at: datetime,
        dose: str,
        route: str,
        site: str,
        expiry: date | None = None,
        strategy: str = codes.DEFAULT_STRATEGY,
        group: str = codes.DEFAULT_GROUP,
        maternal: str = codes.DEFAULT_MATERNAL,
        leprosy_contact: bool | None = None,
        idempotency_key: str,
    ) -> RecordInfo:
        """Correct a dose sent to the RNDS: a new RIA-R that replaces it (``relatesTo replaces``).

        The correction is of the same patient and chart and goes with the same document identifier;
        once the RNDS accepts it, the corrected dose becomes "substituído". A dose the RNDS took
        without returning its id (``EHR-ERR866``) cannot be corrected here.
        Autorização: alteração no livro e no arquivo do prontuário.
        Erros: NotFound; Forbidden; InvalidInput por campo; Conflict("stale_revision"), ("not_sent")
        para dose não enviada, ("no_rnds_id") ou ("correction_pending").
        Efeitos: grava a correção e, completa, enfileira o envio; a dose corrigida só muda quando a
        correção sai. A mesma chave devolve a correção já criada.
        """
        original = _row(actor, record_id, write=True)
        book = _book(actor, write=True)
        _key(idempotency_key)
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-interop:correction:{original.pk}:{idempotency_key}")
        existing = VaccineRecord.objects.filter(pk=sysid).first()
        if existing is not None:
            return _record_info(existing)
        _check_revision(original, expected_revision)
        if original.status != VaccineRecord.Status.SENT:
            raise Conflict("not_sent")
        if not original.rnds_id:
            raise Conflict("no_rnds_id")
        pending = VaccineRecord.objects.filter(replaces=original).exclude(status=VaccineRecord.Status.REFUSED)
        if pending.exists():
            raise Conflict("correction_pending")
        vaccine = _vaccine(book, vaccine_id)
        values = _dose_values(
            {
                "lot": lot,
                "expiry": expiry,
                "dose": dose,
                "route": route,
                "site": site,
                "strategy": strategy,
                "group": group,
                "maternal": maternal,
                "applied_at": applied_at,
                "leprosy_contact": leprosy_contact,
            },
            vaccine,
        )
        professional = _professional(actor, professional_id)
        row = VaccineRecord(
            sysid=sysid,
            organization_id=original.organization_id,
            book=book,
            patient_id=original.patient_id,
            chart_id=original.chart_id,
            archive_id=original.archive_id,
            professional_id=professional.sysid,
            author=actor.pk,
            vaccine=vaccine,
            vaccine_name=vaccine.name,
            zone=_clinic_zone(actor),
            document_identifier=original.document_identifier,
            replaces=original,
            **values,
        )
        return self._queue(actor, row, book, vaccine, professional, new=True)

    # ---------------------------------------------------------------- FHIR export

    @service_method(read_only=True, since="0.4.0")
    def export_chart(self, *, actor: Any, chart_id: UUID) -> ChartExport:
        """The chart as a FHIR R4 ``Bundle`` of type ``collection``, for the patient's portability (#41).

        Every resource comes from the services of Medvita Core read as the actor: signed encounters
        (with the sections as the narrative and the ICD-10 diagnoses as Conditions), allergies,
        medications, confirmed lab results, issued documents (their text) and this app's doses of the
        chart. Drafts never go. Nothing is stored: the caller streams the content to the actor.
        Autorização: leitura do livro e do arquivo do prontuário.
        Erros: NotFound para livro ou prontuário ilegíveis (inclusive de outra organização).
        Efeitos: a exportação vai para a trilha do prontuário (``export``); as leituras que o
        Prontuário registra por si (atendimentos, documentos, resultados) também.
        """
        import json

        from . import export
        from .fhir import chart as fhir

        book = _book(actor)
        records = _records()
        chart = records.chart(actor=actor, chart_id=as_uuid(chart_id, field="chart_id"))
        # The app's own rows: the export carries the RNDS codes the DTO leaves out.
        doses = tuple(_visible(actor, book).filter(chart_id=chart.sysid).order_by("applied_at", "sysid"))
        record = export.gather(actor, chart, doses)
        bundle = fhir.bundle(record)
        records.record_read(
            actor=actor,
            chart_id=chart.sysid,
            target_app=APP_LABEL,
            target_table=BOOK_TABLE,
            target_id=book.pk,
            action="export",
            via=EXPORT_VIA,
        )
        content = json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).encode()
        return ChartExport(chart.sysid, export.filename(chart.sysid), content, len(bundle["entry"]))
