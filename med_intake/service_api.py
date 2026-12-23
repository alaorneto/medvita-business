"""Service API of the Pré-consulta app: the intake center, the clinic's forms and their versions.

Authorization (``docs/spec.md``): the center is the container. Reading it (``read``) lists the forms
and reads every version; changing a form, publishing it and linking it to an appointment type ask
for ``update`` on the center, which only the clinic's administration has (the setup keeps the center
private to who ran it and only lets groups read it). Without the read, nothing exists (``NotFound``).

A form's draft is a definition (``definition.py``); every change to it takes the form's
``expected_revision`` and refuses a definition the patient could not answer. Publishing freezes the
draft in a new version, and versions never change: a request (#173) is answered with its version.

A request (#173) asks the patient of an appointment to answer the published version of a form. Who
reads the center, the appointment and the patient's registration makes one and sends it again; the
patient answers by the public link (``public.py``), never through this class.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from django.db import IntegrityError, transaction
from django.utils.translation import gettext

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound, ServiceAPI, as_uuid, service_method

from . import definition as spec
from . import requesting, services
from .models import AppointmentTypeForm, IntakeAnswer, IntakeCenter, IntakeForm, IntakeFormVersion, IntakeRequest

APP_LABEL = "med_intake"
CENTER_TABLE = "med_intake.intakecenter"
MAX_DAYS_BEFORE = 30
MAX_PENDING = 200  # What PatientService.summaries reads in one call.
WRITABLE_PROBES = 3
MAX_ANSWERS = 20
_KEY = re.compile(r"^[A-Za-z0-9:._-]{1,200}$")

__all__ = [
    "AnswerHeader",
    "CenterInfo",
    "ClinicalSection",
    "PatientAnswers",
    "ReviewField",
    "PendingReview",
    "RegistrationReview",
    "ClinicalReview",
    "ClinicalItem",
    "FormDetail",
    "FormInfo",
    "IntakeService",
    "IssuedRequest",
    "PortalIntake",
    "PortalSubmission",
    "QuestionInfo",
    "QuestionInput",
    "RequestInfo",
    "SectionInfo",
    "TypeFormInfo",
    "VersionDetail",
    "VersionInfo",
]


# --------------------------------------------------------------------------------------- DTOs


@dataclass(frozen=True, slots=True)
class CenterInfo:
    sysid: UUID
    name: str
    writable: bool
    revision: int


@dataclass(frozen=True, slots=True)
class FormInfo:
    """A form: ``published_version`` is 0 before the first publication."""

    sysid: UUID
    name: str
    description: str
    is_active: bool
    published_version: int
    draft_changed: bool
    question_count: int
    revision: int
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class QuestionInfo:
    """A question: ``condition_question``/``condition_value`` say when it shows (empty: always).

    ``destination`` is where a ready-made block's question goes (``definition.DESTINATIONS``); an
    empty one goes to the encounter. ``locked`` questions are a block's and do not change.
    """

    key: str
    type: str
    label: str
    help: str
    required: bool
    unit: str
    min_value: int | None
    max_value: int | None
    choices: tuple[str, ...]
    condition_question: str
    condition_value: str
    destination: str
    locked: bool


@dataclass(frozen=True, slots=True)
class SectionInfo:
    key: str
    title: str
    block: str
    questions: tuple[QuestionInfo, ...]


@dataclass(frozen=True, slots=True)
class VersionInfo:
    sysid: UUID
    form_id: UUID
    number: int
    name: str
    question_count: int
    published_at: datetime


@dataclass(frozen=True, slots=True)
class FormDetail:
    """A form with its draft and its versions, the latest first, and whether the actor changes it."""

    form: FormInfo
    sections: tuple[SectionInfo, ...]
    versions: tuple[VersionInfo, ...]
    writable: bool


@dataclass(frozen=True, slots=True)
class VersionDetail:
    version: VersionInfo
    sections: tuple[SectionInfo, ...]


@dataclass(frozen=True, slots=True)
class TypeFormInfo:
    """The form the appointments of a type get, ``days_before`` their start."""

    sysid: UUID
    appointment_type_id: UUID
    form_id: UUID
    days_before: int
    is_active: bool
    revision: int


@dataclass(frozen=True, slots=True)
class RequestInfo:
    """A request: ``status`` is ``pending``, ``blocked``, ``answered``, ``registry_reviewed``,
    ``record_reviewed``, ``cancelled`` or ``expired`` (open past the appointment's start).

    Never the answers, the draft nor the birth date: those are not the request's to show.
    """

    sysid: UUID
    appointment_id: UUID
    patient_id: UUID
    form_id: UUID
    form_name: str
    version_number: int
    status: str
    deadline: datetime
    failed_attempts: int
    links_issued: int
    answered_at: datetime | None
    cancelled_at: datetime | None
    created_at: datetime
    revision: int


@dataclass(frozen=True, slots=True)
class PortalIntake:
    """A form the patient has to answer, as the patient portal lists it (#47): never the answers nor the draft."""

    sysid: UUID
    patient_id: UUID
    patient_name: str
    form_name: str
    appointment_starts_at: datetime
    professional_name: str
    deadline: datetime
    started: bool
    appointment_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class PortalSubmission:
    """The result of sending the answers in the portal (#47): sealed, or the section still missing an answer."""

    answered: bool
    missing_section: str = ""


@dataclass(frozen=True, slots=True)
class IssuedRequest:
    """A request with its new link: ``url`` exists only in this answer and is never stored."""

    request: RequestInfo
    url: str = field(repr=False)
    link_expires_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class QuestionInput:
    """A question as a person writes it; the fields that do not apply to the type are ignored."""

    type: str
    label: str
    help: str = ""
    required: bool = False
    unit: str = ""
    min_value: int | None = None
    max_value: int | None = None
    choices: tuple[str, ...] = ()
    condition_question: str = ""
    condition_value: str = ""


def _sections(definition: Any) -> tuple[SectionInfo, ...]:
    result = []
    for section in spec.normalized(definition)["sections"]:
        result.append(
            SectionInfo(
                section["key"],
                section["title"],
                section["block"],
                tuple(
                    QuestionInfo(
                        key=question["key"],
                        type=question["type"],
                        label=question["label"],
                        help=question["help"],
                        required=question["required"],
                        unit=question["unit"],
                        min_value=question["min"],
                        max_value=question["max"],
                        choices=tuple(question["choices"]),
                        condition_question=(question["condition"] or {}).get("question", ""),
                        condition_value=(question["condition"] or {}).get("value", ""),
                        destination=question["destination"],
                        locked=bool(section["block"]),
                    )
                    for question in section["questions"]
                ),
            )
        )
    return tuple(result)


def _count(definition: Any) -> int:
    return sum(1 for _ in spec.questions(spec.normalized(definition)))


def center_info(row: IntakeCenter, writable: bool) -> CenterInfo:
    return CenterInfo(row.pk, row.name, writable, row.revision)


def form_info(row: IntakeForm) -> FormInfo:
    return FormInfo(
        sysid=row.pk,
        name=row.name,
        description=row.description,
        is_active=row.is_active,
        published_version=row.published_version,
        draft_changed=row.draft_changed,
        question_count=_count(row.definition),
        revision=row.revision,
        updated_at=row.updated_at,
    )


def version_info(row: IntakeFormVersion) -> VersionInfo:
    return VersionInfo(row.pk, row.form_id, row.number, row.name, _count(row.definition), row.created_at)


def type_form_info(row: AppointmentTypeForm) -> TypeFormInfo:
    return TypeFormInfo(row.pk, row.appointment_type_id, row.form_id, row.days_before, row.is_active, row.revision)


# ------------------------------------------------------------------------------------ helpers


@dataclass(frozen=True, slots=True)
class PendingReview:
    sysid: UUID
    patient_name: str
    form_name: str
    answered_at: datetime
    # 0.6.0: the start of the appointment, and who the patient is in a list.
    appointment_at: datetime | None = None
    patient_code: str = ""
    patient_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class ReviewField:
    code: str
    label: str
    current: str
    informed: str
    changed: bool


@dataclass(frozen=True, slots=True)
class RegistrationReview:
    request_id: UUID
    patient_name: str
    revision: int
    coverage_token: str
    fields: tuple[ReviewField, ...]
    # 0.6.0: the patient's bar and the appointment of the answer.
    patient_id: UUID | None = None
    patient_code: str = ""
    patient_age: int | None = None
    form_name: str = ""
    appointment_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ClinicalItem:
    key: str
    description: str
    duplicate: bool
    kind: str = ""  # 0.6.0: "allergy" or "medication".


@dataclass(frozen=True, slots=True)
class ClinicalSection:
    """A section of an answered form: each question that was answered, with the answer as text."""

    title: str
    rows: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class ClinicalReview:
    request_id: UUID
    title: str
    answered_at: datetime
    text: str
    items: tuple[ClinicalItem, ...]
    imported: bool
    # 0.6.0: the same answers as ``text``, by section, and the appointment they were asked for.
    sections: tuple[ClinicalSection, ...] = ()
    appointment_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class AnswerHeader:
    """An answered form without its content: what a list of earlier answers shows."""

    request_id: UUID
    title: str
    answered_at: datetime


@dataclass(frozen=True, slots=True)
class PatientAnswers:
    """The patient's tab: one answer read in full and the other ones only by name and date.

    ``draft_id`` is the actor's own open encounter of the patient, where the answer may be taken;
    ``writable`` says whether the actor writes in the chart.
    """

    chart_id: UUID
    current: ClinicalReview | None
    others: tuple[AnswerHeader, ...]
    draft_id: UUID | None
    writable: bool
    latest_shown: bool = True


def _answered(actor, request_id, *, lock=False):
    rows = _rows(IntakeRequest, actor).filter(pk=as_uuid(request_id, field="request_id"), answered_at__isnull=False)
    if lock:
        rows = rows.select_for_update(of=("self",))
    row = rows.select_related("version").first()
    if row is None:
        raise NotFound()
    return row


def _answer(actor, row):
    answer = _rows(IntakeAnswer, actor).filter(request_id=row.pk).first()
    if answer is None:
        raise NotFound()
    return answer


def _patient(actor, patient_id):
    from applications.med_patients.service_api import PatientService

    patient = PatientService().get(actor=actor, patient_id=patient_id)
    if not patient.writable:
        raise NotFound()
    return patient


def _registration(actor, row):
    from applications.med_patients.service_api import PatientService

    if not row.registry_pending:
        raise NotFound()
    patient = _patient(actor, row.patient_id)
    if patient.processing_restricted:
        raise Conflict("processing_restricted")
    if patient.anonymized_at:
        raise Conflict("anonymized")
    answers = _answer(actor, row).answers
    cards = PatientService().coverages(actor=actor, patient_id=row.patient_id)
    # Never replace an unrelated plan. Match the card first, then an unambiguous insurer.
    questions = [
        q for _, q in spec.questions(row.version.definition) if q["destination"].startswith(("patient.", "coverage."))
    ]
    data = {q["destination"]: answers.get(q["key"], "") for q in questions}
    insurer = data.get("coverage.insurer_name", "").casefold()
    matches = [c for c in cards if c.insurer_name.casefold() == insurer]
    exact = [c for c in matches if c.card_number == data.get("coverage.card_number")]
    candidates = exact or matches
    card = candidates[0] if len(candidates) == 1 else None
    fields = []
    for q in questions:
        code = q["destination"]
        group, name = code.split(".")
        current = str(getattr(patient if group == "patient" else card, name, "") or "")
        value = data[code]
        fields.append(ReviewField(code, q["label"], current, value, bool(value and value != current)))
    token = f"{card.sysid}:{card.revision}" if card else ""
    header = PatientService().header(actor=actor, patient_id=row.patient_id)
    return RegistrationReview(
        row.pk,
        patient.display_name,
        patient.revision,
        token,
        tuple(fields),
        row.patient_id,
        header.code,
        header.age,
        row.version.name,
        row.deadline,
    ), card


def _draft(actor, encounter_id):
    from applications.med_records.service_api import RecordsService

    encounter = RecordsService().encounter(actor=actor, encounter_id=encounter_id)
    if encounter.header.signed or encounter.header.author_id != actor.pk or not encounter.writable:
        raise NotFound()
    return encounter


def _is_clinical(question) -> bool:
    return not question["destination"].startswith(("patient.", "coverage."))


def _asks_clinical(row) -> bool:
    return any(_is_clinical(question) for _, question in spec.questions(row.version.definition))


def _own_draft(actor, patient_id) -> Any:
    """The actor's open encounter of the patient, the one changed last; never an addendum or a document."""
    from applications.med_records.service_api import RecordsService

    for item in RecordsService().my_drafts(actor=actor, limit=100):
        if item.patient_id == patient_id and item.kind == "encounter" and item.subtype != "addendum":
            return item
    return None


def _clinical(actor, row, chart_id, encounter_id):
    from applications.med_records.service_api import RecordsService

    from .public import answer_text

    records = RecordsService()
    answer = _answer(actor, row)
    records.record_read(
        actor=actor,
        chart_id=chart_id,
        target_app=APP_LABEL,
        target_table="med_intake.intakeanswer",
        target_id=answer.pk,
    )
    sections = []
    parts = []
    items = []
    raw = {}
    for section in row.version.definition["sections"]:
        rows = []
        for q in section["questions"]:
            dest = q["destination"]
            value = answer.answers.get(q["key"])
            if not _is_clinical(q) or value in (None, "", []):
                continue
            rows.append((q["label"], answer_text(q, value)))
            if dest.startswith("records."):
                allergy = dest == "records.allergies"
                existing = (
                    {a.substance.casefold() for a in records.allergies(actor=actor, chart_id=chart_id)}
                    if allergy
                    else {m.name.casefold() for m in records.medications(actor=actor, chart_id=chart_id)}
                )
                for n, item in enumerate(value):
                    key = f"{q['key']}-{n}"
                    raw[key] = (allergy, item)
                    name = item["substance" if allergy else "name"].casefold()
                    kind = "allergy" if allergy else "medication"
                    items.append(ClinicalItem(key, answer_text(q, [item]), name in existing, kind))
                    existing.add(name)
        if rows:
            sections.append("\n".join([section["title"], *(f"{label}: {text}" for label, text in rows)]))
            parts.append(ClinicalSection(section["title"], tuple(rows)))
    return ClinicalReview(
        row.pk,
        row.version.name,
        row.answered_at,
        "\n\n".join(sections),
        tuple(items),
        str(encounter_id) in row.imports,
        tuple(parts),
        row.deadline,
    ), raw


def _add_item(actor, row, chart_id, key, item) -> None:
    """One informed allergy or medication into the lists of the chart; the same key never adds it twice."""
    from applications.med_records.service_api import RecordsService

    allergy, values = item
    records = RecordsService()
    add = records.add_allergy if allergy else records.add_medication
    add(actor=actor, chart_id=chart_id, idempotency_key=f"intake-{row.pk}-{key}", **values)


def _key(value: object) -> str:
    if not isinstance(value, str) or not _KEY.match(value):
        raise InvalidInput({"idempotency_key": [gettext("Use uma chave de 1 a 200 letras, números ou :._-.")]})
    return value


def _center(actor: Any, *, write: bool = False) -> IntakeCenter:
    """The organization's center: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        found = authorized_queryset(IntakeCenter, user=actor, action="read").first()
    except PermissionDenied:
        raise NotFound() from None
    if found is None:
        raise NotFound()
    if not write:
        return found
    try:
        writable = authorized_queryset(IntakeCenter, user=actor, action="update").filter(pk=found.pk).first()
    except PermissionDenied:
        writable = None
    if writable is None:
        raise Forbidden()
    return writable


def _writable(actor: Any, center: IntakeCenter) -> bool:
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        return authorized_queryset(IntakeCenter, user=actor, action="update").filter(pk=center.pk).exists()
    except PermissionDenied:
        return False


def _rows(model: Any, actor: Any, action: str = "read") -> Any:
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        return authorized_queryset(model, user=actor, action=action)
    except PermissionDenied:
        raise NotFound() from None


def _form(actor: Any, form_id: object, *, write: bool = False) -> IntakeForm:
    """A form the actor reads (``NotFound`` otherwise); with ``write``, one the actor changes (``Forbidden``)."""
    pk = as_uuid(form_id, field="form_id")
    _center(actor, write=write)
    row = _rows(IntakeForm, actor, "update" if write else "read").filter(pk=pk).first()
    if row is None:
        if write and _rows(IntakeForm, actor).filter(pk=pk).exists():
            raise Forbidden()
        raise NotFound()
    return row


def _revision(row: Any, expected: object) -> None:
    if type(expected) is not int or expected != row.revision:
        raise Conflict("stale_revision")


def _save_unique(row: Any, conflict: str) -> None:
    """Save ``row``; the unique constraint a concurrent save won (checked before) is ``conflict``."""
    try:
        with transaction.atomic():
            row.save()
    except IntegrityError:
        raise Conflict(conflict) from None


def _name(name: object, description: object) -> tuple[str, str]:
    errors: dict[str, list[str]] = {}
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
        errors["name"] = [gettext("Informe um nome de até 120 caracteres.")]
    if not isinstance(description, str) or len(description.strip()) > 300:
        errors["description"] = [gettext("Use até 300 caracteres na descrição.")]
    if errors:
        raise InvalidInput(errors)
    return name.strip(), description.strip()


def _days(value: object) -> int:
    if type(value) is not int or not 1 <= value <= MAX_DAYS_BEFORE:
        raise InvalidInput({"days_before": [gettext("Escolha de 1 a 30 dias antes da consulta.")]})
    return value


def _appointment_type(actor: Any, value: object) -> UUID:
    from applications.med_scheduling.service_api import SchedulingService

    pk = as_uuid(value, field="appointment_type_id")
    try:
        kinds = SchedulingService().appointment_types(actor=actor, active_only=False)
    except (NotFound, Forbidden):
        kinds = ()
    if not any(kind.sysid == pk for kind in kinds):
        raise InvalidInput({"appointment_type_id": [gettext("Escolha um tipo de consulta da clínica.")]})
    return pk


def _published_form(actor: Any, value: object) -> IntakeForm:
    try:
        row = _form(actor, value)
    except NotFound:
        raise InvalidInput({"form_id": [gettext("Escolha um dos formulários.")]}) from None
    if not row.is_active or row.published_version == 0:
        raise InvalidInput({"form_id": [gettext("Escolha um formulário ativo e publicado.")]})
    return row


def _publish(row: IntakeForm) -> IntakeFormVersion:
    draft = spec.normalized(row.definition)
    if not any(True for _ in spec.questions(draft)):
        raise InvalidInput({"definition": [gettext("Acrescente ao menos uma pergunta antes de publicar.")]})
    spec.check(draft)
    number = row.published_version + 1
    version = IntakeFormVersion(
        organization_id=row.organization_id, form=row, number=number, name=row.name, definition=draft
    )
    _save_unique(version, "stale_revision")
    row.published_version = number
    row.draft_changed = False
    row.save()
    return version


# ------------------------------------------------------------------------------------ service


class IntakeService(ServiceAPI):
    """The clinic's pre-visit forms: a draft for each, frozen in a new version at each publication."""

    app_label = APP_LABEL
    # Optional integration discovered through the public service registry after startup.
    link_messages = (
        (
            "med_intake.invitation",
            "Pré-consulta",
            "Antes da consulta, responda ao formulário da clínica: {link}",
            "med_patients.contact",
        ),
    )

    # ---------------------------------------------------------------- center

    @service_method(read_only=False, since="0.1.0")
    def setup(self, *, actor: Any, reader_group_ids: tuple[UUID, ...] = (), idempotency_key: str) -> CenterInfo:
        """Create the organization's intake center with the form "Anamnese geral", and let groups read it.

        Autorização: a capacidade ``access.manage`` e ``create`` na tabela da central.
        Erros: Forbidden; InvalidInput para chave ou grupos inválidos; Conflict("already_set_up") se
        já existe uma central criada com outra chave.
        Efeitos: cria a central, o formulário "Anamnese geral" publicado na versão 1 e concede leitura
        aos grupos. A mesma chave devolve a já criada, sem criar outro formulário.
        """
        from skeleton.access.policies import has_table_permission
        from skeleton.service_api.access import AccessService
        from skeleton.tenancy.context import current_context

        _key(idempotency_key)
        if not isinstance(reader_group_ids, tuple) or len(reader_group_ids) > 20:
            raise InvalidInput({"reader_group_ids": [gettext("Informe até 20 grupos.")]})
        groups = list(dict.fromkeys(as_uuid(item, field="reader_group_ids") for item in reader_group_ids))
        access = AccessService()
        if "access.manage" not in access.capabilities(actor=actor):
            raise Forbidden()
        if not has_table_permission(IntakeCenter, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-intake:center:{organization}:{idempotency_key}")
        existing = IntakeCenter.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up")
            return center_info(existing, True)
        center = IntakeCenter(
            sysid=sysid,
            organization_id=organization,
            owner_id=actor.pk,
            visibility="private",
            name=gettext("Pré-consulta"),
        )
        center.save()
        form = IntakeForm(
            sysid=uuid.uuid5(uuid.NAMESPACE_URL, f"med-intake:default-form:{organization}"),
            organization_id=organization,
            center=center,
            name=gettext("Anamnese geral"),
            description=gettext("Queixa, doenças, alergias, medicamentos, hábitos, histórico familiar e cadastro."),
            definition=services.default_definition(),
        )
        form.save()
        _publish(form)
        for group in groups:
            access.grant_record_access(
                actor=actor, table_key=CENTER_TABLE, record_id=center.pk, action="read", group_id=group
            )
        return center_info(center, True)

    @service_method(read_only=True, since="0.1.0")
    def center(self, *, actor: Any) -> CenterInfo:
        """The organization's center, and whether the actor changes it.

        Autorização: leitura da central.
        Erros: NotFound sem central legível (inclusive antes do ``setup``).
        Efeitos: nenhum.
        """
        center = _center(actor)
        return center_info(center, _writable(actor, center))

    @service_method(read_only=True, since="0.1.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has the center, for the clinic setup assistant.

        Autorização: nenhuma além do contexto (só diz se existe).
        Erros: nenhum além do contrato.
        Efeitos: nenhum.
        """
        return IntakeCenter.objects.exists()

    # ---------------------------------------------------------------- forms

    @service_method(read_only=True, since="0.1.0")
    def forms(self, *, actor: Any, active_only: bool = False) -> tuple[FormInfo, ...]:
        """The forms of the center, by name; with ``active_only``, only the active ones.

        Autorização: leitura da central.
        Erros: NotFound sem central legível.
        Efeitos: nenhum.
        """
        _center(actor)
        rows = _rows(IntakeForm, actor)
        if active_only:
            rows = rows.filter(is_active=True)
        return tuple(form_info(row) for row in rows.order_by("name", "sysid")[:200])

    @service_method(read_only=True, since="0.1.0")
    def form(self, *, actor: Any, form_id: UUID) -> FormDetail:
        """A form with its draft and its versions.

        Autorização: leitura da central.
        Erros: NotFound para formulário inexistente ou de outra organização.
        Efeitos: nenhum.
        """
        center = _center(actor)
        row = _form(actor, form_id)
        versions = _rows(IntakeFormVersion, actor).filter(form=row).order_by("-number")
        return FormDetail(
            form=form_info(row),
            sections=_sections(row.definition),
            versions=tuple(version_info(item) for item in versions),
            writable=_writable(actor, center),
        )

    @service_method(read_only=True, since="0.1.0")
    def form_version(self, *, actor: Any, version_id: UUID) -> VersionDetail:
        """A published version, with the questions as they were published.

        Autorização: leitura da central.
        Erros: NotFound para versão inexistente ou de outra organização.
        Efeitos: nenhum.
        """
        _center(actor)
        row = _rows(IntakeFormVersion, actor).filter(pk=as_uuid(version_id, field="version_id")).first()
        if row is None:
            raise NotFound()
        return VersionDetail(version_info(row), _sections(row.definition))

    @service_method(read_only=False, since="0.1.0")
    def create_form(self, *, actor: Any, name: str, description: str = "", idempotency_key: str) -> FormInfo:
        """A new form with an empty draft, not published.

        Autorização: alteração da central.
        Erros: NotFound sem central; Forbidden só com leitura; InvalidInput para nome ou descrição;
        Conflict("form_exists") para um nome já usado.
        Efeitos: cria o formulário. A mesma chave devolve o já criado.
        """
        from skeleton.tenancy.context import current_context

        _key(idempotency_key)
        center = _center(actor, write=True)
        name, description = _name(name, description)
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-intake:form:{organization}:{idempotency_key}")
        existing = _rows(IntakeForm, actor).filter(pk=sysid).first()
        if existing is not None:
            return form_info(existing)
        if _rows(IntakeForm, actor).filter(name=name).exists():
            raise Conflict("form_exists")
        row = IntakeForm(
            sysid=sysid,
            organization_id=organization,
            center=center,
            name=name,
            description=description,
            definition=spec.empty(),
        )
        _save_unique(row, "form_exists")
        return form_info(row)

    @service_method(read_only=False, since="0.1.0")
    def rename_form(
        self, *, actor: Any, form_id: UUID, name: str, description: str = "", expected_revision: int
    ) -> FormInfo:
        """Change the name and the description of a form; the versions keep the name they had.

        Autorização: alteração da central.
        Erros: NotFound; Forbidden; InvalidInput; Conflict("form_exists") ou Conflict("stale_revision").
        Efeitos: grava o nome e a descrição; o rascunho passa a ter o que publicar.
        """
        row = _form(actor, form_id, write=True)
        _revision(row, expected_revision)
        name, description = _name(name, description)
        if name != row.name and _rows(IntakeForm, actor).filter(name=name).exclude(pk=row.pk).exists():
            raise Conflict("form_exists")
        if (name, description) != (row.name, row.description):
            row.draft_changed = row.draft_changed or name != row.name
            row.name, row.description = name, description
            _save_unique(row, "form_exists")
        return form_info(row)

    @service_method(read_only=False, since="0.1.0")
    def set_form_active(self, *, actor: Any, form_id: UUID, is_active: bool, expected_revision: int) -> FormInfo:
        """Turn a form off (no new requests are sent with it) or on again; nothing is deleted.

        Autorização: alteração da central.
        Erros: NotFound; Forbidden; InvalidInput; Conflict("stale_revision").
        Efeitos: grava a situação; versões e pedidos já enviados continuam legíveis.
        """
        row = _form(actor, form_id, write=True)
        _revision(row, expected_revision)
        if not isinstance(is_active, bool):
            raise InvalidInput({"is_active": [gettext("Diga se o formulário fica ativo.")]})
        if row.is_active != is_active:
            row.is_active = is_active
            row.save()
        return form_info(row)

    @service_method(read_only=False, since="0.1.0")
    def publish_form(self, *, actor: Any, form_id: UUID, expected_revision: int) -> VersionInfo:
        """Freeze the draft in a new version; the earlier versions stay as they were.

        Autorização: alteração da central.
        Erros: NotFound; Forbidden; Conflict("stale_revision"); Conflict("nothing_to_publish") sem
        mudança desde a última versão; InvalidInput para rascunho sem pergunta ou que o paciente não
        conseguiria responder.
        Efeitos: cria a versão seguinte e a torna a corrente.
        """
        row = _form(actor, form_id, write=True)
        _revision(row, expected_revision)
        if row.published_version and not row.draft_changed:
            raise Conflict("nothing_to_publish")
        return version_info(_publish(row))

    # ---------------------------------------------------------------- the draft

    def _change(self, actor: Any, form_id: object, expected_revision: object, change: Any) -> FormInfo:
        row = _form(actor, form_id, write=True)
        _revision(row, expected_revision)
        draft = change(spec.normalized(row.definition))
        if draft != spec.normalized(row.definition):
            row.definition = draft
            row.draft_changed = True
            row.save()
        return form_info(row)

    @service_method(read_only=False, since="0.1.0")
    def add_section(self, *, actor: Any, form_id: UUID, title: str, expected_revision: int) -> FormInfo:
        """A new section, at the end of the draft.

        Autorização: alteração da central.
        Erros: NotFound; Forbidden; InvalidInput("title"); Conflict("stale_revision").
        Efeitos: grava o rascunho.
        """
        return self._change(actor, form_id, expected_revision, lambda draft: spec.add_section(draft, title=title)[0])

    @service_method(read_only=False, since="0.1.0")
    def add_block(self, *, actor: Any, form_id: UUID, block: str, expected_revision: int) -> FormInfo:
        """A ready-made block (``definition.BLOCKS``) at the end of the draft, once per form.

        Autorização: alteração da central.
        Erros: NotFound; Forbidden; InvalidInput("block") para bloco desconhecido ou repetido;
        Conflict("stale_revision").
        Efeitos: grava o rascunho.
        """
        return self._change(actor, form_id, expected_revision, lambda draft: spec.add_section(draft, block=block)[0])

    @service_method(read_only=False, since="0.1.0")
    def edit_section(
        self, *, actor: Any, form_id: UUID, section_key: str, title: str, expected_revision: int
    ) -> FormInfo:
        """Rename a section of the draft.

        Autorização: alteração da central.
        Erros: NotFound (também para seção que o rascunho não tem); Forbidden; InvalidInput("title");
        Conflict("stale_revision").
        Efeitos: grava o rascunho.
        """
        return self._change(
            actor, form_id, expected_revision, lambda draft: spec.edit_section(draft, section_key, title=title)
        )

    @service_method(read_only=False, since="0.1.0")
    def remove_section(self, *, actor: Any, form_id: UUID, section_key: str, expected_revision: int) -> FormInfo:
        """Take a section and its questions out of the draft (the versions keep them).

        Autorização: alteração da central.
        Erros: NotFound; Forbidden; InvalidInput("section") enquanto outra pergunta depende de uma
        dela; Conflict("stale_revision").
        Efeitos: grava o rascunho.
        """
        return self._change(actor, form_id, expected_revision, lambda draft: spec.remove_section(draft, section_key))

    @service_method(read_only=False, since="0.1.0")
    def move_section(
        self, *, actor: Any, form_id: UUID, section_key: str, offset: int, expected_revision: int
    ) -> FormInfo:
        """Move a section one place up (``-1``) or down (``1``).

        Autorização: alteração da central.
        Erros: NotFound; Forbidden; InvalidInput("section") quando uma condição passaria a apontar
        para adiante; Conflict("stale_revision").
        Efeitos: grava o rascunho; no limite, nada muda.
        """
        return self._change(
            actor, form_id, expected_revision, lambda draft: spec.move_section(draft, section_key, offset)
        )

    @service_method(read_only=False, since="0.1.0")
    def add_question(
        self, *, actor: Any, form_id: UUID, section_key: str, question: QuestionInput, expected_revision: int
    ) -> FormInfo:
        """A new question at the end of a section that is not a ready-made block.

        Autorização: alteração da central.
        Erros: NotFound; Forbidden; InvalidInput com o campo da pergunta (tipo, texto, opções,
        limites, condição que aponta para pergunta inexistente, posterior ou condicional);
        Conflict("stale_revision").
        Efeitos: grava o rascunho.
        """
        values = _question_values(question)
        return self._change(
            actor, form_id, expected_revision, lambda draft: spec.add_question(draft, section_key, values)[0]
        )

    @service_method(read_only=False, since="0.1.0")
    def edit_question(
        self, *, actor: Any, form_id: UUID, question_key: str, question: QuestionInput, expected_revision: int
    ) -> FormInfo:
        """Change a question of the draft (not a block's); the versions keep it as published.

        Autorização: alteração da central.
        Erros: os de ``add_question``, e InvalidInput("condition") quando uma pergunta que depende
        desta deixaria de ter a resposta que espera.
        Efeitos: grava o rascunho.
        """
        values = _question_values(question)
        return self._change(
            actor, form_id, expected_revision, lambda draft: spec.edit_question(draft, question_key, values)
        )

    @service_method(read_only=False, since="0.1.0")
    def remove_question(self, *, actor: Any, form_id: UUID, question_key: str, expected_revision: int) -> FormInfo:
        """Take a question out of the draft (not a block's).

        Autorização: alteração da central.
        Erros: NotFound; Forbidden; InvalidInput("question") enquanto outra depende dela;
        Conflict("stale_revision").
        Efeitos: grava o rascunho.
        """
        return self._change(actor, form_id, expected_revision, lambda draft: spec.remove_question(draft, question_key))

    @service_method(read_only=False, since="0.1.0")
    def move_question(
        self, *, actor: Any, form_id: UUID, question_key: str, offset: int, expected_revision: int
    ) -> FormInfo:
        """Move a question one place up or down in its section.

        Autorização: alteração da central.
        Erros: NotFound; Forbidden; InvalidInput("question") quando uma condição passaria a apontar
        para adiante; Conflict("stale_revision").
        Efeitos: grava o rascunho; no limite, nada muda.
        """
        return self._change(
            actor, form_id, expected_revision, lambda draft: spec.move_question(draft, question_key, offset)
        )

    # ---------------------------------------------------------------- appointment types

    @service_method(read_only=True, since="0.1.0")
    def appointment_type_forms(self, *, actor: Any) -> tuple[TypeFormInfo, ...]:
        """Which form each appointment type gets, and how many days before.

        Autorização: leitura da central.
        Erros: NotFound sem central legível.
        Efeitos: nenhum.
        """
        _center(actor)
        return tuple(type_form_info(row) for row in _rows(AppointmentTypeForm, actor).order_by("created_at", "sysid"))

    @service_method(read_only=False, since="0.1.0")
    def link_appointment_type(
        self, *, actor: Any, appointment_type_id: UUID, form_id: UUID, days_before: int, idempotency_key: str
    ) -> TypeFormInfo:
        """The appointments of a type get the form ``days_before`` (1 to 30) their start.

        Autorização: alteração da central e leitura do tipo de consulta na Agenda médica.
        Erros: NotFound; Forbidden; InvalidInput para tipo, formulário (ativo e publicado) ou dias;
        Conflict("type_linked") para um tipo que já tem formulário.
        Efeitos: cria o vínculo. A mesma chave devolve o já criado.
        """
        from skeleton.tenancy.context import current_context

        _key(idempotency_key)
        center = _center(actor, write=True)
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-intake:type-form:{organization}:{idempotency_key}")
        existing = _rows(AppointmentTypeForm, actor).filter(pk=sysid).first()
        if existing is not None:
            return type_form_info(existing)
        kind = _appointment_type(actor, appointment_type_id)
        form = _published_form(actor, form_id)
        days = _days(days_before)
        if _rows(AppointmentTypeForm, actor).filter(appointment_type_id=kind).exists():
            raise Conflict("type_linked")
        row = AppointmentTypeForm(
            sysid=sysid,
            organization_id=organization,
            center=center,
            appointment_type_id=kind,
            form=form,
            days_before=days,
        )
        _save_unique(row, "type_linked")
        from .jobs import start

        start(actor, center)
        return type_form_info(row)

    @service_method(read_only=False, since="0.1.0")
    def update_appointment_type_form(
        self,
        *,
        actor: Any,
        link_id: UUID,
        form_id: UUID,
        days_before: int,
        is_active: bool,
        expected_revision: int,
    ) -> TypeFormInfo:
        """Change the form or the days of a type, or turn its sending off.

        Autorização: alteração da central.
        Erros: NotFound; Forbidden; InvalidInput; Conflict("stale_revision").
        Efeitos: grava o vínculo; vale para os próximos pedidos.
        """
        _center(actor, write=True)
        row = _rows(AppointmentTypeForm, actor, "update").filter(pk=as_uuid(link_id, field="link_id")).first()
        if row is None:
            raise NotFound()
        _revision(row, expected_revision)
        if not isinstance(is_active, bool):
            raise InvalidInput({"is_active": [gettext("Diga se o envio fica ligado.")]})
        pk = as_uuid(form_id, field="form_id")
        form = row.form if pk == row.form_id and not is_active else _published_form(actor, pk)
        row.form, row.days_before, row.is_active = form, _days(days_before), is_active
        row.save()
        if is_active:
            from .jobs import start

            start(actor, row.center)
        return type_form_info(row)

    # ------------------------------------------------------------------------- requests (#173)

    @service_method(read_only=True, since="0.1.0")
    def sendable_forms(self, *, actor: Any) -> tuple[FormInfo, ...]:
        """The forms a request may use: active and published, by name.

        Autorização: leitura da central.
        Erros: NotFound sem a leitura.
        Efeitos: nenhum.
        """
        _center(actor)
        rows = _rows(IntakeForm, actor).filter(is_active=True, published_version__gte=1).order_by("name", "sysid")
        return tuple(form_info(row) for row in rows)

    @service_method(read_only=True, since="0.1.0")
    def appointment_requests(self, *, actor: Any, appointment_id: UUID) -> tuple[RequestInfo, ...]:
        """The requests of an appointment, the oldest first.

        Autorização: leitura da central e da consulta.
        Erros: NotFound sem uma delas, ou para consulta inexistente ou de outra organização.
        Efeitos: nenhum.
        """
        from applications.med_scheduling.service_api import SchedulingService

        pk = as_uuid(appointment_id, field="appointment_id")
        _center(actor)
        SchedulingService().appointment(actor=actor, appointment_id=pk)
        rows = _rows(IntakeRequest, actor).filter(appointment_id=pk).select_related("form", "version")
        return tuple(request_info(row) for row in rows.order_by("created_at", "sysid"))

    @service_method(read_only=True, since="0.1.0")
    def patient_requests(self, *, actor: Any, patient_id: UUID) -> tuple[RequestInfo, ...]:
        """The requests of a patient, the newest first.

        Autorização: leitura da central e do cadastro do paciente.
        Erros: NotFound sem uma delas.
        Efeitos: nenhum.
        """
        from applications.med_patients.service_api import PatientService

        pk = as_uuid(patient_id, field="patient_id")
        _center(actor)
        PatientService().summary(actor=actor, patient_id=pk)
        rows = _rows(IntakeRequest, actor).filter(patient_id=pk).select_related("form", "version")
        return tuple(request_info(row) for row in rows.order_by("-created_at", "sysid"))

    @service_method(read_only=False, since="0.1.0")
    def request_form(self, *, actor: Any, appointment_id: UUID, form_id: UUID, idempotency_key: str) -> IssuedRequest:
        """Ask the appointment's patient to answer the form's published version; the new link comes only here.

        The request lasts until the appointment starts. The link's token is never kept, so the same
        ``idempotency_key`` again is ``Conflict("request_exists")``, as is a second request of the
        same form for the same appointment: that one is sent again by ``resend``.

        Autorização: leitura da central, da consulta e do cadastro do paciente.
        Erros: NotFound sem uma delas; InvalidInput para formulário inativo, sem versão publicada
        ou ilegível; Conflict("request_exists"), Conflict("appointment_closed") para consulta que
        começou, foi cancelada ou concluída, Conflict("no_birth_date") para paciente sem data de
        nascimento e Conflict("patient_unavailable") para paciente falecido, anonimizado ou com o
        tratamento restrito.
        Efeitos: grava o pedido e o link público (auditado pelo núcleo).
        """
        key = _key(idempotency_key)
        center = _center(actor)
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-intake:request:{center.organization_id}:{key}")
        if IntakeRequest.objects.filter(pk=sysid).exists():
            raise Conflict("request_exists")
        appointment = _sendable(actor, appointment_id)
        form = _rows(IntakeForm, actor).filter(pk=as_uuid(form_id, field="form_id")).first()
        if form is None or not form.is_active or form.published_version < 1:
            raise InvalidInput({"form_id": [gettext("Escolha um formulário ativo e publicado.")]})
        if _rows(IntakeRequest, actor).filter(appointment_id=appointment.sysid, form=form).exists():
            raise Conflict("request_exists")
        version = IntakeFormVersion.objects.get(form=form, number=form.published_version)
        birth_date = _birth_date(actor, appointment.patient_id)
        row = IntakeRequest(
            sysid=sysid,
            organization_id=center.organization_id,
            center=center,
            appointment_id=appointment.sysid,
            patient_id=appointment.patient_id,
            form=form,
            version=version,
            deadline=appointment.starts_at,
            birth_check=requesting.birth_check(sysid, birth_date),
        )
        _save_unique(row, "request_exists")
        issued = requesting.issue(actor, row)
        return IssuedRequest(request_info(row), issued.url or issued.path, issued.expires_at)

    @service_method(read_only=False, since="0.1.0")
    def resend(self, *, actor: Any, request_id: UUID, expected_revision: int) -> IssuedRequest:
        """A new link for an open request: the old one stops working and a blocked request opens again.

        The birth date is read again (the registration may have been corrected) and the wrong
        attempts start over; the patient's draft stays.

        Autorização: leitura da central, da consulta e do cadastro do paciente.
        Erros: NotFound; Conflict("stale_revision"), Conflict("request_closed") para pedido
        respondido ou cancelado, e os de ``request_form`` sobre a consulta e o paciente.
        Efeitos: revoga o link anterior e grava o novo (auditados pelo núcleo).
        """
        _center(actor)
        pk = as_uuid(request_id, field="request_id")
        row = _rows(IntakeRequest, actor).select_for_update().filter(pk=pk).select_related("form", "version").first()
        if row is None:
            raise NotFound()
        _revision(row, expected_revision)
        if row.status not in requesting.OPEN:
            raise Conflict("request_closed")
        appointment = _sendable(actor, row.appointment_id)
        row.birth_check = requesting.birth_check(row.pk, _birth_date(actor, row.patient_id))
        row.status, row.failed_attempts, row.deadline = IntakeRequest.Status.PENDING, 0, appointment.starts_at
        issued = requesting.issue(actor, row)
        return IssuedRequest(request_info(row), issued.url or issued.path, issued.expires_at)

    @service_method(read_only=True, since="0.1.0")
    def pending(self, *, actor: Any, patient_id: UUID | None = None) -> tuple[PendingReview, ...]:
        """Registrations awaiting review, the nearest appointment first and the past ones at the end; at most 200.

        Each row has the appointment's start and the patient's code (0.6.0). The names are read in one
        batch; whether the actor changes the registration is asked of a few patients, and each review
        page asks it again of its own.
        Autorização: leitura da central e alteração no cadastro.
        Erros: NotFound sem central.
        Efeitos: nenhum.
        """
        _center(actor)
        from django.utils import timezone

        from applications.med_patients.service_api import PatientService, clinic_local

        rows = (
            _rows(IntakeRequest, actor)
            .filter(registry_pending=True)
            .select_related("version")
            .only("patient_id", "answered_at", "deadline", "version__name")
        )
        if patient_id is not None:
            rows = rows.filter(patient_id=as_uuid(patient_id, field="patient_id"))
        today = clinic_local(timezone.now(), actor=actor).replace(hour=0, minute=0, second=0, microsecond=0)
        coming = list(rows.filter(deadline__gte=today).order_by("deadline", "answered_at")[:MAX_PENDING])
        past = rows.filter(deadline__lt=today).order_by("-deadline", "answered_at")
        found = coming + list(past[: MAX_PENDING - len(coming)])
        if not found:
            return ()
        service = PatientService()
        ids = tuple(dict.fromkeys(row.patient_id for row in found))
        patients = {item.sysid: item for item in service.summaries(actor=actor, patient_ids=ids)}
        if not any(service.header(actor=actor, patient_id=pk).writable for pk in list(patients)[:WRITABLE_PROBES]):
            return ()
        return tuple(
            PendingReview(
                row.pk,
                patients[row.patient_id].display_name,
                row.version.name,
                row.answered_at,
                row.deadline,
                patients[row.patient_id].code,
                row.patient_id,
            )
            for row in found
            if row.patient_id in patients
        )

    @service_method(read_only=True, since="0.1.0")
    def registration(self, *, actor: Any, request_id: UUID) -> RegistrationReview:
        """Compare only the registration fields.
        Autorização: leitura da central e alteração no cadastro.
        Erros: NotFound, Conflict para tratamento restrito ou anonimização.
        Efeitos: nenhum.
        """
        return _registration(actor, _answered(actor, request_id))[0]

    @service_method(read_only=False, since="0.1.0")
    def review_registration(
        self, *, actor: Any, request_id: UUID, expected_revision: int, coverage_token: str, selected: tuple[str, ...]
    ) -> None:
        """Apply the selected differences, or dismiss the review.
        Autorização: leitura da central e alteração no cadastro.
        Erros: NotFound, InvalidInput, Conflict por revisão ou restrição.
        Efeitos: alterações pelo Core e decisão no pedido.
        """
        from dataclasses import fields
        from datetime import date

        from applications.med_patients.service_api import CoverageInput, PatientService

        row = _answered(actor, request_id, lock=True)
        review, card = _registration(actor, row)
        if review.revision != expected_revision or review.coverage_token != coverage_token:
            raise Conflict("stale_revision")
        changes = {f.code: f.informed for f in review.fields if f.changed}
        if not set(selected) <= changes.keys():
            raise InvalidInput({"selected": [gettext("Escolha apenas campos alterados.")]})
        if selected:
            patients = PatientService()
            patients.update(
                actor=actor,
                patient_id=row.patient_id,
                expected_revision=expected_revision,
                changes=tuple((k.split(".")[1], changes[k]) for k in selected if k.startswith("patient.")),
            )
            values = {k.split(".")[1]: changes[k] for k in selected if k.startswith("coverage.")}
            if values:
                if "valid_until" in values:
                    values["valid_until"] = date.fromisoformat(values["valid_until"])
                if card:
                    data = {f.name: getattr(card, f.name) for f in fields(CoverageInput)}
                    patients.update_coverage(
                        actor=actor,
                        coverage_id=card.sysid,
                        data=CoverageInput(**(data | values)),
                        expected_revision=card.revision,
                    )
                else:
                    if not {"insurer_name", "card_number"} <= values.keys():
                        raise InvalidInput({"selected": [gettext("Selecione o convênio e o número da carteirinha.")]})
                    patients.add_coverage(
                        actor=actor,
                        patient_id=row.patient_id,
                        data=CoverageInput(**values),
                        idempotency_key=f"intake-{row.pk}",
                    )
        row.registry_pending = False
        row.registry_review = {"by": str(actor.pk), "fields": list(selected)}
        row.status = IntakeRequest.Status.REGISTRY_REVIEWED
        row.save()

    @service_method(read_only=True, since="0.1.0")
    def clinical_answers(
        self, *, actor: Any, patient_id: UUID, encounter_id: UUID | None = None
    ) -> tuple[ClinicalReview, ...]:
        """Read answered forms on the patient tab or in the author's draft.
        Autorização: leitura da central e do arquivo clínico.
        Erros: NotFound sem prontuário ou rascunho próprio.
        Efeitos: registra cada leitura no prontuário.
        """
        from applications.med_records.service_api import RecordsService

        patient = as_uuid(patient_id, field="patient_id")
        _center(actor)
        if encounter_id:
            header = _draft(actor, encounter_id).header
            if header.patient_id != patient:
                raise NotFound()
            chart_id = header.chart_id
        else:
            charts = RecordsService().charts_for_patient(actor=actor, patient_id=patient)
            if not charts:
                raise NotFound()
            chart_id = charts[0].sysid
        rows = (
            _rows(IntakeRequest, actor)
            .filter(patient_id=patient, answered_at__isnull=False)
            .select_related("version")
            .order_by("-answered_at")
        )
        return tuple(review for row in rows if (review := _clinical(actor, row, chart_id, encounter_id)[0]).text)

    @service_method(read_only=True, since="0.6.0")
    def patient_answers(
        self,
        *,
        actor: Any,
        patient_id: UUID,
        request_id: UUID | None = None,
        encounter_id: UUID | None = None,
    ) -> PatientAnswers:
        """The patient's tab: the latest answered form in full, or ``request_id``, and the others by name and date.

        Only the answer that comes in full is recorded as read. A form that asks nothing clinical is
        not listed; at most 20 answers. ``encounter_id`` is the draft the answer would go to; without it,
        the actor's own open encounter of the patient, when there is one.
        Autorização: leitura da central e do arquivo clínico.
        Erros: NotFound sem prontuário legível, com ``request_id`` que não é uma resposta do paciente ou
        com ``encounter_id`` que não é um rascunho do próprio ator, do paciente.
        Efeitos: registra a leitura no prontuário.
        """
        from applications.med_records.service_api import RecordsService

        patient = as_uuid(patient_id, field="patient_id")
        wanted = as_uuid(request_id, field="request_id") if request_id is not None else None
        _center(actor)
        charts = RecordsService().charts_for_patient(actor=actor, patient_id=patient)
        if not charts:
            raise NotFound()
        draft_id = chart_id = None
        if encounter_id is not None:
            header = _draft(actor, encounter_id).header
            if header.patient_id != patient:
                raise NotFound()
            draft_id, chart_id = header.sysid, header.chart_id
        elif own := _own_draft(actor, patient):
            draft_id, chart_id = own.sysid, own.chart_id
        chart = next((item for item in charts if item.sysid == chart_id), charts[0])
        found = (
            _rows(IntakeRequest, actor)
            .filter(patient_id=patient, answered_at__isnull=False)
            .select_related("version")
            .order_by("-answered_at", "pk")[:MAX_ANSWERS]
        )
        rows = [row for row in found if _asks_clinical(row)]
        current = next((row for row in rows if wanted in (None, row.pk)), None)
        if current is None and wanted is not None:
            raise NotFound()
        return PatientAnswers(
            chart.sysid,
            _clinical(actor, current, chart.sysid, draft_id)[0] if current is not None else None,
            tuple(AnswerHeader(row.pk, row.version.name, row.answered_at) for row in rows if row is not current),
            draft_id,
            chart.writable,
            bool(rows) and current is rows[0],
        )

    @service_method(read_only=False, since="0.6.0")
    def include_item(self, *, actor: Any, patient_id: UUID, request_id: UUID, key: str) -> None:
        """Add one informed allergy or medication to the lists of the chart, without an encounter.

        The same item is added once, here or by ``import_answer``.
        Autorização: leitura da central e alteração no arquivo clínico.
        Erros: NotFound para resposta de outro paciente ou prontuário ilegível; Forbidden para quem só
        lê o arquivo; InvalidInput para item que a resposta não tem.
        Efeitos: leitura registrada e o item na lista de alergias ou de medicamentos.
        """
        from applications.med_records.service_api import RecordsService

        row = _answered(actor, request_id, lock=True)
        if row.patient_id != as_uuid(patient_id, field="patient_id"):
            raise NotFound()
        charts = RecordsService().charts_for_patient(actor=actor, patient_id=row.patient_id)
        if not charts:
            raise NotFound()
        if not charts[0].writable:
            raise Forbidden()
        review, items = _clinical(actor, row, charts[0].sysid, None)
        if key not in items:
            raise InvalidInput({"key": [gettext("Confira as respostas selecionadas.")]})
        if not next(item for item in review.items if item.key == key).duplicate:
            _add_item(actor, row, charts[0].sysid, key, items[key])

    @service_method(read_only=False, since="0.1.0")
    def import_answer(
        self, *, actor: Any, encounter_id: UUID, request_id: UUID, selected: tuple[str, ...] = ()
    ) -> None:
        """Import one answer once per draft and add only the accepted items.
        Autorização: autor com alteração no arquivo e leitura da central.
        Erros: NotFound, InvalidInput, Conflict por revisão ou assinatura.
        Efeitos: leitura auditada, seção editável, itens aceitos e revisão.
        """
        from applications.med_records.service_api import RecordsService

        row = _answered(actor, request_id, lock=True)
        encounter = _draft(actor, encounter_id)
        head = encounter.header
        if head.patient_id != row.patient_id:
            raise NotFound()
        if str(head.sysid) in row.imports:
            return
        review, items = _clinical(actor, row, head.chart_id, head.sysid)
        if not review.text or not set(selected) <= items.keys():
            raise InvalidInput({"selected": [gettext("Confira as respostas selecionadas.")]})
        records = RecordsService()
        code = "med_intake.answers"
        position = 1 + max((s.position for s in encounter.sections if s.section_type == code), default=-1)
        records.save_section(
            actor=actor,
            encounter_id=head.sysid,
            section_type=code,
            position=position,
            text=review.text,
            expected_revision=head.revision,
        )
        for key in dict.fromkeys(selected):
            _add_item(actor, row, head.chart_id, key, items[key])
        row.imports[str(head.sysid)] = {"by": str(actor.pk), "items": list(selected)}
        row.status = IntakeRequest.Status.RECORD_REVIEWED
        row.save()

    @service_method(read_only=True, since="0.4.0", allow_external=True)
    def portal_requests(self, *, actor: Any) -> tuple[PortalIntake, ...]:
        """The forms the person has to answer in the portal (#47), the nearest deadline first, at most 20.

        Only pending requests of the patients the portal links to the person, before the deadline and
        of an appointment still to happen (scheduled, confirmed or arrived); an answered, cancelled,
        blocked or expired one is not listed.
        Autorização: só no portal, pelo vínculo do paciente (``PatientService.portal_patients``).
        Erros: Forbidden fora do portal; NotFound sem acesso externo ativo.
        Efeitos: nenhum.
        """
        rows = portal_rows(actor)
        return tuple(
            PortalIntake(
                row.pk,
                row.patient_id,
                patients[row.patient_id].display_name,
                row.version.name,
                appointment.starts_at,
                appointment.professional_name,
                row.deadline,
                bool(row.draft),
                row.appointment_id,
            )
            for row, appointment, patients in rows
        )

    @service_method(read_only=False, since="0.4.0", allow_external=True)
    def submit_in_portal(self, *, actor: Any, request_id: UUID) -> PortalSubmission:
        """Send the answers of a listed request in the portal (#47): sealed as by the link.

        A required answer still missing answers with its section and seals nothing. The link of the
        request is revoked by the consumer of ``med_intake.form_answered``.
        Autorização: só no portal, pelo vínculo do paciente.
        Erros: Forbidden fora do portal; NotFound para pedido que não está na lista do portal.
        Efeitos: sela a resposta, fecha o pedido e publica ``med_intake.form_answered`` com a pessoa como ator.
        """
        from . import answering, public

        found = next(iter(portal_rows(actor, lock=True, only=as_uuid(request_id, field="request_id"))), None)
        if found is None:
            raise NotFound()
        row = found[0]
        definition = spec.normalized(row.version.definition)
        gap = public.seal_answers(row, definition, answering.answered(definition, row.draft or {}), actor=actor)
        return PortalSubmission(gap is None, gap["key"] if gap else "")


def portal_rows(actor: Any, *, lock: bool = False, only: UUID | None = None) -> list[tuple[Any, Any, dict]]:
    """The pending requests of the portal's patients with their appointment still to happen, by deadline."""
    from django.utils import timezone

    from applications.med_patients.service_api import PatientService
    from applications.med_scheduling.service_api import SchedulingService

    patients = {item.sysid: item for item in PatientService().portal_patients(actor=actor, scope="act")}
    if not patients:
        return []
    appointments = {
        item.sysid: item
        for item in SchedulingService().portal_appointments(actor=actor)
        if item.status in requesting.SENDABLE
    }
    rows = IntakeRequest.objects.filter(
        patient_id__in=patients,
        appointment_id__in=appointments,
        status=IntakeRequest.Status.PENDING,
        deadline__gt=timezone.now(),
    ).select_related("version")
    if only is not None:
        rows = rows.filter(pk=only)
    if lock:
        rows = rows.select_for_update(of=("self",))
    return [(row, appointments[row.appointment_id], patients) for row in rows.order_by("deadline", "pk")[:20]]


def request_info(row: IntakeRequest) -> RequestInfo:
    return RequestInfo(
        sysid=row.pk,
        appointment_id=row.appointment_id,
        patient_id=row.patient_id,
        form_id=row.form_id,
        form_name=row.version.name,
        version_number=row.version.number,
        status=requesting.status(row),
        deadline=row.deadline,
        failed_attempts=row.failed_attempts,
        links_issued=row.links_issued,
        answered_at=row.answered_at,
        cancelled_at=row.cancelled_at,
        created_at=row.created_at,
        revision=row.revision,
    )


def _sendable(actor: Any, appointment_id: object) -> Any:
    """The appointment as the actor reads it, when a request may still be made for it."""
    from django.utils import timezone

    from applications.med_scheduling.service_api import SchedulingService

    detail = SchedulingService().appointment(
        actor=actor, appointment_id=as_uuid(appointment_id, field="appointment_id")
    )
    appointment = detail.appointment
    if appointment.status not in requesting.SENDABLE or appointment.starts_at <= timezone.now():
        raise Conflict("appointment_closed")
    return appointment


def _birth_date(actor: Any, patient_id: UUID) -> Any:
    """The patient's birth date as the actor reads it, when the patient may be asked."""
    from applications.med_patients.service_api import PatientService

    summary = PatientService().summary(actor=actor, patient_id=patient_id)
    if summary.processing_restricted or summary.status == "deceased":
        raise Conflict("patient_unavailable")
    if summary.birth_date is None:
        raise Conflict("no_birth_date")
    return summary.birth_date


def _question_values(question: object) -> dict[str, Any]:
    if not isinstance(question, QuestionInput):
        raise InvalidInput({"question": [gettext("Informe a pergunta.")]})
    return asdict(question)
