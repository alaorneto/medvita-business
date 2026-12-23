"""TelehealthService: the video room of each teleconsultation, the patient's consent, the record and the documents.

The contract of the suite: keyword-only methods with ``actor``, frozen DTOs, ``expected_revision``
on changes, ``idempotency_key`` on creations. The clinic's teleconsultation (``Telehealth``) holds
the rooms and the documents sent. The appointment, the patient, the encounter and the documents are
Medvita Core's, read through ``SchedulingService``, ``PatientService`` and ``RecordsService`` with the
actor; the prescription is sent by the Prescrição app, found in the service registry.

A room is made by the schedule's events for an appointment of modality "telehealth" (``integration``).
Nobody enters through this service directly: the provider's secret is read only in
``system_context``, so the professional's entry and the patient's go through a public link of the
core whose handler (``public.py``) signs the provider's credential and redirects to the room. The
patient accepts the term of the teleconsultation each time (CFM 2.314/2022, art. 15) before entering;
the acceptance is kept on the room and written in the encounter with the rest of the teleconsultation.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from skeleton.service_api import (
    Conflict,
    Forbidden,
    InvalidInput,
    NotFound,
    ServiceAPI,
    Unavailable,
    as_uuid,
    service_method,
)

from .models import Room, SentDocument, Telehealth

APP_LABEL = "med_telehealth"
TELEHEALTH_TABLE = "med_telehealth.telehealth"
ROOM_TABLE = "med_telehealth.room"
DOCUMENT_TABLE = "med_telehealth.sentdocument"
PURPOSE = "med_telehealth.teleconsultation"
CONTACT_PURPOSE = "med_patients.contact"
SECTION_TYPE = "med_telehealth.teleconsultation"
SECRET_NAME = "jitsi_app_secret"  # noqa: S105 - the name of the app secret, not its value
# The room opens this long before the appointment and takes entries this long after its end.
EARLY = timedelta(minutes=15)
# The line the records add to a document issued in a teleconsultation (CFM 2.314/2022, art. 13; #216).
DOCUMENT_NOTE = gettext_lazy("Documento emitido por telemedicina (Resolução CFM nº 2.314/2022).")
LATE = timedelta(minutes=60)
# The professional's entry link lives this long: it only takes them to the room.
ENTRY_MINUTES = 5
# Entries a patient's link takes (a call that drops is entered again).
PATIENT_USES = 20
DOCUMENT_DAYS = 30
SEND_FAILED = "send_failed"
# The term the patient accepts before each teleconsultation (CFM 2.314/2022, art. 15). A new text is a
# new version: the acceptance keeps the version it was given to.
TERM_VERSION = "1"
TERM_TITLE = gettext_lazy("Termo de concordância com a teleconsulta")
TERM_PARAGRAPHS = (
    gettext_lazy(
        "Concordo em ser atendido(a) por teleconsulta, por vídeo, e autorizo a transmissão da minha imagem, da "
        "minha voz e dos meus dados de saúde para esse atendimento."
    ),
    gettext_lazy(
        "Sei que o atendimento segue o sigilo médico, que é registrado no meu prontuário e que a chamada não é "
        "gravada. Os dados da consulta podem ser compartilhados com outros profissionais que me atendem, para a "
        "continuidade do cuidado, como no atendimento presencial."
    ),
    gettext_lazy(
        "Sei que posso recusar a teleconsulta e pedir o atendimento presencial, e que eu ou o profissional "
        "podemos interromper a chamada e convertê-la em consulta presencial a qualquer momento, inclusive quando "
        "o exame à distância não for suficiente."
    ),
    gettext_lazy(
        "Estou em um lugar reservado e uso um aparelho meu ou de minha confiança. Não vou gravar nem "
        "compartilhar a chamada."
    ),
)
CLOSED_REASONS = {
    "cancelled": gettext_lazy("Consulta cancelada"),
    "in_person": gettext_lazy("Consulta passou a presencial"),
}


# ------------------------------------------------------------------------------------ DTOs


@dataclass(frozen=True, slots=True)
class TelehealthInfo:
    sysid: UUID
    name: str
    send_link: bool
    writable: bool
    manages: bool
    revision: int


@dataclass(frozen=True, slots=True)
class RoomInfo:
    """A room without its provider name: when it opens and closes, the link, the consent and the entries."""

    sysid: UUID
    appointment_id: UUID
    patient_id: UUID
    schedule_id: UUID
    starts_at: datetime
    ends_at: datetime
    opens_at: datetime
    closes_at: datetime
    status: str
    closed_reason: str
    link_sent_at: datetime | None
    consented_at: datetime | None
    term_version: str
    professional_joined_at: datetime | None
    patient_joined_at: datetime | None
    encounter_id: UUID | None
    recorded_at: datetime | None
    revision: int

    @property
    def is_open(self) -> bool:
        return self.status == Room.Status.OPEN


@dataclass(frozen=True, slots=True)
class IssuedRoomLink:
    """An address that exists only in this answer."""

    url: str = ""
    expires_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class DocumentOption:
    """A document of the patient issued during the teleconsultation's window, and whether it was sent."""

    document_id: UUID
    title: str
    kind: str
    issued_at: datetime | None
    prescription: bool
    sent_at: datetime | None
    channel: str


@dataclass(frozen=True, slots=True)
class SentDocumentInfo:
    sysid: UUID
    document_id: UUID
    sent: bool
    channel: str
    reason: str
    signed: bool
    url: str = ""
    expires_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class PortalRoom:
    """A teleconsultation of a patient the person acts for, as the portal shows it."""

    appointment_id: UUID
    patient_id: UUID
    starts_at: datetime
    opens_at: datetime
    closes_at: datetime
    professional_name: str
    can_enter: bool


def window(starts_at: datetime, ends_at: datetime) -> tuple[datetime, datetime]:
    """When a room takes entries: from ``EARLY`` before the start to ``LATE`` after the end."""
    return starts_at - EARLY, ends_at + LATE


def room_info(row: Room) -> RoomInfo:
    opens, closes = window(row.starts_at, row.ends_at)
    return RoomInfo(
        row.pk,
        row.appointment_id,
        row.patient_id,
        row.schedule_id,
        row.starts_at,
        row.ends_at,
        opens,
        closes,
        row.status,
        row.closed_reason,
        row.sent_at,
        row.consented_at,
        row.term_version,
        row.professional_joined_at,
        row.patient_joined_at,
        row.encounter_id,
        row.recorded_at,
        row.revision,
    )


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


def _telehealth(actor: Any, *, write: bool = False) -> Telehealth:
    """The organization's teleconsultation: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    found = _queryset(Telehealth, actor, "update" if write else "read").first()
    if found is None and write and _queryset(Telehealth, actor).exists():
        raise Forbidden()
    if found is None:
        raise NotFound()
    return found


def _manages(actor: Any) -> bool:
    from skeleton.service_api.access import AccessService

    return "access.manage" in AccessService().capabilities(actor=actor)


def telehealth_info(actor: Any, row: Telehealth) -> TelehealthInfo:
    writable = _queryset(Telehealth, actor, "update").filter(pk=row.pk).exists()
    return TelehealthInfo(row.pk, row.name, row.send_link, writable, _manages(actor), row.revision)


def _appointment(actor: Any, appointment_id: object) -> Any:
    """The appointment as the actor reads it at the schedule (``NotFound`` otherwise)."""
    from applications.med_scheduling.service_api import SchedulingService

    return (
        SchedulingService()
        .appointment(actor=actor, appointment_id=as_uuid(appointment_id, field="appointment_id"))
        .appointment
    )


def _room(actor: Any, appointment_id: object, *, write: bool = False, lock: bool = False) -> Room:
    """The room of an appointment the actor reads, in a teleconsultation the actor reads (or writes)."""
    telehealth = _telehealth(actor, write=write)
    appointment = _appointment(actor, appointment_id)
    rows = Room.objects.filter(telehealth=telehealth, appointment_id=appointment.sysid)
    row = (rows.select_for_update() if lock else rows).first()
    if row is None:
        raise NotFound()
    return row


def _is_professional(actor: Any, row: Room) -> bool:
    """Whether the actor is the professional of the room's schedule (only they moderate the room)."""
    from applications.med_scheduling.service_api import SchedulingService

    scheduling = SchedulingService()
    mine = scheduling.my_professional(actor=actor)
    if mine is None:
        return False
    try:
        schedule = scheduling.schedule(actor=actor, schedule_id=row.schedule_id)
    except NotFound:
        return False
    return schedule.professional_id == mine.sysid


def from_teleconsultation(
    actor: Any, *, patient_id: object, encounter_id: object = None, issued_at: datetime | None = None
) -> bool:
    """Whether the actor issues a patient's document in a teleconsultation of theirs (#216).

    The document is of the room's encounter, or is issued while the open room takes entries; in both
    cases by the professional of the room's schedule. Without the teleconsultation set up (or read),
    it is not.
    """
    try:
        telehealth = _telehealth(actor)
        patient = as_uuid(patient_id, field="patient_id")
    except (NotFound, Forbidden, InvalidInput):
        return False
    rows = Room.objects.filter(telehealth=telehealth, patient_id=patient)
    encounter = as_uuid(encounter_id, field="encounter_id") if encounter_id else None
    moment = issued_at or timezone.now()
    # A room takes entries from EARLY before its start to LATE after its end: its start is near the moment.
    candidates = list(rows.filter(starts_at__lte=moment + EARLY, starts_at__gte=moment - timedelta(days=1)))
    if encounter is not None:
        candidates += list(rows.filter(encounter_id=encounter))
    for row in candidates:
        opens, closes = window(row.starts_at, row.ends_at)
        of_room = encounter is not None and row.encounter_id == encounter
        during = row.status == Room.Status.OPEN and opens <= moment <= closes
        if (of_room or during) and _is_professional(actor, row):
            return True
    return False


def _open_now(row: Room, now: datetime) -> None:
    if row.status != Room.Status.OPEN:
        raise Conflict("closed")
    opens, closes = window(row.starts_at, row.ends_at)
    if now < opens:
        raise Conflict("not_open_yet")
    if now > closes:
        raise Conflict("ended")


def issue_patient_link(row: Room, *, actor: Any, expires_at: datetime | None = None) -> Any:
    """A new patient link of the room, until the end of its window; ``issue`` answers its address once.

    Revoking the previous one is the caller's: the clinic's new link replaces it, the portal's does not.
    """
    from skeleton.service_api.public_links import PublicLinkService

    links = PublicLinkService()
    _, closes = window(row.starts_at, row.ends_at)
    issued = links.issue(
        actor=actor,
        scope="patient",
        table_key=ROOM_TABLE,
        record_id=row.pk,
        expires_at=min(expires_at or closes, closes),
        max_uses=PATIENT_USES,
    )
    return issued


def revoke(link_id: UUID | None, *, actor: Any = None) -> None:
    from skeleton.service_api.public_links import PublicLinkService

    if link_id is None:
        return
    try:
        PublicLinkService().revoke(actor=actor, link_id=link_id)
    except NotFound:
        pass


def section_data(row: Room, platform: str, *, actor: Any) -> tuple[tuple[str, Any], ...]:
    """The teleconsultation's facts as the encounter keeps them (the section ``med_telehealth.teleconsultation``)."""
    from applications.med_patients.service_api import clinic_timezone

    zone = clinic_timezone(actor=actor).name

    def moment(value: datetime | None) -> str:
        from zoneinfo import ZoneInfo

        return value.astimezone(ZoneInfo(zone)).strftime("%d/%m/%Y %H:%M") if value else ""

    return (
        ("platform", platform),
        ("consent", row.consented_at is not None),
        ("consented_at", moment(row.consented_at)),
        ("term_version", row.term_version),
        ("professional_joined_at", moment(row.professional_joined_at)),
        ("patient_joined_at", moment(row.patient_joined_at)),
    )


def _records() -> Any:
    from applications.med_records.service_api import RecordsService

    return RecordsService()


def _prescriptions() -> Any:
    """The Prescrição app's service when it is active (service registry; this app never imports it)."""
    from skeleton.service_api.registry import service_registry
    from skeleton.system.applications import application_state

    try:
        if not application_state("med_prescription")["effective"]:
            return None
    except KeyError:
        return None
    found = next(
        (cls for cls in service_registry().get("io.medvita.prescription", ()) if hasattr(cls, "share_prescription")),
        None,
    )
    return found() if found is not None else None


def _patient_pdf(actor: Any, document_id: UUID) -> tuple[UUID, bool]:
    """The PDF of an issued document the patient gets: the newest signed one, else the newest one.

    Without an available PDF it is asked of Medvita Core and the send waits (``Conflict("pdf_pending")``).
    """
    from skeleton.service_api.documents import DocumentService

    records = _records()
    pdfs = records.document_pdfs(actor=actor, document_id=document_id)
    available = [pdf for pdf in pdfs if pdf.state == "available"]
    if not available:
        if not any(pdf.state == "pending" for pdf in pdfs):
            records.issue_document_pdf(
                actor=actor, document_id=document_id, idempotency_key=f"med_telehealth:{document_id}"
            )
        raise Conflict("pdf_pending")
    documents = DocumentService()
    for pdf in available:
        if documents.get(actor=actor, document_id=pdf.sysid).derived_from is not None:
            return pdf.sysid, True
    return available[0].sysid, False


def _clinic_date(moment: datetime, *, actor: Any) -> str:
    from zoneinfo import ZoneInfo

    from applications.med_patients.service_api import clinic_timezone

    return moment.astimezone(ZoneInfo(clinic_timezone(actor=actor).name)).strftime("%d/%m/%Y")


def link_text(first_name: str, url: str, when: str) -> str:
    """The notice with the patient's room link: the time and the link, nothing clinical."""
    greeting = gettext("Olá, %(name)s.") % {"name": first_name} if first_name else gettext("Olá.")
    return "\n\n".join(
        (
            greeting,
            gettext("A sua teleconsulta é %(when)s. Entre na sala por este link, a partir de 15 minutos antes:")
            % {"when": when},
            url,
            gettext("O link é seu: não o encaminhe. Use um lugar reservado e o navegador do celular ou do computador."),
        )
    )


def document_text(first_name: str, url: str, until: str) -> str:
    greeting = gettext("Olá, %(name)s.") % {"name": first_name} if first_name else gettext("Olá.")
    return "\n\n".join(
        (
            greeting,
            gettext("O documento da sua teleconsulta está disponível neste link até %(until)s:") % {"until": until},
            url,
            gettext("O link é seu: não o encaminhe."),
        )
    )


# ------------------------------------------------------------------------------------ service


class TelehealthService(ServiceAPI):
    """The teleconsultation: the rooms of the appointments seen by video, the consent, the record and the documents."""

    app_label = APP_LABEL

    # ---------------------------------------------------------------- setup

    @service_method(read_only=False, since="0.4.0")
    def setup(
        self,
        *,
        actor: Any,
        writer_group_ids: tuple[UUID, ...] = (),
        reader_group_ids: tuple[UUID, ...] = (),
        idempotency_key: str,
    ) -> TelehealthInfo:
        """Create the organization's teleconsultation and give it to the groups chosen.

        Who writes it sends the patient's link again and the documents after the call; who reads it
        sees the rooms. Only the professional of the appointment's schedule enters as the one who
        moderates the room.
        Autorização: a capacidade ``access.manage`` e ``create`` na tabela da teleconsulta.
        Erros: Forbidden; InvalidInput para chave ou grupos inválidos; Conflict("already_set_up") se
        já existe uma teleconsulta criada com outra chave.
        Efeitos: cria a teleconsulta e concede leitura (e alteração aos que alteram). A mesma chave devolve a já criada.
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
        if not _manages(actor) or not has_table_permission(Telehealth, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-telehealth:{organization}:{idempotency_key}")
        existing = Telehealth.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up")
            return telehealth_info(actor, existing)
        row = Telehealth(
            sysid=sysid,
            organization_id=organization,
            owner_id=actor.pk,
            visibility="private",
            name=gettext("Telemedicina"),
        )
        row.save()
        access = AccessService()
        for group, actions in [(item, ("read", "update")) for item in writers] + [
            (item, ("read",)) for item in readers
        ]:
            for action in actions:
                access.grant_record_access(
                    actor=actor, table_key=TELEHEALTH_TABLE, record_id=row.pk, action=action, group_id=group
                )
        return telehealth_info(actor, row)

    @service_method(read_only=True, since="0.4.0")
    def telehealth(self, *, actor: Any) -> TelehealthInfo:
        """The organization's teleconsultation and whether the actor writes it.

        Autorização: leitura da teleconsulta.
        Erros: NotFound sem teleconsulta legível.
        Efeitos: nenhum.
        """
        return telehealth_info(actor, _telehealth(actor))

    @service_method(read_only=True, since="0.4.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has its teleconsultation (the setup step).

        Autorização: vínculo ativo do ator; não revela a teleconsulta.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        return Telehealth.objects.exists()

    @service_method(read_only=False, since="0.4.0")
    def set_link_sending(self, *, actor: Any, enabled: bool, expected_revision: int) -> TelehealthInfo:
        """Turn on or off the room link sent to the patient before the teleconsultation.

        Autorização: alteração na teleconsulta.
        Erros: NotFound; Forbidden; InvalidInput; Conflict("stale_revision").
        Efeitos: grava a escolha; os links já enviados seguem valendo.
        """
        row = Telehealth.objects.select_for_update().filter(pk=_telehealth(actor, write=True).pk).get()
        _check_revision(row, expected_revision)
        if not isinstance(enabled, bool):
            raise InvalidInput({"enabled": [gettext("Informe se o link é enviado.")]})
        if row.send_link != enabled:
            row.send_link = enabled
            row.save()
        return telehealth_info(actor, row)

    # ---------------------------------------------------------------- rooms

    @service_method(read_only=True, since="0.4.0")
    def rooms(self, *, actor: Any, start: datetime, end: datetime) -> tuple[RoomInfo, ...]:
        """The rooms of the appointments that start in ``[start, end)``, of the schedules the actor reads.

        Autorização: leitura da teleconsulta; só as agendas que o ator lê.
        Erros: NotFound sem teleconsulta legível; InvalidInput para período sem fuso, invertido ou acima de 31 dias.
        Efeitos: nenhum.
        """
        from applications.med_scheduling.service_api import SchedulingService

        telehealth = _telehealth(actor)
        if (
            not isinstance(start, datetime)
            or not isinstance(end, datetime)
            or start.tzinfo is None
            or end.tzinfo is None
            or not start < end <= start + timedelta(days=31)
        ):
            raise InvalidInput({"start": [gettext("Informe um período de até 31 dias, com fuso.")]})
        readable = {item.sysid for item in SchedulingService().schedules(actor=actor)}
        rows = Room.objects.filter(
            telehealth=telehealth, starts_at__gte=start, starts_at__lt=end, schedule_id__in=readable
        ).order_by("starts_at", "sysid")
        return tuple(room_info(row) for row in rows[:500])

    @service_method(read_only=True, since="0.4.0")
    def room(self, *, actor: Any, appointment_id: UUID) -> RoomInfo:
        """The room of an appointment.

        Autorização: leitura da teleconsulta e da consulta (pela agenda).
        Erros: NotFound sem teleconsulta, consulta legível ou sala (consulta presencial).
        Efeitos: nenhum.
        """
        return room_info(_room(actor, appointment_id))

    @service_method(read_only=True, since="0.4.0")
    def can_enter(self, *, actor: Any, appointment_id: UUID) -> bool:
        """Whether the actor enters the appointment's room now: its professional, inside the window.

        Autorização: leitura da teleconsulta e da consulta.
        Erros: nenhum: sem sala, sem leitura ou fora da janela, ``False``.
        Efeitos: nenhum.
        """
        try:
            row = _room(actor, appointment_id)
            _open_now(row, timezone.now())
        except (NotFound, Forbidden, Conflict):
            return False
        return _is_professional(actor, row)

    @service_method(read_only=True, since="0.6.0")
    def attends(self, *, actor: Any, appointment_id: UUID) -> bool:
        """Whether the actor is the professional of the appointment's schedule, whatever the hour (#230).

        Who attends enters the room, when it is open, and writes the encounter; everyone else only follows it.
        Autorização: leitura da teleconsulta e da consulta.
        Erros: nenhum: sem sala ou sem leitura, ``False``.
        Efeitos: nenhum.
        """
        try:
            row = _room(actor, appointment_id)
        except (NotFound, Forbidden):
            return False
        return _is_professional(actor, row)

    @service_method(read_only=False, since="0.4.0")
    def enter(self, *, actor: Any, appointment_id: UUID) -> IssuedRoomLink:
        """The professional's entry into the room: a link of a few minutes that signs the credential and redirects.

        The provider's credential is signed only by the link's handler, in ``system_context``, where
        the app's secret is read; the link takes only the professional, to this room.
        Autorização: leitura da teleconsulta e da consulta, e ser o profissional da agenda da consulta.
        Erros: NotFound; Forbidden para quem não é o profissional da agenda; Conflict("closed",
        "not_open_yet", "ended"); Conflict("link_unavailable") sem endereço público da organização.
        Efeitos: grava a entrada do profissional e emite o link de entrada (5 minutos).
        """
        from skeleton.service_api.public_links import PublicLinkService

        row = _room(actor, appointment_id, lock=True)
        if not _is_professional(actor, row):
            raise Forbidden(gettext("Só o profissional da agenda entra como responsável pela sala."))
        now = timezone.now()
        _open_now(row, now)
        issued = PublicLinkService().issue(
            actor=actor,
            scope="professional",
            table_key=ROOM_TABLE,
            record_id=row.pk,
            expires_at=now + timedelta(minutes=ENTRY_MINUTES),
            max_uses=3,
        )
        if not issued.url:
            raise Conflict("link_unavailable")
        if row.professional_joined_at is None:
            row.professional_joined_at = now
        row.professional_entries = min(row.professional_entries + 1, 32000)
        row.save()
        return IssuedRoomLink(issued.url, issued.expires_at)

    @service_method(read_only=False, since="0.4.0")
    def patient_link(self, *, actor: Any, appointment_id: UUID) -> IssuedRoomLink:
        """A new link of the patient to the room, for the clinic to deliver; the previous one stops at once.

        Autorização: alteração na teleconsulta e leitura da consulta.
        Erros: NotFound; Forbidden; Conflict("closed", "ended"); Conflict("link_unavailable").
        Efeitos: revoga o link anterior e emite o novo, até o fim da janela da sala; o endereço só existe nesta resposta.
        """
        row = _room(actor, appointment_id, write=True, lock=True)
        now = timezone.now()
        if row.status != Room.Status.OPEN:
            raise Conflict("closed")
        if now > window(row.starts_at, row.ends_at)[1]:
            raise Conflict("ended")
        issued = issue_patient_link(row, actor=actor)
        if not issued.url:
            revoke(issued.sysid, actor=actor)
            raise Conflict("link_unavailable")
        revoke(row.link_id, actor=actor)
        row.link_id = issued.sysid
        row.save()
        return IssuedRoomLink(issued.url, issued.expires_at)

    # ---------------------------------------------------------------- the record (#21)

    @service_method(read_only=False, since="0.4.0")
    def record(self, *, actor: Any, appointment_id: UUID) -> RoomInfo:
        """Write the teleconsultation in the actor's draft of the appointment, starting the draft if none.

        The section ``med_telehealth.teleconsultation`` says the platform, whether and when the
        patient accepted the term (and its version) and when each one entered; written again, it
        takes the facts of now. The professional signs it with the encounter.
        Autorização: ser o profissional da agenda da consulta e alteração no arquivo do prontuário.
        Erros: NotFound sem sala ou prontuário legível do paciente; Forbidden; Conflict("signed") ou
        Conflict("stale_revision") do prontuário.
        Efeitos: grava a seção no rascunho (criado pela consulta, se preciso) e o atendimento na sala.
        """
        from .backends import backend

        row = _room(actor, appointment_id, lock=True)
        if not _is_professional(actor, row):
            raise Forbidden(gettext("Só o profissional da agenda registra a teleconsulta."))
        records = _records()
        own = records.appointment_drafts(actor=actor, appointment_id=row.appointment_id).own_id
        if own is None:
            charts = records.charts_for_patient(actor=actor, patient_id=row.patient_id)
            if not charts:
                raise NotFound()
            own = records.start_encounter(
                actor=actor,
                chart_id=charts[0].sysid,
                appointment_id=row.appointment_id,
                idempotency_key=f"med_telehealth:{row.pk}:{actor.pk}",
            ).header.sysid
        encounter = records.encounter(actor=actor, encounter_id=own)
        position = next(
            (item.position for item in encounter.sections if item.section_type == SECTION_TYPE),
            0,
        )
        records.save_section(
            actor=actor,
            encounter_id=own,
            section_type=SECTION_TYPE,
            data=section_data(row, backend().label, actor=actor),
            position=position,
            expected_revision=encounter.header.revision,
        )
        row.encounter_id = own
        row.recorded_at = timezone.now()
        row.save()
        return room_info(row)

    # ---------------------------------------------------------------- documents (#22)

    @service_method(read_only=True, since="0.4.0")
    def documents(self, *, actor: Any, appointment_id: UUID) -> tuple[DocumentOption, ...]:
        """The patient's documents issued from the room's opening on, and whether each was sent.

        Autorização: leitura da teleconsulta, da consulta e do arquivo do prontuário.
        Erros: NotFound sem sala; sem prontuário legível, nenhum documento.
        Efeitos: nenhum.
        """
        row = _room(actor, appointment_id)
        records = _records()
        opens, _ = window(row.starts_at, row.ends_at)
        prescriptions = _prescriptions()
        sent = {
            item.document_id: item
            for item in SentDocument.objects.filter(room=row).order_by("created_at")
            if item.sent_at is not None
        }
        found: list[DocumentOption] = []
        for chart in records.charts_for_patient(actor=actor, patient_id=row.patient_id):
            for header in records.documents(actor=actor, chart_id=chart.sysid):
                if not header.issued or header.issued_at is None or header.issued_at < opens:
                    continue
                prescription = False
                if prescriptions is not None:
                    try:
                        prescriptions.prescription_for_document(actor=actor, document_id=header.sysid)
                        prescription = True
                    except (NotFound, Forbidden):
                        prescription = False
                delivery = sent.get(header.sysid)
                found.append(
                    DocumentOption(
                        header.sysid,
                        header.title,
                        header.kind,
                        header.issued_at,
                        prescription,
                        delivery.sent_at if delivery else None,
                        delivery.channel if delivery else "",
                    )
                )
        return tuple(sorted(found, key=lambda item: item.issued_at or opens))

    @service_method(read_only=False, since="0.4.0")
    def send_document(self, *, actor: Any, appointment_id: UUID, document_id: UUID) -> SentDocumentInfo:
        """Send to the patient a document issued in the teleconsultation (#22): its PDF, signed when it is.

        A prescription goes by the Prescrição app (``share_prescription``); another document goes by
        a link of this app to its PDF, for 30 days, with the notice of Medvita Core (``send_notice``,
        ``med_patients.contact``): only the first name, the link and its validity. Without a send, the
        link is answered once, for the clinic to deliver.
        Autorização: alteração na teleconsulta e leitura do arquivo do prontuário.
        Erros: NotFound para sala ou documento fora da teleconsulta; Forbidden; Conflict("pdf_pending")
        sem PDF disponível (é pedido ao Medvita Core); Conflict("link_unavailable").
        Efeitos: grava o envio, emite o link e pede o aviso; um novo envio revoga o link anterior.
        """
        from applications.med_patients.service_api import PatientService
        from skeleton.service_api.public_links import PublicLinkService

        row = _room(actor, appointment_id, write=True)
        document = as_uuid(document_id, field="document_id")
        option = next(
            (
                item
                for item in self.documents(actor=actor, appointment_id=row.appointment_id)
                if item.document_id == document
            ),
            None,
        )
        if option is None:
            raise NotFound()
        now = timezone.now()
        if option.prescription:
            prescriptions = _prescriptions()
            prescription = prescriptions.prescription_for_document(actor=actor, document_id=document)
            shared = prescriptions.share_prescription(actor=actor, prescription_id=prescription.header.sysid)
            delivery = SentDocument(
                organization_id=row.organization_id,
                room=row,
                document_id=document,
                expires_at=shared.expires_at,
                signed=shared.signed,
                sent_at=now if shared.sent else None,
                channel=shared.channel if shared.sent else "",
                sent_by=actor,
            )
            delivery.save()
            return SentDocumentInfo(
                delivery.pk,
                document,
                shared.sent,
                delivery.channel,
                shared.reason,
                shared.signed,
                "" if shared.sent else shared.url,
                shared.expires_at,
            )
        pdf_id, signed = _patient_pdf(actor, document)
        links = PublicLinkService()
        expires = now + timedelta(days=DOCUMENT_DAYS)
        delivery = SentDocument(
            organization_id=row.organization_id,
            room=row,
            document_id=document,
            expires_at=expires,
            signed=signed,
            sent_by=actor,
        )
        delivery.save()
        link = links.issue(
            actor=actor, scope="document", table_key=DOCUMENT_TABLE, record_id=delivery.pk, expires_at=expires
        )
        if not link.url:
            links.revoke(actor=actor, link_id=link.sysid)
            raise Conflict("link_unavailable")
        links.attach_document(actor=actor, link_id=link.sysid, document_id=pdf_id)
        for previous in SentDocument.objects.filter(room=row, document_id=document).exclude(pk=delivery.pk):
            revoke(previous.link_id, actor=actor)
        patients = PatientService()
        contact = patients.contact_for(actor=actor, patient_id=row.patient_id, purpose=CONTACT_PURPOSE)
        sent, reason = False, contact.reason
        if contact.allowed:
            try:
                result = patients.send_notice(
                    actor=actor,
                    patient_id=row.patient_id,
                    purpose=CONTACT_PURPOSE,
                    text=document_text(contact.first_name, link.url, _clinic_date(expires, actor=actor)),
                    idempotency_key=f"med_telehealth:document:{link.sysid}",
                )
            except Unavailable:
                reason = SEND_FAILED
            else:
                sent, reason = result.queued, result.reason
        delivery.link_id = link.sysid
        delivery.sent_at = now if sent else None
        delivery.channel = contact.channel if sent else ""
        delivery.save()
        return SentDocumentInfo(
            delivery.pk, document, sent, delivery.channel, reason, signed, "" if sent else link.url, expires
        )

    # ---------------------------------------------------------------- the portal (#133)

    @service_method(read_only=True, since="0.4.0", allow_external=True)
    def portal_rooms(self, *, actor: Any) -> tuple[PortalRoom, ...]:
        """The teleconsultations not ended of the patients the person acts for, with whether the room takes them now.

        A companion follows the agenda but never answers for the patient, whose term is accepted at the
        door of the room: their patients' rooms are not listed (#227).
        Autorização: só no portal, pelos pacientes por quem a pessoa age (escopo ``act``).
        Erros: Forbidden fora do portal.
        Efeitos: nenhum.
        """
        from applications.med_patients.service_api import PatientService
        from applications.med_scheduling.service_api import SchedulingService

        now = timezone.now()
        acting = {item.sysid for item in PatientService().portal_patients(actor=actor, scope="act")}
        if not acting:
            return ()
        appointments = {
            item.sysid: item
            for item in SchedulingService().portal_appointments(actor=actor)
            if item.patient_id in acting
            and item.modality == "telehealth"
            and item.status in ("scheduled", "confirmed", "arrived", "in_progress")
        }
        rows = Room.objects.filter(appointment_id__in=appointments, status=Room.Status.OPEN).order_by("starts_at")
        found = []
        for row in rows:
            opens, closes = window(row.starts_at, row.ends_at)
            if closes < now:
                continue
            item = appointments[row.appointment_id]
            found.append(
                PortalRoom(
                    row.appointment_id,
                    row.patient_id,
                    row.starts_at,
                    opens,
                    closes,
                    item.professional_name,
                    opens <= now,
                )
            )
        return tuple(found)

    @service_method(read_only=False, since="0.4.0", allow_external=True)
    def portal_enter(self, *, actor: Any, appointment_id: UUID) -> IssuedRoomLink:
        """The patient's entry from the portal: a short link to the room's page, where the term is accepted.

        Autorização: só no portal, por uma teleconsulta de um paciente da pessoa.
        Erros: Forbidden fora do portal; NotFound para consulta que não é da pessoa ou sem sala;
        Conflict("not_open_yet", "ended", "closed"); Conflict("link_unavailable").
        Efeitos: emite um link do paciente de 30 minutos; o link enviado antes segue valendo.
        """
        appointment = as_uuid(appointment_id, field="appointment_id")
        mine = next((item for item in self.portal_rooms(actor=actor) if item.appointment_id == appointment), None)
        if mine is None:
            raise NotFound()
        row = Room.objects.get(appointment_id=appointment)
        now = timezone.now()
        _open_now(row, now)
        # The person of the portal issues it (alaorneto/skeleton#1457); without an address, it dies in 30 minutes.
        issued = issue_patient_link(row, actor=actor, expires_at=now + timedelta(minutes=30))
        if not issued.url:
            raise Conflict("link_unavailable")
        return IssuedRoomLink(issued.url, issued.expires_at)
