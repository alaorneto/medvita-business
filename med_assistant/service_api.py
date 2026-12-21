"""AssistantService: the consultation recorded into drafts of the encounter (#52) and the summary of the history (#53).

The contract of the suite: keyword-only methods with ``actor``, frozen DTOs, ``expected_revision``
on changes, ``idempotency_key`` on creations. The clinic's assistant (``Assistant``) keeps the
acceptance of the terms of use (ADR 1, "Governança da clínica"); without it nothing records or
summarizes. Each recording, draft and summary is its physician's alone: the service returns only
the actor's own, whoever else reads the assistant.

The patient, the consent, the chart and the encounter are Medvita Core's, read and written through
``PatientService`` and ``RecordsService`` with the physician as the actor, so every read of the
record lands in its trail and every write is the physician's. The provider is called only by the
app's system jobs (``jobs``), which alone read the platform's credential.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import PurePath
from typing import Any, BinaryIO
from uuid import UUID

from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from skeleton.service_api import (
    Conflict,
    Forbidden,
    InvalidInput,
    NotFound,
    ServiceAPI,
    as_uuid,
    service_method,
)

from . import prompts
from .models import Assistant, Draft, Recording, Summary

APP_LABEL = "med_assistant"
ASSISTANT_TABLE = "med_assistant.assistant"
RECORDING_TABLE = "med_assistant.recording"
SUMMARY_TABLE = "med_assistant.summary"
PURPOSE = "med_assistant.recording"
AI_SECTION = "med_assistant.ai_support"
PHYSICIAN_PROFILE = "med_patients.physician"
TRANSCRIBE_JOB = "med_assistant.transcribe"
SUMMARIZE_JOB = "med_assistant.summarize"
RETENTION_JOB = "med_assistant.retention"
RECORDING_METER = "med_assistant.recordings"
SUMMARY_METER = "med_assistant.summaries"
# ADR 1, "Retenção": the transcript and the drafts for 7 days; the summary until shown, at most 15 minutes.
DRAFT_DAYS = 7
SUMMARY_MINUTES = 15
# The line the encounter that received a draft carries (CFM 2.454/2026, art. 4º, V).
AI_LINE = gettext_lazy("Rascunho elaborado com apoio de inteligência artificial e revisado pelo médico.")
SUMMARY_NOTICE = gettext_lazy(
    "Resumo elaborado com apoio de inteligência artificial, só com o que está registrado no prontuário. "
    "Confira nas fontes citadas antes de usar: a decisão é do médico."
)
# The terms of use the administrator accepts for the clinic. A new text is a new version, accepted again.
TERMS_VERSION = "1"
RISK_CLASS = "medium"
RISK_LABEL = gettext_lazy("Médio")
RISK_REASON = gettext_lazy(
    "O assistente apoia sem executar: organiza e resume o que foi dito ou registrado, e todo rascunho é "
    "revisado, corrigido e salvo pelo médico, que pode descartá-lo (Resolução CFM nº 2.454/2026, Anexo II, item II)."
)
TRANSFER_TEXT = gettext_lazy(
    "Transferência internacional (Resolução CD/ANPD nº 19/2024, art. 17): o áudio da consulta gravada é "
    "transcrito no Brasil, pelo Amazon Transcribe da AWS em São Paulo, e apagado em seguida. O texto da "
    "transcrição e o trecho do prontuário que o médico pede para resumir vão ao modelo Claude, no Amazon "
    "Bedrock da AWS, que pode processá-los em outras regiões da AWS, inclusive fora do Brasil, só para "
    "devolver o rascunho ou o resumo, sem guardar o conteúdo e sem usá-lo para treinar modelos. A "
    "transferência é feita pelo Medvita, operador da clínica, com as cláusulas-padrão da ANPD."
)
TERMS_PARAGRAPHS = (
    gettext_lazy(
        "O assistente é uma ferramenta de apoio ao médico, que é o responsável final pelo prontuário "
        "(Resolução CFM nº 2.454/2026). Ele não sugere diagnóstico, conduta nem prescrição e não fala com o paciente."
    ),
    gettext_lazy(
        "A consulta só é gravada com o consentimento do paciente registrado no cadastro, que ele pode recusar "
        "ou revogar. O rascunho e a transcrição ficam no assistente até o médico aceitar ou descartar, por no "
        "máximo 7 dias; o resumo do histórico, só até ser mostrado, por no máximo 15 minutos."
    ),
    gettext_lazy(
        "O atendimento que recebe um rascunho registra que ele foi elaborado com apoio de inteligência artificial "
        "e revisado pelo médico. Nada é assinado pelo assistente."
    ),
)
# The audio the browser records, by the extension of the file sent (the core proves the type by the content).
MEDIA = {".webm": "webm", ".weba": "webm", ".ogg": "ogg", ".oga": "ogg", ".opus": "ogg", ".m4a": "mp4"}
FILE_EXTENSIONS = {"webm": "webm", "ogg": "ogg", "mp4": "m4a"}
RECENT = 20
# The encounters of the record that go to the summary, newest first (the excerpt has its own limit).
SUMMARY_ENCOUNTERS = 40
# The labels of Medvita Core's basic sections and fields, for the excerpt the summary reads.
SECTION_LABELS = {
    "med_records.anamnesis": gettext_lazy("Anamnese"),
    "med_records.vitals": gettext_lazy("Sinais vitais"),
    "med_records.physical_exam": gettext_lazy("Exame físico"),
    "med_records.assessment": gettext_lazy("Hipóteses diagnósticas"),
    "med_records.plan": gettext_lazy("Conduta"),
    "med_records.evolution": gettext_lazy("Evolução"),
    "med_records.free_text": gettext_lazy("Observações"),
    "med_records.anthropometry": gettext_lazy("Antropometria"),
}
FIELD_LABELS = {
    "chief_complaint": gettext_lazy("Queixa principal"),
    "history": gettext_lazy("História da doença atual"),
    "past_history": gettext_lazy("Antecedentes pessoais"),
    "family_history": gettext_lazy("Antecedentes familiares"),
    "habits": gettext_lazy("Hábitos de vida"),
    "subjective": gettext_lazy("Subjetivo"),
    "objective": gettext_lazy("Objetivo"),
    "assessment": gettext_lazy("Avaliação"),
    "plan": gettext_lazy("Plano"),
    "diagnoses": gettext_lazy("Diagnósticos"),
}
CONFLICTS = {
    "terms_outdated": gettext_lazy("O termo de uso do assistente mudou e precisa ser aceito de novo."),
    "no_consent": gettext_lazy("O paciente não consentiu com a gravação da consulta pelo assistente."),
    "restricted": gettext_lazy("O tratamento dos dados deste paciente está restrito."),
    "signed": gettext_lazy("O atendimento já foi assinado: o rascunho não entra mais nele."),
    "not_proposed": gettext_lazy("Este rascunho já foi aceito, descartado ou expirou."),
    "not_ready": gettext_lazy("O resumo ainda não está pronto."),
    "stale_revision": gettext_lazy("O registro mudou desde que a página abriu. Atualize a página e tente de novo."),
    "already_set_up": gettext_lazy("O assistente já foi configurado nesta organização."),
    "quota_exceeded": gettext_lazy("O limite de uso do assistente no plano da clínica acabou neste período."),
}


# ------------------------------------------------------------------------------------ DTOs


@dataclass(frozen=True, slots=True)
class AssistantInfo:
    """The clinic's assistant and its terms; ``current`` says the accepted terms are this version."""

    sysid: UUID
    terms_version: str
    current: bool
    risk_class: str
    technical_director_name: str
    technical_director_council: str
    accepted_by_name: str
    accepted_at: datetime
    writable: bool
    manages: bool
    revision: int


@dataclass(frozen=True, slots=True)
class DraftInfo:
    sysid: UUID
    recording_id: UUID
    target: str
    label: str
    text: str
    source: str
    status: str
    decided_at: datetime | None
    revision: int


@dataclass(frozen=True, slots=True)
class RecordingInfo:
    """A recording of the actor; ``drafts`` carry their text only while proposed."""

    sysid: UUID
    patient_id: UUID
    chart_id: UUID
    encounter_id: UUID
    status: str
    failure: str
    created_at: datetime
    transcribed_at: datetime | None
    drafted_at: datetime | None
    audio_removed: bool
    redacted: bool
    drafts: tuple[DraftInfo, ...]
    revision: int

    @property
    def working(self) -> bool:
        return self.status in (Recording.Status.QUEUED, Recording.Status.TRANSCRIBING, Recording.Status.DRAFTING)


@dataclass(frozen=True, slots=True)
class EncounterPanel:
    """What the assistant's page of an encounter draft shows: whether it records, and why not."""

    patient_id: UUID
    chart_id: UUID
    encounter_id: UUID
    terms_current: bool
    consent: bool
    restricted: bool
    recordings: tuple[RecordingInfo, ...]

    @property
    def can_record(self) -> bool:
        return self.terms_current and self.consent and not self.restricted


@dataclass(frozen=True, slots=True)
class SummaryInfo:
    """A summary of the actor; ``text`` is filled only in the answer of ``show_summary``, once."""

    sysid: UUID
    patient_id: UUID
    status: str
    failure: str
    encounters: int
    created_at: datetime
    ready_at: datetime | None
    shown_at: datetime | None
    text: str
    revision: int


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


def _queryset(model: type, actor: Any, action: str = "read") -> Any:
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        return authorized_queryset(model, user=actor, action=action)
    except PermissionDenied:
        raise Forbidden() from None


def _manages(actor: Any) -> bool:
    from skeleton.service_api.access import AccessService

    return "access.manage" in AccessService().capabilities(actor=actor)


def _assistant(actor: Any, *, write: bool = False) -> Assistant:
    """The organization's assistant: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    try:
        readable = _queryset(Assistant, actor)
    except Forbidden:
        raise NotFound() from None  # Without the table (the reception, the finance), as if not set up.
    found = readable.first()
    if found is None:
        raise NotFound()
    if write and not _queryset(Assistant, actor, "update").filter(pk=found.pk).exists():
        raise Forbidden()
    return found


def _current(actor: Any, *, write: bool = False) -> Assistant:
    """The assistant with the terms of this version accepted: the condition to record or summarize."""
    row = _assistant(actor, write=write)
    if row.terms_version != TERMS_VERSION:
        raise Conflict("terms_outdated")
    return row


def _name(user: Any) -> str:
    return (user.get_full_name() or user.email) if user is not None else ""


def assistant_info(actor: Any, row: Assistant) -> AssistantInfo:
    writable = _queryset(Assistant, actor, "update").filter(pk=row.pk).exists()
    return AssistantInfo(
        row.pk,
        row.terms_version,
        row.terms_version == TERMS_VERSION,
        row.risk_class,
        row.technical_director_name,
        row.technical_director_council,
        _name(row.accepted_by),
        row.accepted_at,
        writable,
        _manages(actor),
        row.revision,
    )


def draft_info(row: Draft) -> DraftInfo:
    target = prompts.BY_CODE.get(row.target)
    return DraftInfo(
        row.pk,
        row.recording_id,
        row.target,
        str(target.label) if target else row.target,
        row.text,
        row.source,
        row.status,
        row.decided_at,
        row.revision,
    )


def recording_info(row: Recording, drafts: tuple[Draft, ...] = ()) -> RecordingInfo:
    return RecordingInfo(
        row.pk,
        row.patient_id,
        row.chart_id,
        row.encounter_id,
        row.status,
        row.failure,
        row.created_at,
        row.transcribed_at,
        row.drafted_at,
        row.audio_removed_at is not None or row.attachment_id is None,
        row.redacted_at is not None,
        tuple(draft_info(item) for item in drafts),
        row.revision,
    )


def summary_info(row: Summary, text: str = "") -> SummaryInfo:
    return SummaryInfo(
        row.pk,
        row.patient_id,
        row.status,
        row.failure,
        row.encounters,
        row.created_at,
        row.ready_at,
        row.shown_at,
        text,
        row.revision,
    )


def _own(model: type, actor: Any, action: str = "read") -> Any:
    """The rows of ``model`` the actor reads (through the assistant) that are the actor's own requests.

    Without the table's permission (the reception, for one) there is none: the request of someone
    else is never told apart from one that does not exist.
    """
    try:
        rows = _queryset(model, actor, action)
    except Forbidden:
        return model.objects.none()
    if model is Draft:
        return rows.filter(recording__author_id=actor.pk)
    return rows.filter(author_id=actor.pk)


def _drafts(actor: Any, rows: list[Recording]) -> dict[UUID, tuple[Draft, ...]]:
    found: dict[UUID, list[Draft]] = {row.pk: [] for row in rows}
    for item in _own(Draft, actor).filter(recording_id__in=list(found)).order_by("position", "sysid"):
        found[item.recording_id].append(item)
    return {key: tuple(value) for key, value in found.items()}


def _records() -> Any:
    from applications.med_records.service_api import RecordsService

    return RecordsService()


def _patients() -> Any:
    from applications.med_patients.service_api import PatientService

    return PatientService()


def _draft_encounter(actor: Any, patient_id: UUID, chart_id: UUID, encounter_id: UUID) -> Any:
    """The encounter as the actor reads it, when it is the actor's own unsigned draft of this patient and chart."""
    encounter = _records().encounter(actor=actor, encounter_id=encounter_id)
    header = encounter.header
    if header.patient_id != patient_id or header.chart_id != chart_id:
        raise NotFound()
    if header.author_id != actor.pk:
        raise Forbidden(gettext("Só o autor do atendimento usa o assistente nele."))
    if header.signed:
        raise Conflict("signed")
    return encounter


def _restricted(actor: Any, patient_id: UUID) -> bool:
    header = _patients().header(actor=actor, patient_id=patient_id)
    return bool(header.processing_restricted or header.anonymized)


def _live_consent(actor: Any, patient_id: UUID) -> UUID | None:
    patients = _patients()
    if not patients.has_consent(actor=actor, patient_id=patient_id, purpose=PURPOSE):
        return None
    for consent in patients.consents(actor=actor, patient_id=patient_id):
        if consent.purpose == PURPOSE and consent.status == "granted":
            return consent.sysid
    return None


def media_format(filename: object) -> str:
    """``webm``, ``ogg`` or ``mp4`` by the extension of the recorded file; ``InvalidInput`` otherwise."""
    found = MEDIA.get(PurePath(str(filename or "")).suffix.lower())
    if found is None:
        raise InvalidInput({"audio": [gettext("Envie o áudio gravado em WebM, Ogg ou M4A.")]})
    return found


def _record_usage(actor: Any, meter: str, key: str) -> None:
    from skeleton.service_api.billing import BillingService

    try:
        BillingService().record_usage(actor=actor, meter=meter, idempotency_key=key)
    except Conflict as error:
        if error.code == "quota_exceeded":
            raise Conflict("quota_exceeded") from None
        raise


def _enqueue(actor: Any, job_type: str, field_name: str, row_id: UUID, key: str, run_after: Any = None) -> None:
    from skeleton.service_api.jobs import JobService

    JobService().enqueue(
        actor=actor,
        job_type=job_type,
        payload=((field_name, str(row_id)),),
        idempotency_key=key,
        run_after=run_after,
    )


def redact_recording(row: Recording, now: datetime) -> None:
    """Empty the transcript and every draft's text (ADR 1, "Retenção"); the situation stays."""
    for item in Draft.objects.select_for_update().filter(recording=row, redacted_at__isnull=True):
        if item.status == Draft.Status.PROPOSED:
            item.status = Draft.Status.EXPIRED
            item.decided_at = now
        item.text = ""
        item.source = ""
        item.redacted_at = now
        item.save()
    row.transcript = ""
    if row.redacted_at is None:
        row.redacted_at = now
    if row.status == Recording.Status.DRAFTED:
        row.status = Recording.Status.CLOSED
    row.save()


def redact_summary(row: Summary, now: datetime, status: str) -> None:
    row.excerpt = ""
    row.summary = ""
    row.status = status
    if row.redacted_at is None:
        row.redacted_at = now
    row.save()


def _field_text(value: Any) -> str:
    if isinstance(value, list | tuple):
        parts = []
        for item in value:
            if isinstance(item, dict):
                parts.append(" ".join(str(part) for part in item.values() if part))
            elif item:
                parts.append(str(item))
        return "; ".join(parts)
    if isinstance(value, dict):
        return "; ".join(f"{key}: {item}" for key, item in value.items() if item)
    return str(value).strip() if value not in (None, "") else ""


def _section_lines(section: Any) -> list[str]:
    label = str(SECTION_LABELS.get(section.section_type, section.section_type))
    lines = []
    try:
        data = json.loads(section.data_json or "{}")
    except ValueError:
        data = {}
    if isinstance(data, dict):
        for name, value in data.items():
            text = _field_text(value)
            if text:
                lines.append(f"{label} · {FIELD_LABELS.get(name, name)}: {text}")
    if section.text and section.text.strip():
        lines.append(f"{label}: {section.text.strip()}")
    return lines


def _encounter_block(encounter: Any, zone: Any) -> str:
    header = encounter.header
    when = timezone.localtime(header.occurred_at, zone).strftime("%d/%m/%Y")
    author = header.author_name + (f" ({header.author_council})" if header.author_council else "")
    lines = [f"[Atendimento de {when}, {author}]"]
    for section in sorted(encounter.sections, key=lambda item: (item.section_type, item.position)):
        if section.section_type == AI_SECTION:
            continue
        lines.extend(_section_lines(section))
    return "\n".join(lines)


def _excerpt(actor: Any, patient_id: UUID) -> tuple[str, int]:
    """The record of the patient as the actor reads it, for the summary; every read lands in the trail.

    No readable chart, or a chart that becomes unreadable on the way, is a refusal: never a summary
    of part of the record without saying so.
    """
    from zoneinfo import ZoneInfo

    from applications.med_patients.service_api import clinic_timezone

    zone = ZoneInfo(clinic_timezone(actor=actor).name)
    records = _records()
    charts = records.charts_for_patient(actor=actor, patient_id=patient_id)
    if not charts:
        raise Forbidden(gettext("Você não tem acesso ao prontuário deste paciente."), code="no_access")
    allergies: list[str] = []
    medications: list[str] = []
    encounters: list[Any] = []
    older = False
    try:
        for chart in charts:
            overview = records.chart_summary(actor=actor, chart_id=chart.sysid)
            allergies.extend(
                ", ".join(part for part in (row.substance, row.reaction, row.severity) if part)
                for row in overview.allergies
            )
            medications.extend(
                " ".join(part for part in (row.name, row.dose, row.route, row.frequency) if part)
                for row in overview.medications
            )
            # The newest of each chart: the limit is over all of them, after the sort below.
            found: list[Any] = []
            cursor = None
            while len(found) < SUMMARY_ENCOUNTERS:
                page = records.encounter_timeline(actor=actor, chart_id=chart.sysid, cursor=cursor, page_size=20)
                found.extend(item for item in page.items if item.header.signed)
                cursor = page.next_cursor
                if not cursor:
                    break
            older = older or bool(cursor)
            encounters.extend(found)
    except (NotFound, Forbidden):
        raise Forbidden(gettext("Você não tem acesso ao prontuário deste paciente."), code="no_access") from None
    encounters.sort(key=lambda item: item.header.occurred_at, reverse=True)
    lines = [
        gettext("Alergias ativas: %(items)s.") % {"items": "; ".join(allergies) or gettext("nenhuma registrada")},
        gettext("Medicamentos em uso: %(items)s.") % {"items": "; ".join(medications) or gettext("nenhum registrado")},
    ]
    used = 0
    size = sum(len(line) for line in lines)
    for encounter in encounters[:SUMMARY_ENCOUNTERS]:
        block = _encounter_block(encounter, zone)
        if size + len(block) > prompts.EXCERPT_LIMIT:
            break
        lines.append(block)
        size += len(block) + 2
        used += 1
    if older or len(encounters) > used:
        lines.append(gettext("[Há atendimentos mais antigos no prontuário que não entraram neste trecho.]"))
    return "\n\n".join(lines), used


# ------------------------------------------------------------------------------------ service


class AssistantService(ServiceAPI):
    """The AI assistant: the recorded consultation into drafts of the encounter, and the summary of the history."""

    app_label = APP_LABEL

    # ---------------------------------------------------------------- setup and terms

    @service_method(read_only=False, since="0.4.0")
    def setup(
        self,
        *,
        actor: Any,
        technical_director_name: str,
        technical_director_council: str,
        accepted: bool,
        idempotency_key: str,
    ) -> AssistantInfo:
        """Create the organization's assistant with the terms of use accepted, and give it to the physicians.

        The acceptance keeps the terms' version, the risk class, the technical director and who
        accepted when (ADR 1). The physicians (the group of Medvita Core's profile "Médico") read it
        and attach their recordings; each one sees only their own requests.
        Autorização: a capacidade ``access.manage`` e ``create`` na tabela do assistente.
        Erros: Forbidden; InvalidInput sem o aceite, sem o diretor técnico ou com chave inválida;
        Conflict("already_set_up") se já existe um assistente criado com outra chave.
        Efeitos: cria o assistente e concede leitura e alteração ao grupo dos médicos. A mesma chave
        devolve o já criado.
        """
        from skeleton.access.policies import has_table_permission
        from skeleton.service_api.access import AccessService
        from skeleton.tenancy.context import current_context

        _key(idempotency_key)
        name, council = _director(technical_director_name, technical_director_council, accepted)
        if not _manages(actor) or not has_table_permission(Assistant, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-assistant:{organization}:{idempotency_key}")
        existing = Assistant.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up")
            return assistant_info(actor, existing)
        row = Assistant(
            sysid=sysid,
            organization_id=organization,
            owner_id=actor.pk,
            visibility="private",
            name=gettext("Assistente"),
            terms_version=TERMS_VERSION,
            risk_class=RISK_CLASS,
            technical_director_name=name,
            technical_director_council=council,
            accepted_by_id=actor.pk,
            accepted_at=timezone.now(),
        )
        row.save()
        access = AccessService()
        group = access.profile_group(actor=actor, profile_id=PHYSICIAN_PROFILE)
        if group is not None:
            for action in ("read", "update"):
                access.grant_record_access(
                    actor=actor, table_key=ASSISTANT_TABLE, record_id=row.pk, action=action, group_id=group.sysid
                )
        return assistant_info(actor, row)

    @service_method(read_only=False, since="0.4.0")
    def accept_terms(
        self,
        *,
        actor: Any,
        technical_director_name: str,
        technical_director_council: str,
        accepted: bool,
        expected_revision: int,
    ) -> AssistantInfo:
        """Accept the terms of this version again, or with another technical director.

        Autorização: a capacidade ``access.manage`` e alteração no assistente.
        Erros: NotFound; Forbidden; InvalidInput sem o aceite ou sem o diretor técnico;
        Conflict("stale_revision").
        Efeitos: grava o novo aceite (versão, classe de risco, diretor técnico, quem e quando).
        """
        name, council = _director(technical_director_name, technical_director_council, accepted)
        if not _manages(actor):
            raise Forbidden()
        row = _assistant(actor, write=True)
        _check_revision(row, expected_revision)
        row.terms_version = TERMS_VERSION
        row.risk_class = RISK_CLASS
        row.technical_director_name = name
        row.technical_director_council = council
        row.accepted_by_id = actor.pk
        row.accepted_at = timezone.now()
        row.save()
        return assistant_info(actor, row)

    @service_method(read_only=True, since="0.4.0")
    def assistant(self, *, actor: Any) -> AssistantInfo:
        """The organization's assistant and its accepted terms.

        Autorização: leitura do assistente.
        Erros: NotFound sem assistente legível.
        Efeitos: nenhum.
        """
        return assistant_info(actor, _assistant(actor))

    @service_method(read_only=True, since="0.4.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has its assistant with the terms of this version (the setup step).

        Autorização: vínculo ativo do ator; não revela o assistente.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        return Assistant.objects.filter(terms_version=TERMS_VERSION).exists()

    # ---------------------------------------------------------------- recording (#52)

    @service_method(read_only=True, since="0.4.0")
    def encounter_panel(self, *, actor: Any, patient_id: UUID, chart_id: UUID, encounter_id: UUID) -> EncounterPanel:
        """The assistant in the actor's encounter draft: whether it records (terms, consent) and the recordings.

        Autorização: leitura do assistente; o atendimento é o rascunho do ator, lido pelo ``RecordsService``.
        Erros: NotFound sem assistente legível, atendimento ilegível ou de outro paciente ou prontuário;
        Forbidden para quem não é o autor; Conflict("signed") para atendimento assinado.
        Efeitos: a leitura do atendimento, e a dos rascunhos a revisar, entram na trilha do prontuário.
        """
        patient = as_uuid(patient_id, field="patient_id")
        chart = as_uuid(chart_id, field="chart_id")
        encounter = as_uuid(encounter_id, field="encounter_id")
        row = _assistant(actor)
        _draft_encounter(actor, patient, chart, encounter)
        restricted = _restricted(actor, patient)
        rows = list(_own(Recording, actor).filter(encounter_id=encounter).order_by("-created_at", "sysid")[:RECENT])
        drafts = _drafts(actor, rows)
        for item in rows:
            if any(draft.status == Draft.Status.PROPOSED for draft in drafts[item.pk]):
                # The drafts come from what was said in the consultation: their read is in the trail.
                _records().record_read(
                    actor=actor,
                    chart_id=chart,
                    target_app=APP_LABEL,
                    target_table=RECORDING_TABLE,
                    target_id=item.pk,
                    via="med_assistant.drafts",
                )
        return EncounterPanel(
            patient,
            chart,
            encounter,
            row.terms_version == TERMS_VERSION,
            _live_consent(actor, patient) is not None,
            restricted,
            tuple(recording_info(item, drafts[item.pk]) for item in rows),
        )

    @service_method(read_only=False, since="0.4.0")
    def record(
        self,
        *,
        actor: Any,
        patient_id: UUID,
        chart_id: UUID,
        encounter_id: UUID,
        filename: str,
        stream: BinaryIO,
        idempotency_key: str,
    ) -> RecordingInfo:
        """Keep the recorded consultation of the actor's draft and queue its transcription.

        Only with the terms of this version accepted and the patient's live consent for
        ``med_assistant.recording``. The audio is an attachment of the recording only until the
        transcription; then the job removes it.
        Autorização: alteração no assistente; o atendimento é o rascunho do ator.
        Erros: NotFound; Forbidden para quem não é o autor; InvalidInput para áudio de outro tipo, vazio
        ou acima do limite; Conflict("terms_outdated", "no_consent", "restricted", "signed",
        "quota_exceeded").
        Efeitos: grava a gravação com o áudio anexado, conta uma gravação na cobrança e enfileira a
        transcrição, na transação do chamador. A mesma chave devolve a já gravada.
        """
        from skeleton.service_api.files import FileService
        from skeleton.tenancy.context import current_context

        patient = as_uuid(patient_id, field="patient_id")
        chart = as_uuid(chart_id, field="chart_id")
        encounter = as_uuid(encounter_id, field="encounter_id")
        _key(idempotency_key)
        kind = media_format(filename)
        assistant = _current(actor, write=True)
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-assistant-recording:{organization}:{actor.pk}:{idempotency_key}")
        existing = _own(Recording, actor).filter(pk=sysid).first()
        if existing is not None:
            return recording_info(existing, _drafts(actor, [existing])[existing.pk])
        _draft_encounter(actor, patient, chart, encounter)
        if _restricted(actor, patient):
            raise Conflict("restricted")
        consent = _live_consent(actor, patient)
        if consent is None:
            raise Conflict("no_consent")
        row = Recording(
            sysid=sysid,
            organization_id=organization,
            assistant=assistant,
            author_id=actor.pk,
            patient_id=patient,
            chart_id=chart,
            encounter_id=encounter,
            consent_id=consent,
            media_format=kind,
        )
        row.save()
        attachment = FileService().attach(
            actor=actor,
            table_key=RECORDING_TABLE,
            record_id=row.pk,
            filename=f"consulta.{FILE_EXTENSIONS[kind]}",
            stream=stream,
        )
        row.attachment_id = attachment.sysid
        row.save()
        _record_usage(actor, RECORDING_METER, str(row.pk))
        _enqueue(actor, TRANSCRIBE_JOB, "recording_id", row.pk, f"{row.pk}-start")
        return recording_info(row)

    @service_method(read_only=True, since="0.4.0")
    def recording(self, *, actor: Any, recording_id: UUID) -> RecordingInfo:
        """One recording of the actor, with its drafts.

        Autorização: leitura do assistente e ser o autor da gravação.
        Erros: NotFound para gravação inexistente, de outra pessoa ou de outra organização.
        Efeitos: nenhum.
        """
        row = _own(Recording, actor).filter(pk=as_uuid(recording_id, field="recording_id")).first()
        if row is None:
            raise NotFound()
        return recording_info(row, _drafts(actor, [row])[row.pk])

    @service_method(read_only=True, since="0.4.0")
    def recordings(self, *, actor: Any) -> tuple[RecordingInfo, ...]:
        """The actor's latest recordings, newest first, without the drafts' text.

        Autorização: leitura do assistente; só as gravações do ator.
        Erros: nenhum (sem assistente legível, vazio).
        Efeitos: nenhum.
        """
        try:
            rows = list(_own(Recording, actor).order_by("-created_at", "sysid")[:RECENT])
        except Forbidden:
            return ()
        return tuple(recording_info(row) for row in rows)

    @service_method(read_only=False, since="0.4.0")
    def accept_draft(self, *, actor: Any, draft_id: UUID, text: str, expected_revision: int) -> DraftInfo:
        """Put the draft, as the actor edited it, in the encounter draft, with the line of the AI's support.

        The text goes to its field through ``RecordsService.save_section`` as the actor, after what
        the field already has; the encounter gets the section ``med_assistant.ai_support`` once.
        Nothing is signed. The draft's text is then emptied.
        Autorização: ser o autor da gravação; a escrita no atendimento é a do ``RecordsService``.
        Erros: NotFound; InvalidInput para texto vazio ou acima do limite do campo;
        Conflict("not_proposed", "signed", "stale_revision").
        Efeitos: grava a seção do atendimento e a linha do apoio da IA; marca o rascunho como aceito
        e apaga o texto dele; sem rascunho pendente, apaga a transcrição.
        """
        row = self._proposed(actor, draft_id, expected_revision)
        target = prompts.BY_CODE.get(row.target)
        if target is None:
            raise Conflict("not_proposed")
        body = text.strip() if isinstance(text, str) else ""
        if not body or len(body) > target.limit:
            raise InvalidInput(
                {"text": [gettext("Escreva o rascunho com até %(limit)s caracteres.") % {"limit": target.limit}]}
            )
        recording = row.recording
        encounter = _draft_encounter(actor, recording.patient_id, recording.chart_id, recording.encounter_id)
        encounter = _save_into(actor, encounter, target, body)
        if not any(section.section_type == AI_SECTION for section in encounter.sections):
            _records().save_section(
                actor=actor,
                encounter_id=recording.encounter_id,
                section_type=AI_SECTION,
                text=str(AI_LINE),
                expected_revision=encounter.header.revision,
            )
        return self._decide(row, Draft.Status.ACCEPTED)

    @service_method(read_only=False, since="0.4.0")
    def discard_draft(self, *, actor: Any, draft_id: UUID, expected_revision: int) -> DraftInfo:
        """Discard the draft: nothing goes to the encounter, and its text is emptied.

        Autorização: ser o autor da gravação.
        Erros: NotFound; Conflict("not_proposed", "stale_revision").
        Efeitos: marca o rascunho como descartado e apaga o texto dele; sem rascunho pendente, apaga a
        transcrição.
        """
        return self._decide(self._proposed(actor, draft_id, expected_revision), Draft.Status.DISCARDED)

    def _proposed(self, actor: Any, draft_id: UUID, expected_revision: object) -> Draft:
        _current(actor)
        row = (
            _own(Draft, actor)
            .select_for_update()
            .select_related("recording")
            .filter(pk=as_uuid(draft_id, field="draft_id"))
            .first()
        )
        if row is None:
            raise NotFound()
        _check_revision(row, expected_revision)
        if row.status != Draft.Status.PROPOSED:
            raise Conflict("not_proposed")
        return row

    def _decide(self, row: Draft, status: str) -> DraftInfo:
        now = timezone.now()
        row.status = status
        row.decided_at = now
        row.text = ""
        row.source = ""
        row.redacted_at = now
        row.save()
        recording = Recording.objects.select_for_update().get(pk=row.recording_id)
        if not Draft.objects.filter(recording=recording, status=Draft.Status.PROPOSED).exists():
            redact_recording(recording, now)
        return draft_info(row)

    # ---------------------------------------------------------------- summary (#53)

    @service_method(read_only=False, since="0.4.0")
    def request_summary(self, *, actor: Any, patient_id: UUID, idempotency_key: str) -> SummaryInfo:
        """Read the patient's record as the actor and queue its summary.

        The record is read through ``RecordsService`` with the actor (allergies, medications and the
        signed encounters, newest first), so the read lands in the chart's trail. A patient with
        restricted processing, or a record the actor does not read, is refused: never a summary of
        part of it without saying so. The excerpt waits on the request only until the job sends it.
        Autorização: leitura do assistente e do prontuário do paciente.
        Erros: NotFound para paciente ilegível; Forbidden ``no_access`` sem prontuário legível;
        Conflict("terms_outdated", "restricted", "quota_exceeded"); InvalidInput para chave inválida.
        Efeitos: registra as leituras na trilha do prontuário, grava o pedido com o trecho, conta um
        resumo na cobrança e enfileira o job, na transação do chamador. A mesma chave devolve o pedido.
        """
        from skeleton.tenancy.context import current_context

        patient = as_uuid(patient_id, field="patient_id")
        _key(idempotency_key)
        assistant = _current(actor)
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-assistant-summary:{organization}:{actor.pk}:{idempotency_key}")
        existing = _own(Summary, actor).filter(pk=sysid).first()
        if existing is not None:
            return summary_info(existing)
        if _restricted(actor, patient):
            raise Conflict("restricted")
        excerpt, used = _excerpt(actor, patient)
        row = Summary(
            sysid=sysid,
            organization_id=organization,
            assistant=assistant,
            author_id=actor.pk,
            patient_id=patient,
            encounters=used,
            excerpt=excerpt,
        )
        row.save()
        _record_usage(actor, SUMMARY_METER, str(row.pk))
        _enqueue(actor, SUMMARIZE_JOB, "summary_id", row.pk, f"{row.pk}-summarize")
        return summary_info(row)

    @service_method(read_only=True, since="0.4.0")
    def summary(self, *, actor: Any, summary_id: UUID) -> SummaryInfo:
        """The situation of a summary of the actor, never its text.

        Autorização: ser o autor do pedido.
        Erros: NotFound para pedido inexistente, de outra pessoa ou de outra organização.
        Efeitos: nenhum.
        """
        row = _own(Summary, actor).filter(pk=as_uuid(summary_id, field="summary_id")).first()
        if row is None:
            raise NotFound()
        return summary_info(row)

    @service_method(read_only=False, since="0.4.0")
    def show_summary(self, *, actor: Any, summary_id: UUID) -> SummaryInfo:
        """The summary's text, once: the answer carries it and the request forgets it (ADR 1, "Resumo").

        Autorização: ser o autor do pedido.
        Erros: NotFound; Conflict("not_ready") enquanto o job trabalha.
        Efeitos: registra a leitura do resumo na trilha do prontuário, marca o pedido como mostrado e
        apaga o resumo; o texto só vai nesta resposta.
        Um pedido já mostrado, expirado ou que falhou volta sem texto.
        """
        wanted = _own(Summary, actor).filter(pk=as_uuid(summary_id, field="summary_id"))
        row = wanted.first()
        if row is None:
            raise NotFound()
        if row.status == Summary.Status.QUEUED:
            # Before the lock: the job holds the row while the model writes, for minutes.
            raise Conflict("not_ready")
        row = wanted.select_for_update().get()
        if row.status != Summary.Status.READY:
            return summary_info(row)
        text = row.summary
        records = _records()
        for chart in records.charts_for_patient(actor=actor, patient_id=row.patient_id):
            records.record_read(
                actor=actor,
                chart_id=chart.sysid,
                target_app=APP_LABEL,
                target_table=SUMMARY_TABLE,
                target_id=row.pk,
                via="med_assistant.summary",
            )
        now = timezone.now()
        row.shown_at = now
        redact_summary(row, now, Summary.Status.SHOWN)
        return summary_info(row, text)

    @service_method(read_only=True, since="0.4.0")
    def summaries(self, *, actor: Any) -> tuple[SummaryInfo, ...]:
        """The actor's latest summaries, newest first, without the text.

        Autorização: leitura do assistente; só os pedidos do ator.
        Erros: nenhum (sem assistente legível, vazio).
        Efeitos: nenhum.
        """
        try:
            rows = list(_own(Summary, actor).order_by("-created_at", "sysid")[:RECENT])
        except Forbidden:
            return ()
        return tuple(summary_info(row) for row in rows)


def _director(name: object, council: object, accepted: object) -> tuple[str, str]:
    errors: dict[str, list[str]] = {}
    name_text = name.strip() if isinstance(name, str) else ""
    council_text = council.strip() if isinstance(council, str) else ""
    if not 3 <= len(name_text) <= 150:
        errors["technical_director_name"] = [gettext("Informe o nome do diretor técnico.")]
    if not 3 <= len(council_text) <= 40:
        errors["technical_director_council"] = [gettext("Informe o registro do diretor técnico no conselho.")]
    if accepted is not True:
        errors["accepted"] = [gettext("Aceite o termo de uso para usar o assistente.")]
    if errors:
        raise InvalidInput(errors)
    return name_text, council_text


def _save_into(actor: Any, encounter: Any, target: prompts.Target, body: str) -> Any:
    """Write ``body`` after what the target field (or section text) of the draft already has."""
    section = next(
        (item for item in encounter.sections if item.section_type == target.section_type and item.position == 0),
        None,
    )
    data: dict[str, Any] = {}
    text = ""
    if section is not None:
        try:
            loaded = json.loads(section.data_json or "{}")
        except ValueError:
            loaded = {}
        data = {
            key: value for key, value in (loaded if isinstance(loaded, dict) else {}).items() if value not in (None, "")
        }
        text = section.text or ""
    if target.field:
        before = str(data.get(target.field) or "").strip()
        data[target.field] = f"{before}\n\n{body}" if before else body
    else:
        text = f"{text.strip()}\n\n{body}" if text.strip() else body
    return _records().save_section(
        actor=actor,
        encounter_id=encounter.header.sysid,
        section_type=target.section_type,
        data=tuple(sorted(data.items())),
        text=text,
        position=0,
        expected_revision=encounter.header.revision,
    )


def stale(moment: datetime | None, *, days: int = 0, minutes: int = 0) -> bool:
    return moment is not None and moment <= timezone.now() - timedelta(days=days, minutes=minutes)
