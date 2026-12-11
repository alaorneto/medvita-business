"""Service API of the Messages app: the message center and the messages to patients.

Authorization (``docs/spec.md``): the center is the container (``read``/``update``). The history of a
patient also asks for the read of the patient's registry (``PatientService.header``). Queuing a
message is a task of the system (a job or an event consumer, ``actor=None`` in ``system_context``):
a person is refused, even the administrator.

Each message is decided by Medvita Core (``PatientService.contact_for`` with the contact purpose):
without a live consent, or without a contact for the preferred channel, the message is recorded as
"não enviada" with the reason as a code and nothing goes out. No phone, e-mail, name or text is kept
in the app, nor goes to an event, a log, an error, a URL or a file name.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from django.db import IntegrityError, transaction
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
from .models import Message, MessageCenter

APP_LABEL = "med_messages"
CENTER_TABLE = "med_messages.messagecenter"
HISTORY_LIMIT = 100
_KEY = re.compile(r"^[A-Za-z0-9:._-]{1,200}$")

__all__ = ["CenterInfo", "MessageInfo", "MessagesService"]


# --------------------------------------------------------------------------------------- DTOs


@dataclass(frozen=True, slots=True)
class CenterInfo:
    sysid: UUID
    name: str
    writable: bool
    revision: int


@dataclass(frozen=True, slots=True)
class MessageInfo:
    """A message as the patient's history shows it: no contact, no text."""

    sysid: UUID
    patient_id: UUID
    kind: str
    purpose: str
    channel: str
    status: str
    reason: str
    subject_id: UUID | None
    created_at: datetime
    revision: int


def message_info(row: Message) -> MessageInfo:
    return MessageInfo(
        row.pk,
        row.patient_id,
        row.kind,
        row.purpose,
        row.channel,
        row.status,
        row.reason,
        row.subject_id,
        as_utc(row.created_at),
        row.revision,
    )


# ------------------------------------------------------------------------------------ helpers


def _key(value: object) -> str:
    if not isinstance(value, str) or not _KEY.match(value):
        raise InvalidInput({"idempotency_key": [gettext("Use uma chave de 1 a 200 letras, números ou :._-.")]})
    return value


def _center(actor: Any, *, write: bool = False) -> MessageCenter:
    """The organization's center: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        found = authorized_queryset(MessageCenter, user=actor, action="update" if write else "read").first()
        if found is None and write and authorized_queryset(MessageCenter, user=actor, action="read").exists():
            raise Forbidden()
    except PermissionDenied:
        # Without the table permission (a profile the manifest does not reach), the center does not exist.
        raise NotFound() from None
    if found is None:
        raise NotFound()
    return found


def _system_only(actor: Any) -> None:
    """Queuing and rechecking are tasks of the system: a person is refused, even the administrator."""
    if actor is not None:
        raise Forbidden()


def _contact(patient_id: UUID) -> Any:
    from applications.med_patients.service_api import PatientService

    return PatientService().contact_for(actor=None, patient_id=patient_id, purpose=services.CONTACT_PURPOSE)


# ------------------------------------------------------------------------------------ service


class MessagesService(ServiceAPI):
    """Messages to patients, decided by the channel and the contact consent of Medvita Core."""

    app_label = APP_LABEL

    # ---------------------------------------------------------------- center

    @service_method(read_only=False, since="0.1.0")
    def setup(self, *, actor: Any, reader_group_ids: tuple[UUID, ...] = (), idempotency_key: str) -> CenterInfo:
        """Create the organization's message center and let groups read it.

        Autorização: a capacidade ``access.manage`` e ``create`` na tabela da central.
        Erros: Forbidden; InvalidInput para chave ou grupos inválidos; Conflict("already_set_up") se
        já existe uma central criada com outra chave.
        Efeitos: cria a central e concede leitura aos grupos. A mesma chave devolve a já criada.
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
        if not has_table_permission(MessageCenter, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-messages:center:{organization}:{idempotency_key}")
        existing = MessageCenter.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up")
            return CenterInfo(existing.pk, existing.name, True, existing.revision)
        center = MessageCenter(
            sysid=sysid,
            organization_id=organization,
            owner_id=actor.pk,
            visibility="private",
            name=gettext("Mensagens"),
        )
        center.save()
        for group in groups:
            access.grant_record_access(
                actor=actor, table_key=CENTER_TABLE, record_id=center.pk, action="read", group_id=group
            )
        return CenterInfo(center.pk, center.name, True, center.revision)

    @service_method(read_only=True, since="0.1.0")
    def center(self, *, actor: Any) -> CenterInfo:
        """The organization's center, and whether the actor writes it.

        Autorização: leitura da central.
        Erros: NotFound sem central legível (inclusive antes do ``setup``).
        Efeitos: nenhum.
        """
        from skeleton.access.policies import authorized_queryset

        center = _center(actor)
        writable = authorized_queryset(MessageCenter, user=actor, action="update").filter(pk=center.pk).exists()
        return CenterInfo(center.pk, center.name, writable, center.revision)

    @service_method(read_only=True, since="0.1.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has the center, for the clinic setup assistant.

        Autorização: nenhuma além do contexto (só diz se existe).
        Erros: nenhum além do contrato.
        Efeitos: nenhum.
        """
        return MessageCenter.objects.exists()

    # ---------------------------------------------------------------- messages

    @service_method(read_only=False, since="0.1.0", allow_system=True)
    def queue(
        self,
        *,
        actor: Any,
        patient_id: UUID,
        kind: str,
        idempotency_key: str,
        subject_id: UUID | None = None,
    ) -> MessageInfo:
        """Record a message to a patient, queued only when Medvita Core lets it reach the patient (#87).

        The channel and the consent are Medvita Core's (``contact_for`` with ``med_patients.contact``):
        without a live consent, or without a contact for the preferred channel, the message is
        recorded as "não enviada" (``blocked``) with the reason as a code, and nothing goes out.
        Autorização: só ``actor=None`` em ``system_context`` (um job ou consumidor); uma pessoa é
        recusada.
        Erros: Forbidden para uma pessoa; NotFound para paciente inexistente ou de outra
        organização; InvalidInput para tipo de mensagem desconhecido ou chave inválida;
        Conflict("not_set_up") sem a central da organização.
        Efeitos: grava a mensagem. A mesma chave devolve a já gravada, sem decidir de novo.
        """
        _system_only(actor)
        _key(idempotency_key)
        if not isinstance(kind, str) or kind not in services.KINDS:
            raise InvalidInput({"kind": [gettext("Tipo de mensagem desconhecido.")]})
        patient = as_uuid(patient_id, field="patient_id")
        subject = as_uuid(subject_id, field="subject_id") if subject_id is not None else None
        existing = Message.objects.filter(idempotency_key=idempotency_key).first()
        if existing is not None:
            return message_info(existing)
        center = MessageCenter.objects.order_by("created_at").first()
        if center is None:
            raise Conflict("not_set_up")
        status, channel, reason = services.decision(_contact(patient))
        row = Message(
            organization_id=center.organization_id,
            center=center,
            patient_id=patient,
            kind=kind,
            purpose=services.CONTACT_PURPOSE,
            channel=channel,
            status=status,
            reason=reason,
            subject_id=subject,
            idempotency_key=idempotency_key,
        )
        try:
            with transaction.atomic():
                row.save()
        except IntegrityError:
            # The same key queued at the same time: the first one wins and is returned.
            return message_info(Message.objects.get(idempotency_key=idempotency_key))
        return message_info(row)

    @service_method(read_only=False, since="0.1.0", allow_system=True)
    def recheck(self, *, actor: Any, message_id: UUID) -> MessageInfo:
        """Decide a queued message again, right before it is sent: a revoked consent blocks it.

        Autorização: só ``actor=None`` em ``system_context``; uma pessoa é recusada.
        Erros: Forbidden para uma pessoa; NotFound para mensagem inexistente ou de outra organização.
        Efeitos: uma mensagem na fila que o paciente não pode mais receber passa a "não enviada",
        com o motivo; com outro canal preferido, a mensagem segue pelo canal novo. As demais não mudam.
        """
        _system_only(actor)
        with transaction.atomic():
            row = Message.objects.select_for_update().filter(pk=as_uuid(message_id, field="message_id")).first()
            if row is None:
                raise NotFound()
            if row.status == Message.Status.QUEUED:
                services.recheck(row, _contact(row.patient_id))
        return message_info(row)

    @service_method(read_only=True, since="0.1.0")
    def patient_messages(self, *, actor: Any, patient_id: UUID) -> tuple[MessageInfo, ...]:
        """The latest messages to a patient, newest first, for the patient's "Mensagens" tab.

        Autorização: leitura da central e do cadastro do paciente.
        Erros: NotFound sem central legível ou para paciente ilegível.
        Efeitos: nenhum.
        """
        from applications.med_patients.service_api import PatientService
        from skeleton.access.policies import authorized_queryset

        center = _center(actor)
        patient = as_uuid(patient_id, field="patient_id")
        try:
            PatientService().header(actor=actor, patient_id=patient)
        except Forbidden:
            raise NotFound() from None
        rows = authorized_queryset(Message, user=actor, action="read").filter(center=center, patient_id=patient)
        return tuple(message_info(row) for row in rows.order_by("-created_at", "sysid")[:HISTORY_LIMIT])
