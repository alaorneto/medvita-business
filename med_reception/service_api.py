"""ReceptionService: the call panel of the waiting room, the kiosk and the check-in before the appointment.

The contract of the suite: keyword-only methods with ``actor``, frozen DTOs, ``expected_revision``
on changes, ``idempotency_key`` on creations. The desk (``Desk``) holds the devices, the calls and
the check-ins. The appointment, the patient and the rooms are Medvita Core's, read through
``SchedulingService`` and ``PatientService`` with the actor; the arrival the patient tells is
registered by ``SchedulingService.check_in_by_patient`` in ``system_context``, from the core's
public link (``public.py``).

The panel never shows a name: a call keeps the arrival number of a walk-in session or the
initials of the name the clinic uses for the patient, masked here, never in a template.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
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
    as_uuid,
    request_memo,
    service_method,
)

from .models import Call, CheckIn, Desk, Device

APP_LABEL = "med_reception"
DESK_TABLE = "med_reception.desk"
DEVICE_TABLE = "med_reception.device"
CHECK_IN_TABLE = "med_reception.checkin"
# The appointments a call is made for: the patient arrived (or is being seen and is called again).
CALLABLE = frozenset({"arrived", "in_progress"})
# Words of a name that are not initials.
PARTICLES = frozenset({"da", "das", "de", "do", "dos", "e", "d'"})
PANEL_CALLS = 8
# A panel shows the calls of the last hours: a day of the clinic, whatever its zone.
PANEL_HOURS = 12


# ------------------------------------------------------------------------------------ DTOs


@dataclass(frozen=True, slots=True)
class DeskInfo:
    sysid: UUID
    name: str
    send_check_in_link: bool
    writable: bool
    manages: bool
    revision: int


@dataclass(frozen=True, slots=True)
class DeviceInfo:
    """A device without its link: the address exists only in ``IssuedDevice``, once."""

    sysid: UUID
    kind: str
    name: str
    room_id: UUID | None
    is_active: bool
    created_at: datetime
    revoked_at: datetime | None
    revision: int


@dataclass(frozen=True, slots=True)
class IssuedDevice:
    """The device just added and the address to open on it; ``url`` is empty when the same key comes again."""

    device: DeviceInfo
    url: str


@dataclass(frozen=True, slots=True)
class CallInfo:
    sysid: UUID
    appointment_id: UUID
    room_id: UUID | None
    room_name: str
    label: str
    called_at: datetime
    times: int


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
        return model.objects.none()


def _desk(actor: Any, *, write: bool = False) -> Desk:
    """The organization's desk: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    found = _queryset(Desk, actor, "update" if write else "read").first()
    if found is None and write and _queryset(Desk, actor).exists():
        raise Forbidden()
    if found is None:
        raise NotFound()
    return found


def _manages(actor: Any) -> bool:
    from skeleton.service_api.access import AccessService

    return "access.manage" in AccessService().capabilities(actor=actor)


def _managed_desk(actor: Any) -> Desk:
    """The desk, for who manages the organization's access: the devices open the clinic to a screen."""
    desk = _desk(actor)
    if not _manages(actor):
        raise Forbidden()
    return desk


def _text(value: object, field_name: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise InvalidInput({field_name: [gettext("Use de 1 a %(n)s caracteres.") % {"n": limit}]})
    return value.strip()


def initials(name: str) -> str:
    """``M. A. S.`` for "Maria Aparecida da Silva": the panel's label, never the name (at most four)."""
    parts = [part for part in name.split() if part.lower() not in PARTICLES and part[:1].isalpha()]
    return " ".join(f"{part[0].upper()}." for part in parts[:4]) or "—"


def panel_label(notice: Any) -> str:
    """How the panel will call the patient of an ``AppointmentNotice`` (system context of a public link).

    The initials, as ``call`` masks them; empty for an arrival-order session, whose number the
    notice does not carry: the page then says the call is by the arrival number.
    """
    from applications.med_patients.service_api import PatientService

    if notice.mode == "walk_in":
        return ""
    try:
        patient = PatientService().summary(actor=None, patient_id=notice.patient_id)
    except NotFound:
        return ""
    return initials(patient.display_name)[:24]


def desk_info(actor: Any, row: Desk) -> DeskInfo:
    writable = _queryset(Desk, actor, "update").filter(pk=row.pk).exists()
    return DeskInfo(row.pk, row.name, row.send_check_in_link, writable, _manages(actor), row.revision)


def device_info(row: Device) -> DeviceInfo:
    return DeviceInfo(
        row.pk, row.kind, row.name, row.room_id, row.is_active, row.created_at, row.revoked_at, row.revision
    )


def call_info(row: Call) -> CallInfo:
    return CallInfo(row.pk, row.appointment_id, row.room_id, row.room_name, row.label, row.called_at, row.times)


def today_bounds(zone_name: str) -> tuple[datetime, datetime]:
    """The start and the end of today on the clinic's clock."""
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    zone = ZoneInfo(zone_name)
    start = timezone.now().astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def clinic_zone(actor: Any) -> str:
    from applications.med_patients.service_api import clinic_timezone

    return clinic_timezone(actor=actor).name


def panel_calls(device: Device) -> tuple[CallInfo, ...]:
    """The calls of the last twelve hours a panel shows, the latest first (system context of the public link)."""
    from datetime import timedelta

    rows = Call.objects.filter(desk_id=device.desk_id, called_at__gte=timezone.now() - timedelta(hours=PANEL_HOURS))
    if device.room_id is not None:
        rows = rows.filter(room_id=device.room_id)
    return tuple(call_info(row) for row in rows.order_by("-called_at", "sysid")[:PANEL_CALLS])


SCOPES = {Device.Kind.PANEL: "panel", Device.Kind.KIOSK: "kiosk", Device.Kind.DESK_QR: "desk_qr"}


# ------------------------------------------------------------------------------------ service


class ReceptionService(ServiceAPI):
    """The reception: the devices of the waiting room, the calls to the panel and the check-ins."""

    app_label = APP_LABEL
    # Optional integration found by the Mensagens app in the service registry (#123).
    link_messages = (
        (
            "med_reception.check_in",
            "Check-in da consulta",
            "Chegou à clínica? Avise pelo link e aguarde ser chamado: {link}",
            "med_patients.contact",
        ),
    )

    # ---------------------------------------------------------------- desk

    @service_method(read_only=False, since="0.4.0")
    def setup(
        self,
        *,
        actor: Any,
        writer_group_ids: tuple[UUID, ...] = (),
        reader_group_ids: tuple[UUID, ...] = (),
        idempotency_key: str,
    ) -> DeskInfo:
        """Create the organization's desk and give it to the groups chosen.

        Who writes the desk calls the patients to the panel; who reads it sees the calls.
        Autorização: a capacidade ``access.manage`` e ``create`` na tabela da recepção.
        Erros: Forbidden; InvalidInput para chave ou grupos inválidos; Conflict("already_set_up") se
        já existe uma recepção criada com outra chave.
        Efeitos: cria a recepção e concede leitura (e alteração aos que alteram). A mesma chave devolve a já criada.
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
        if not _manages(actor) or not has_table_permission(Desk, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-reception:desk:{organization}:{idempotency_key}")
        existing = Desk.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up")
            return desk_info(actor, existing)
        desk = Desk(
            sysid=sysid, organization_id=organization, owner_id=actor.pk, visibility="private", name=gettext("Recepção")
        )
        desk.save()
        for group, actions in [(item, ("read", "update")) for item in writers] + [
            (item, ("read",)) for item in readers
        ]:
            for action in actions:
                access.grant_record_access(
                    actor=actor, table_key=DESK_TABLE, record_id=desk.pk, action=action, group_id=group
                )
        return desk_info(actor, desk)

    @service_method(read_only=True, since="0.4.0")
    def desk(self, *, actor: Any) -> DeskInfo:
        """The organization's desk, whether the actor calls patients and whether the actor manages its devices.

        Autorização: leitura da recepção.
        Erros: NotFound sem recepção legível.
        Efeitos: nenhum.
        """
        return desk_info(actor, _desk(actor))

    @service_method(read_only=True, since="0.6.0")
    def follows(self, *, actor: Any) -> bool:
        """Whether the actor reads the desk: who sees "Painel de chamadas" among the tabs of the agenda.

        Autorização: vínculo ativo do ator; só diz se a recepção é legível para ele.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        return request_memo("med_reception.follows", actor.pk, lambda: _queryset(Desk, actor).exists())

    @service_method(read_only=True, since="0.4.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has its desk (the setup step).

        Autorização: vínculo ativo do ator; não revela a recepção.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        return Desk.objects.exists()

    @service_method(read_only=False, since="0.4.0")
    def set_link_sending(self, *, actor: Any, enabled: bool, expected_revision: int) -> DeskInfo:
        """Turn on or off the check-in link sent by the Mensagens app before the appointment (#123).

        Autorização: leitura da recepção e a capacidade ``access.manage``.
        Erros: NotFound; Forbidden; InvalidInput; Conflict("stale_revision").
        Efeitos: grava a escolha; os links já enviados continuam valendo.
        """
        if type(enabled) is not bool:
            raise InvalidInput({"enabled": [gettext("Informe se o link é enviado.")]})
        desk = Desk.objects.select_for_update().get(pk=_managed_desk(actor).pk)
        _check_revision(desk, expected_revision)
        if desk.send_check_in_link != enabled:
            desk.send_check_in_link = enabled
            desk.save()
        return desk_info(actor, desk)

    # ---------------------------------------------------------------- devices (#121, #124)

    @service_method(read_only=True, since="0.4.0")
    def devices(self, *, actor: Any) -> tuple[DeviceInfo, ...]:
        """The panels, kiosks and QR codes of the reception, the revoked ones included.

        Autorização: leitura da recepção e a capacidade ``access.manage``.
        Erros: NotFound; Forbidden.
        Efeitos: nenhum.
        """
        desk = _managed_desk(actor)
        return tuple(device_info(row) for row in Device.objects.filter(desk=desk))

    @service_method(read_only=False, since="0.4.0")
    def add_device(
        self, *, actor: Any, kind: str, name: str, room_id: UUID | None = None, idempotency_key: str
    ) -> IssuedDevice:
        """Add a panel (of one room or of all), a kiosk or the reception's QR code, with its permanent link.

        The address goes in the answer only, once: it opens on the TV, on the kiosk or is printed as
        the QR code. Lost, the device is revoked and another one is added.
        Autorização: leitura da recepção, a capacidade ``access.manage`` e, para um painel de uma sala,
        a leitura das salas do consultório.
        Erros: NotFound para sala inexistente; Forbidden; InvalidInput para tipo, nome ou chave inválidos,
        ou sala fora de um painel.
        Efeitos: grava o dispositivo e emite o link permanente do núcleo. A mesma chave devolve o mesmo
        dispositivo, sem endereço.
        """
        from skeleton.service_api.public_links import PublicLinkService
        from skeleton.tenancy.context import current_context

        desk = _managed_desk(actor)
        _key(idempotency_key)
        if kind not in Device.Kind.values:
            raise InvalidInput({"kind": [gettext("Escolha o tipo do dispositivo.")]})
        name = _text(name, "name", 80)
        room = None
        if room_id is not None:
            if kind != Device.Kind.PANEL:
                raise InvalidInput({"room_id": [gettext("Só o painel mostra uma sala.")]})
            room = as_uuid(room_id, field="room_id")
            if room not in {row.sysid for row in _rooms(actor)}:
                raise NotFound()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-reception:device:{organization}:{actor.pk}:{idempotency_key}")
        existing = Device.objects.filter(pk=sysid).first()
        if existing is not None:
            return IssuedDevice(device_info(existing), "")
        row = Device(sysid=sysid, organization_id=organization, desk=desk, kind=kind, name=name, room_id=room)
        row.save()
        issued = PublicLinkService().issue(
            actor=actor, scope=SCOPES[Device.Kind(kind)], table_key=DEVICE_TABLE, record_id=row.pk, expires_at=None
        )
        row.link_id = issued.sysid
        row.save()
        return IssuedDevice(device_info(row), issued.url)

    @service_method(read_only=False, since="0.4.0")
    def revoke_device(self, *, actor: Any, device_id: UUID, expected_revision: int) -> DeviceInfo:
        """Revoke a device: its link stops at the next refresh or attempt; a revoked device stays so.

        Autorização: leitura da recepção e a capacidade ``access.manage``.
        Erros: NotFound; Forbidden; InvalidInput; Conflict("stale_revision").
        Efeitos: revoga o link do núcleo e grava a revogação.
        """
        from skeleton.service_api.public_links import PublicLinkService

        desk = _managed_desk(actor)
        row = Device.objects.select_for_update().filter(pk=as_uuid(device_id, field="device_id"), desk=desk).first()
        if row is None:
            raise NotFound()
        _check_revision(row, expected_revision)
        if not row.is_active:
            return device_info(row)
        if row.link_id is not None:
            PublicLinkService().revoke(actor=actor, link_id=row.link_id)
        row.is_active = False
        row.revoked_at = timezone.now()
        row.save()
        return device_info(row)

    # ---------------------------------------------------------------- calls (#122)

    @service_method(read_only=False, since="0.4.0")
    def call(self, *, actor: Any, appointment_id: UUID) -> CallInfo:
        """Call the patient of an appointment to the panel; calling again repeats the call on the panel.

        The panel shows the arrival number of a walk-in session or the initials of the name the
        clinic uses, and the room of the appointment (or of its schedule; without one, the schedule).
        Autorização: alteração na recepção e leitura da consulta e do paciente.
        Erros: NotFound para consulta ilegível; Forbidden sem alteração na recepção;
        Conflict("not_arrived") para consulta sem chegada registrada.
        Efeitos: grava a chamada (ou a hora e a contagem da nova chamada).
        """
        from applications.med_patients.service_api import PatientService
        from applications.med_scheduling.service_api import SchedulingService

        desk = _desk(actor, write=True)
        scheduling = SchedulingService()
        appointment = scheduling.appointment(
            actor=actor, appointment_id=as_uuid(appointment_id, field="appointment_id")
        ).appointment
        if appointment.status not in CALLABLE:
            raise Conflict("not_arrived", gettext("Só se chama quem já chegou."))
        now = timezone.now()
        row = Call.objects.select_for_update().filter(appointment_id=appointment.sysid).first()
        if row is not None:
            row.times += 1
            row.called_at = now
            row.called_by = actor
            row.save()
            return call_info(row)
        schedule = scheduling.schedule(actor=actor, schedule_id=appointment.schedule_id)
        room_id = appointment.room_id or schedule.room_id
        rooms = {room.sysid: room.name for room in _rooms(actor)}
        room_name = rooms.get(room_id) if room_id else None
        if appointment.mode == "walk_in" and appointment.arrival_number:
            label = gettext("Nº %(number)s") % {"number": appointment.arrival_number}
        else:
            header = PatientService().header(actor=actor, patient_id=appointment.patient_id)
            label = initials(header.display_name or header.full_name)
        row = Call(
            organization_id=desk.organization_id,
            desk=desk,
            appointment_id=appointment.sysid,
            room_id=room_id if room_name else None,
            room_name=(room_name or schedule.name)[:120],
            label=label[:24],
            called_at=now,
            called_by=actor,
        )
        row.save()
        return call_info(row)

    @service_method(read_only=True, since="0.4.0")
    def calls(self, *, actor: Any, room_id: UUID | None = None) -> tuple[CallInfo, ...]:
        """Today's calls on the clinic's clock, the latest first (at most 200), of a room or of all.

        Autorização: leitura da recepção.
        Erros: NotFound; InvalidInput.
        Efeitos: nenhum.
        """
        desk = _desk(actor)
        start, end = today_bounds(clinic_zone(actor))
        rows = _queryset(Call, actor).filter(desk=desk, called_at__gte=start, called_at__lt=end)
        if room_id is not None:
            rows = rows.filter(room_id=as_uuid(room_id, field="room_id"))
        return tuple(call_info(row) for row in rows.order_by("-called_at", "sysid")[:200])

    @service_method(read_only=True, since="0.4.0")
    def appointment_call(self, *, actor: Any, appointment_id: UUID) -> CallInfo | None:
        """The call of an appointment, if it was called (the "Chamar" button says "Chamar de novo").

        Autorização: leitura da recepção.
        Erros: NotFound; InvalidInput.
        Efeitos: nenhum.
        """
        desk = _desk(actor)
        row = (
            _queryset(Call, actor)
            .filter(desk=desk, appointment_id=as_uuid(appointment_id, field="appointment_id"))
            .first()
        )
        return call_info(row) if row is not None else None

    # ---------------------------------------------------------------- check-ins (#123)

    @service_method(read_only=True, since="0.4.0")
    def check_ins(self, *, actor: Any) -> tuple[tuple[str, int], ...]:
        """How many of today's appointments told the arrival by each way (``link``, ``kiosk``, ``desk_qr``).

        Autorização: leitura da recepção.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        from django.db.models import Count

        desk = _desk(actor)
        start, end = today_bounds(clinic_zone(actor))
        rows = (
            _queryset(CheckIn, actor)
            .filter(desk=desk, arrived_at__gte=start, arrived_at__lt=end)
            .values("via")
            .annotate(total=Count("sysid"))
        )
        found = {row["via"]: row["total"] for row in rows}
        return tuple((via, found.get(via, 0)) for via in CheckIn.Via.values)


def _rooms(actor: Any) -> tuple[Any, ...]:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        return SchedulingService().rooms(actor=actor)
    except (NotFound, Forbidden):
        return ()
