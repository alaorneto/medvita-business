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
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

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
from .models import (
    Campaign,
    Conversation,
    ConversationForward,
    ConversationMessage,
    Inbox,
    Message,
    MessageCenter,
    MessageTemplate,
    QuickReply,
    ReminderRule,
    SurveyResponse,
    SurveyRule,
)

APP_LABEL = "med_messages"
CENTER_TABLE = "med_messages.messagecenter"
HISTORY_LIMIT = 100
# Rows of a list of the agenda asked at once: what Medvita Core's ``row_marks`` asks for.
MAX_ROWS = 200
_KEY = re.compile(r"^[A-Za-z0-9:._-]{1,200}$")

__all__ = [
    "LinkMessage",
    "register_link_message",
    "kind_label",
    "CampaignInfo",
    "CenterInfo",
    "ConversationForwardInfo",
    "ConversationInfo",
    "ConversationMessageInfo",
    "ForwardTarget",
    "InboxInfo",
    "InboxService",
    "QuickReplyInfo",
    "MessageInfo",
    "MessageState",
    "MessagesService",
    "ReminderRuleInfo",
    "SurveyReportRow",
    "UsageRow",
    "SurveyRuleInfo",
    "TemplateInfo",
]


# --------------------------------------------------------------------------------------- DTOs


@dataclass(frozen=True, slots=True)
class CenterInfo:
    sysid: UUID
    name: str
    writable: bool
    revision: int
    whatsapp_phone_number_id: str = ""
    whatsapp_business_account_id: str = ""
    # What the last check found of the token (#228): "" not looked yet, "stored" or "missing".
    whatsapp_token_state: str = ""


@dataclass(frozen=True, slots=True)
class TemplateInfo:
    sysid: UUID
    kind: str
    name: str
    body: str
    whatsapp_template: str
    revision: int


@dataclass(frozen=True, slots=True)
class ReminderRuleInfo:
    sysid: UUID
    schedule_id: UUID
    hours_before: int
    template_id: UUID
    is_active: bool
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
    send_at: datetime | None = None
    sent_at: datetime | None = None
    answer: str = ""
    answered_at: datetime | None = None
    delivered_at: datetime | None = None
    read_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class MessageState:
    """What happened to the message about one row of a list of the agenda (#228): no patient, contact or text.

    ``row_id`` is the appointment or the waitlist entry; ``at`` is when the message went, None before.
    """

    row_id: UUID
    status: str
    reason: str = ""
    answer: str = ""
    at: datetime | None = None


@dataclass(frozen=True, slots=True)
class SurveyRuleInfo:
    sysid: UUID
    schedule_id: UUID
    hours_after: int
    template_id: UUID
    is_active: bool
    revision: int


@dataclass(frozen=True, slots=True)
class SurveyReportRow:
    """The surveys of one professional in a period (#91): the NPS, the average and the comments, without the patient."""

    professional_name: str
    answers: int
    promoters: int
    passives: int
    detractors: int
    nps: int
    average: Decimal
    comments: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class UsageRow:
    """The messages of one channel and category that went in a month (#92), and the estimated cost.

    ``sent`` is every message the provider accepted in the month; ``delivered`` the ones it
    delivered (read included) and ``read`` the ones read; ``failed`` the ones it accepted and could
    not deliver. ``estimated_cost`` is Meta's list price times the delivered WhatsApp messages (Meta
    charges what it delivers), in reais; ``None`` for a channel the clinic does not pay per message.
    """

    channel: str
    category: str
    sent: int
    delivered: int
    read: int
    failed: int
    estimated_cost: Decimal | None


@dataclass(frozen=True, slots=True)
class CampaignInfo:
    """A campaign (#129) and how its messages stand: ``messages`` by situation, never a patient."""

    sysid: UUID
    name: str
    segment: str
    inactive_months: int | None
    template_id: UUID
    send_at: datetime
    status: str
    revision: int
    messages: tuple[tuple[str, int], ...] = ()


def campaign_info(row: Campaign, counts: dict[str, int] | None = None) -> CampaignInfo:
    return CampaignInfo(
        row.pk,
        row.name,
        row.segment,
        row.inactive_months,
        row.template_id,
        row.send_at,
        row.status,
        row.revision,
        tuple(sorted((counts or {}).items())),
    )


def survey_rule_info(row: SurveyRule) -> SurveyRuleInfo:
    return SurveyRuleInfo(row.pk, row.schedule_id, row.hours_after, row.template_id, row.is_active, row.revision)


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
        as_utc(row.send_at) if row.send_at else None,
        as_utc(row.sent_at) if row.sent_at else None,
        row.answer,
        as_utc(row.answered_at) if row.answered_at else None,
        as_utc(row.delivered_at) if row.delivered_at else None,
        as_utc(row.read_at) if row.read_at else None,
    )


def _enqueue_check(actor: Any) -> None:
    from skeleton.service_api.jobs import JobService

    from .deliveries import CHECK_JOB

    JobService().enqueue(
        actor=actor,
        job_type=CHECK_JOB,
        idempotency_key=f"check-whatsapp:{uuid.uuid4().hex}",
    )


def center_info(center: MessageCenter, writable: bool) -> CenterInfo:
    return CenterInfo(
        center.pk,
        center.name,
        writable,
        center.revision,
        center.whatsapp_phone_number_id,
        center.whatsapp_business_account_id,
        center.whatsapp_token_state,
    )


def template_info(row: MessageTemplate) -> TemplateInfo:
    return TemplateInfo(row.pk, row.kind, row.name, row.body, row.whatsapp_template, row.revision)


def rule_info(row: ReminderRule) -> ReminderRuleInfo:
    return ReminderRuleInfo(row.pk, row.schedule_id, row.hours_before, row.template_id, row.is_active, row.revision)


# ------------------------------------------------------------------------------------ helpers


@dataclass(frozen=True, slots=True)
class LinkMessage:
    """A kind of message with a link (or, with ``placeholder="codigo"``, a one-time code) of another app.

    The app declares it in ``link_messages`` of its service (a tuple of these fields, in order). A
    kind with a code (#191) goes only by ``send_access``, to the number the app gives.
    """

    code: str
    label: str
    default_template: str
    purpose: str
    placeholder: str = "link"


_LINKS: dict[str, LinkMessage] = {}


def _link_owner():
    """Use the first application outside the service dispatcher, never a caller-supplied label."""
    import inspect

    from django.apps import apps

    frame = inspect.currentframe()
    try:
        while frame:
            module = frame.f_globals.get("__name__", "")
            if module != __name__ and not module.startswith(("skeleton.service_api.", "contextlib", "functools")):
                config = apps.get_containing_app_config(module)
                return config.label if config else None
            frame = frame.f_back
    finally:
        del frame
    return None


def register_link_message(message: LinkMessage) -> LinkMessage:
    """Register the caller's own kind at application startup."""
    return _register(message, _link_owner())


def _register(message, caller):
    if (
        not isinstance(message, LinkMessage)
        or not re.fullmatch(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*", message.code)
        or len(message.code) > 60
    ):
        raise ValueError("Invalid link message code")
    owner = message.code.split(".")[0]
    if owner != caller or owner == APP_LABEL:
        raise ValueError("Foreign link message")
    if message.code in _LINKS and _LINKS[message.code] != message:
        raise ValueError("Duplicate link message")
    if (
        not message.label.strip()
        or len(message.label) > 120
        or not re.fullmatch(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*", message.purpose)
        or len(message.purpose) > 80
    ):
        raise ValueError("Invalid link message")
    markers = services.template_fields(message.default_template)
    if message.placeholder not in ("link", "codigo"):
        raise ValueError("Invalid link placeholder")
    if (
        len(message.default_template) > 1000
        or message.placeholder not in markers
        or "descadastro" in markers
        or services.kind_error(message.code, markers)
        or (message.placeholder == "codigo" and set(markers) != {"codigo"})
    ):
        raise ValueError("Invalid link template")
    _LINKS[message.code] = message
    return message


def _link_template(center, kind):
    message = _LINKS[kind]
    return MessageTemplate(
        sysid=uuid.uuid5(center.pk, kind),
        organization_id=center.organization_id,
        center=center,
        kind=kind,
        name=message.label,
        body=message.default_template,
        whatsapp_template=kind.replace(".", "_"),
    )


def _active_links():
    from django.apps import apps

    from skeleton.service_api.registry import service_registry
    from skeleton.system.applications import application_state

    for providers in service_registry().values():
        for provider in providers:
            for spec in getattr(provider, "link_messages", ()):
                config = apps.get_containing_app_config(provider.__module__)
                if config and config.label == provider.app_label:
                    _register(LinkMessage(*spec), config.label)
    return {kind for kind in _LINKS if application_state(kind.split(".")[0])["effective"]}


def kind_label(kind: str) -> str:
    if kind in services.KINDS:
        return str(services.KINDS[kind])
    if kind not in _LINKS:
        _active_links()
    return _LINKS[kind].label if kind in _LINKS else gettext("Mensagem com link")


def _key(value: object) -> str:
    if not isinstance(value, str) or not _KEY.match(value):
        raise InvalidInput({"idempotency_key": [gettext("Use uma chave de 1 a 200 letras, números ou :._-.")]})
    return value


def _center(actor: Any, *, write: bool = False) -> MessageCenter:
    """The organization's center: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        found = authorized_queryset(MessageCenter, user=actor, action="read").first()
    except PermissionDenied:
        # Without the table permission (a profile the manifest does not reach), the center does not exist.
        raise NotFound() from None
    if found is None:
        raise NotFound()
    if not write:
        return found
    try:
        writable = authorized_queryset(MessageCenter, user=actor, action="update").filter(pk=found.pk).first()
    except PermissionDenied:
        writable = None
    if writable is None:
        raise Forbidden()
    return writable


_META_ID = re.compile(r"^[0-9]{5,30}$")
_WHATSAPP_TEMPLATE = re.compile(r"^[a-z0-9_]{1,120}$")


def _revision(row: Any, expected: object) -> None:
    if type(expected) is not int or expected != row.revision:
        raise Conflict("stale_revision")


def _fill_template(row: MessageTemplate, *, name: object, body: object, whatsapp_template: object) -> None:
    errors: dict[str, list[str]] = {}
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        errors["name"] = [gettext("Informe um nome de até 120 caracteres.")]
    if not isinstance(body, str) or len(body) > 1000:
        errors["body"] = [gettext("Escreva um texto de até 1000 caracteres.")]
    else:
        try:
            fields = services.template_fields(body)
        except ValueError as error:
            text = {
                "empty": gettext("Escreva o texto da mensagem."),
                "unbalanced": gettext("Feche cada marcador com chaves, como {data}."),
            }.get(
                str(error),
                gettext(
                    "Use só os marcadores {data}, {hora}, {local}, {profissional}, {telefone} e {link}; "
                    "numa campanha, {descadastro}; no aviso da clínica, {aviso}."
                ),
            )
            errors["body"] = [text]
        else:
            placeholder = _LINKS[row.kind].placeholder if row.kind in _LINKS else ""
            if placeholder == "link" and "link" not in fields:
                errors["body"] = [gettext("Inclua o marcador {link}.")]
            elif placeholder == "codigo" and set(fields) != {"codigo"}:
                errors["body"] = [gettext("Use só o marcador {codigo}: o código de acesso vai sozinho.")]
            elif placeholder != "codigo" and "codigo" in fields:
                errors["body"] = [gettext("O marcador {codigo} é só da mensagem do código de acesso.")]
            problem = services.kind_error(row.kind, fields)
            if problem:
                errors["body"] = [
                    {
                        "return_link": gettext("O aviso de retorno não tem link: use {telefone} para a recepção."),
                        "campaign_fields": gettext("A campanha não fala de consulta: use só {descadastro}."),
                        "unsubscribe_missing": gettext(
                            "Toda campanha leva {descadastro}, o link para não receber mais mensagens como esta."
                        ),
                        "unsubscribe_outside": gettext("{descadastro} é só das campanhas."),
                        "notice_fields": gettext(
                            "O aviso da clínica leva só {aviso}, o texto que o outro aplicativo pede."
                        ),
                        "notice_outside": gettext("{aviso} é só do aviso da clínica."),
                        "code_fields": gettext("O código de acesso vai sozinho: use só {codigo}."),
                    }[problem]
                ]
    if not isinstance(whatsapp_template, str) or not _WHATSAPP_TEMPLATE.match(whatsapp_template):
        errors["whatsapp_template"] = [gettext("Use letras minúsculas, números e sublinhado.")]
    if errors:
        raise InvalidInput(errors)
    row.name, row.body, row.whatsapp_template = name.strip(), body, whatsapp_template


def _save_unique(row: Any, conflict: str) -> None:
    """Save ``row``; the unique constraint that a concurrent save won (checked before) is ``conflict``."""
    try:
        with transaction.atomic():
            row.save()
    except IntegrityError:
        raise Conflict(conflict) from None


def _system_only(actor: Any) -> None:
    """Queuing and rechecking are tasks of the system: a person is refused, even the administrator."""
    if actor is not None:
        raise Forbidden()


def _clinic_zone(actor: Any) -> ZoneInfo:
    """The zone of the clinic's clock (Medvita Core), not the active one: outside a page it is UTC (#179)."""
    from applications.med_patients.service_api import clinic_timezone

    return ZoneInfo(clinic_timezone(actor=actor).name)


def _clinic_name(actor: Any) -> str:
    """The clinic's name as the manager reads it, for the campaign e-mail's subject; "" when unreadable."""
    from applications.med_scheduling.service_api import SchedulingService

    try:
        return SchedulingService().practice(actor=actor).name[:200]
    except (NotFound, Forbidden):
        return ""


def _contact(patient_id: UUID, purpose: str = services.CONTACT_PURPOSE) -> Any:
    from applications.med_patients.service_api import PatientService

    return PatientService().contact_for(actor=None, patient_id=patient_id, purpose=purpose)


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
            return center_info(existing, True)
        center = MessageCenter(
            sysid=sysid,
            organization_id=organization,
            owner_id=actor.pk,
            visibility="private",
            name=gettext("Mensagens"),
        )
        center.save()
        for kind, (name, body, whatsapp) in services.DEFAULT_TEMPLATES.items():
            MessageTemplate(
                organization_id=organization,
                center=center,
                kind=kind,
                name=str(name),
                body=str(body),
                whatsapp_template=whatsapp,
            ).save()
        for group in groups:
            access.grant_record_access(
                actor=actor, table_key=CENTER_TABLE, record_id=center.pk, action="read", group_id=group
            )
        return center_info(center, True)

    @service_method(read_only=True, since="0.1.0")
    def center(self, *, actor: Any) -> CenterInfo:
        """The organization's center, and whether the actor writes it.

        Autorização: leitura da central.
        Erros: NotFound sem central legível (inclusive antes do ``setup``).
        Efeitos: nenhum.
        """
        center = _center(actor)
        writable = _queryset(MessageCenter, actor, "update").filter(pk=center.pk).exists()
        return center_info(center, writable)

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
    def send_link(
        self,
        *,
        actor: Any,
        patient_id: UUID,
        kind: str,
        url: str,
        expires_at: datetime,
        source_ref: UUID,
        idempotency_key: str,
        appointment_id: UUID | None = None,
    ) -> MessageInfo:
        """Send from the source job. The URL lives only in this call.
        Autorização: sistema, tipo da app chamadora ativa e consentimento da finalidade.
        Erros: Forbidden, InvalidInput, Conflict sem central ou na falha transitória.
        Efeitos: mensagem, consumo e envio pelo provedor com a chave da origem.
        """
        from urllib.parse import urlsplit

        from django.utils import timezone

        from . import reminders

        _system_only(actor)
        if not isinstance(kind, str) or kind not in _active_links() or _link_owner() != kind.split(".")[0]:
            raise Forbidden()
        patient = as_uuid(patient_id, field="patient_id")
        source = as_uuid(source_ref, field="source_ref")
        center = MessageCenter.objects.select_for_update().first()
        if not center:
            raise Conflict("not_set_up")
        key = str(uuid.uuid5(center.pk, kind + ":" + _key(idempotency_key)))
        existing = Message.objects.filter(idempotency_key=key).first()
        if existing:
            if existing.patient_id != patient or existing.subject_id != source or existing.kind != kind:
                raise Conflict("idempotency_mismatch")
            return message_info(existing)
        try:
            parsed = urlsplit(url)
            valid = (
                parsed.scheme == "https"
                and parsed.hostname
                and parsed.username is None
                and parsed.password is None
                and not any(c.isspace() for c in url)
            )
        except (ValueError, TypeError):
            valid = False
        if (
            not valid
            or not isinstance(expires_at, datetime)
            or timezone.is_naive(expires_at)
            or expires_at <= timezone.now()
        ):
            raise InvalidInput({"url": [gettext("Informe um link seguro e válido.")]})
        template = MessageTemplate.objects.filter(center=center, kind=kind).first()
        if template is None:
            template = _link_template(center, kind)
            template.save()
        values = {"link": url}
        if set(services.template_fields(template.body)) - {"link"}:
            notice = reminders._notice(appointment_id) if appointment_id else None
            if not notice or notice.patient_id != patient:
                raise InvalidInput({"appointment_id": [gettext("Informe a consulta do paciente.")]})
            values.update(services.notice_values(notice))
        purpose = _LINKS[kind].purpose
        status, channel, reason = services.decision(_contact(patient, purpose))
        row = Message(
            sysid=uuid.uuid5(center.pk, key),
            organization_id=center.organization_id,
            center=center,
            patient_id=patient,
            kind=kind,
            purpose=purpose,
            channel=channel,
            status=status,
            reason=reason,
            subject_id=source,
            idempotency_key=key,
            template=template,
        )
        row.save()
        if status == Message.Status.QUEUED:
            if not reminders._count(row):
                reminders._close(row, Message.Status.BLOCKED, "quota_exceeded", counted=False)
            else:
                reminders.send(row.pk, link_values=values)
                row.refresh_from_db()
        return message_info(row)

    @service_method(read_only=False, since="0.4.0", allow_system=True)
    def send_access(
        self,
        *,
        actor: Any,
        patient_id: UUID,
        kind: str,
        phone: str,
        expires_at: datetime,
        source_ref: UUID,
        idempotency_key: str,
        link: str = "",
        code: str = "",
    ) -> MessageInfo:
        """Send by WhatsApp the link or the one-time code of a portal invitation by phone (#191), now.

        For the phone channel of the app that invites (the core calls it after the commit, in the
        organization's system context). ``phone`` is the registry's number the app chose, in E.164;
        the number, the link and the code live only in this call: the message's row keeps none of
        them. The consent is the patient's for the kind's purpose; the consumption is the WhatsApp
        meter's. A failure of the provider is not retried here: the person asks for another code.
        Autorização: sistema, tipo da app chamadora ativa.
        Erros: Forbidden; InvalidInput para número fora do E.164, link inseguro, código que não tem
        6 dígitos ou o marcador errado do tipo; Conflict sem central.
        Efeitos: a mensagem (sem contato nem texto), o consumo e o envio pelo provedor.
        """
        from django.utils import timezone

        from . import reminders
        from .backends import backend_for
        from .backends.base import OutgoingMessage

        _system_only(actor)
        if not isinstance(kind, str) or kind not in _active_links() or _link_owner() != kind.split(".")[0]:
            raise Forbidden()
        spec = _LINKS[kind]
        patient = as_uuid(patient_id, field="patient_id")
        source = as_uuid(source_ref, field="source_ref")
        if not isinstance(phone, str) or not re.fullmatch(r"\+[1-9][0-9]{7,14}", phone):
            raise InvalidInput({"phone": [gettext("Informe o telefone no formato internacional.")]})
        value = link if spec.placeholder == "link" else code
        if spec.placeholder == "codigo":
            valid = bool(not link and isinstance(code, str) and re.fullmatch(r"[0-9]{6}", code))
        else:
            valid = bool(not code and isinstance(link, str) and link.startswith("https://") and " " not in link)
        if not valid or not isinstance(expires_at, datetime) or timezone.is_naive(expires_at):
            raise InvalidInput({spec.placeholder: [gettext("Informe o link ou o código do convite.")]})
        center = MessageCenter.objects.select_for_update().first()
        if not center:
            raise Conflict("not_set_up")
        key = str(uuid.uuid5(center.pk, kind + ":" + _key(idempotency_key)))
        existing = Message.objects.filter(idempotency_key=key).first()
        if existing:
            if existing.patient_id != patient or existing.subject_id != source or existing.kind != kind:
                raise Conflict("idempotency_mismatch")
            return message_info(existing)
        template = MessageTemplate.objects.filter(center=center, kind=kind).first()
        if template is None:
            template = _link_template(center, kind)
            template.save()
        contact = _contact(patient, spec.purpose)
        status, _channel, reason = services.decision(contact)
        row = Message(
            sysid=uuid.uuid5(center.pk, key),
            organization_id=center.organization_id,
            center=center,
            patient_id=patient,
            kind=kind,
            purpose=spec.purpose,
            channel="whatsapp",
            status=status,
            reason=reason,
            subject_id=source,
            idempotency_key=key,
            template=template,
        )
        row.save()
        if status != Message.Status.QUEUED:
            return message_info(row)
        if expires_at <= timezone.now():
            reminders._close(row, Message.Status.CANCELLED, "access_expired", counted=False)
            return message_info(row)
        backend = backend_for("whatsapp")
        if backend is None:
            reminders._close(row, Message.Status.BLOCKED, "channel_unavailable", counted=False)
            return message_info(row)
        if not reminders._count(row):
            reminders._close(row, Message.Status.BLOCKED, "quota_exceeded", counted=False)
            return message_info(row)
        text, variables = services.render(template.body, {spec.placeholder: value})
        result = backend.send(
            message=OutgoingMessage(
                message_id=row.pk,
                channel="whatsapp",
                to=phone,
                template=template.whatsapp_template,
                variables=variables,
                text=text,
                subject=template.name,
            )
        )
        row.attempts = 1
        if result.ok:
            row.status, row.sent_at, row.provider_id = Message.Status.SENT, timezone.now(), result.provider_id
            row.save(update_fields={"status", "sent_at", "provider_id", "attempts"})
        else:
            row.last_error = result.error if result.error in services.REASONS else "provider_error"
            row.status, row.reason = Message.Status.FAILED, row.last_error
            row.save(update_fields={"status", "reason", "attempts", "last_error"})
            reminders._give_back(row)
        return message_info(row)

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
        if (
            not isinstance(kind, str)
            or kind not in services.KINDS
            or services.category_of(kind) != "utility"
            or kind == services.NOTICE_KIND
        ):
            # A campaign (#129) goes only by ``schedule_campaign``, with the marketing consent; a clinic's
            # notice (#184) only by ``PatientService.send_notice`` of Medvita Core, with its text.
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
                services.recheck(row, _contact(row.patient_id, row.purpose))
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

    # ---------------------------------------------------------------- WhatsApp, templates and rules (#88)

    @service_method(read_only=False, since="0.1.0")
    def connect_whatsapp(
        self, *, actor: Any, phone_number_id: str, business_account_id: str, expected_revision: int
    ) -> CenterInfo:
        """Record the clinic's WhatsApp number at Meta; the token is the app secret ``whatsapp_token``.

        Autorização: alteração na central.
        Erros: NotFound; Forbidden se só lê; InvalidInput para identificador que não é só dígitos;
        Conflict("stale_revision").
        Efeitos: grava os identificadores (vazios desligam o WhatsApp) e enfileira a conferência do
        token. Nada é chamado na Meta.
        """
        center = _center(actor, write=True)
        values = {"phone_number_id": phone_number_id, "business_account_id": business_account_id}
        errors = {
            name: [gettext("Use só os dígitos do identificador da Meta.")]
            for name, value in values.items()
            if not isinstance(value, str) or (value and not _META_ID.match(value))
        }
        if errors:
            raise InvalidInput(errors)
        _revision(center, expected_revision)
        center.whatsapp_phone_number_id, center.whatsapp_business_account_id = phone_number_id, business_account_id
        center.save(update_fields={"whatsapp_phone_number_id", "whatsapp_business_account_id"})
        _enqueue_check(actor)
        return center_info(center, True)

    @service_method(read_only=False, since="0.6.0")
    def check_whatsapp(self, *, actor: Any) -> None:
        """Ask for the check of the clinic's WhatsApp: whether the token is stored (``CenterInfo.whatsapp_token_state``).

        A page never reads a secret: the job does, and keeps only whether there is one.
        Autorização: alteração na central.
        Erros: NotFound; Forbidden se só lê.
        Efeitos: enfileira a conferência. Nada é chamado na Meta.
        """
        _center(actor, write=True)
        _enqueue_check(actor)

    @service_method(read_only=True, since="0.1.0")
    def templates(self, *, actor: Any) -> tuple[TemplateInfo, ...]:
        """The message templates of the center.

        Autorização: leitura da central.
        Erros: NotFound sem central legível.
        Efeitos: nenhum.
        """
        center = _center(actor)
        active = _active_links()
        rows = [
            row
            for row in MessageTemplate.objects.filter(center=center)
            if row.kind in services.KINDS or row.kind in active
        ]
        rows.extend(_link_template(center, k) for k in sorted(active - {row.kind for row in rows}))
        return tuple(template_info(row) for row in rows)

    @service_method(read_only=False, since="0.1.0")
    def create_template(
        self, *, actor: Any, kind: str, name: str, body: str, whatsapp_template: str, idempotency_key: str
    ) -> TemplateInfo:
        """Add a template of a kind of message.

        Autorização: alteração na central.
        Erros: NotFound; Forbidden se só lê; InvalidInput para tipo desconhecido, nome vazio, texto
        com marcador fora de ``{data}``, ``{hora}``, ``{local}`` e ``{profissional}`` ou nome de modelo
        do WhatsApp inválido; Conflict("template_exists") para o mesmo nome no mesmo tipo.
        Efeitos: grava o modelo; a mesma chave devolve o já criado.
        """
        center = _center(actor, write=True)
        _key(idempotency_key)
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-messages:template:{center.pk}:{idempotency_key}")
        existing = MessageTemplate.objects.filter(pk=sysid).first()
        if existing is not None:
            return template_info(existing)
        if not isinstance(kind, str) or kind not in services.KINDS:
            raise InvalidInput({"kind": [gettext("Tipo de mensagem desconhecido.")]})
        row = MessageTemplate(organization_id=center.organization_id, center=center, kind=kind, sysid=sysid)
        _fill_template(row, name=name, body=body, whatsapp_template=whatsapp_template)
        if MessageTemplate.objects.filter(center=center, kind=kind, name=row.name).exists():
            raise Conflict("template_exists")
        _save_unique(row, "template_exists")
        return template_info(row)

    @service_method(read_only=False, since="0.1.0")
    def update_template(
        self, *, actor: Any, template_id: UUID, name: str, body: str, whatsapp_template: str, expected_revision: int
    ) -> TemplateInfo:
        """Change the name, the text or the WhatsApp template of a template; the queued reminders use the new text.

        Autorização: alteração na central.
        Erros: NotFound; Forbidden se só lê; InvalidInput como em ``create_template``;
        Conflict("stale_revision"), Conflict("template_exists").
        Efeitos: grava o modelo.
        """
        center = _center(actor, write=True)
        pk = as_uuid(template_id, field="template_id")
        active = _active_links()
        row = MessageTemplate.objects.filter(center=center, pk=pk).first()
        if row is not None and row.kind not in services.KINDS and row.kind not in active:
            raise NotFound()
        if row is None:
            row = next((_link_template(center, k) for k in active if uuid.uuid5(center.pk, k) == pk), None)
        if row is None:
            raise NotFound()
        _revision(row, expected_revision)
        _fill_template(row, name=name, body=body, whatsapp_template=whatsapp_template)
        if MessageTemplate.objects.filter(center=center, kind=row.kind, name=row.name).exclude(pk=row.pk).exists():
            raise Conflict("template_exists")
        _save_unique(row, "template_exists")
        return template_info(row)

    @service_method(read_only=True, since="0.1.0")
    def reminder_rules(self, *, actor: Any) -> tuple[ReminderRuleInfo, ...]:
        """The reminder rules of every schedule, the earliest reminder first.

        Autorização: leitura da central.
        Erros: NotFound sem central legível.
        Efeitos: nenhum.
        """
        center = _center(actor)
        return tuple(rule_info(row) for row in ReminderRule.objects.filter(center=center))

    @service_method(read_only=False, since="0.1.0")
    def add_reminder_rule(
        self, *, actor: Any, schedule_id: UUID, hours_before: int, template_id: UUID, idempotency_key: str
    ) -> ReminderRuleInfo:
        """Remind the appointments of a schedule ``hours_before`` their start, with a reminder template.

        Vale para as consultas marcadas ou remarcadas depois da regra.
        Autorização: alteração na central e leitura da agenda.
        Erros: NotFound sem central; Forbidden se só lê; InvalidInput para agenda ilegível, horas
        fora de 1 a 168 ou modelo que não é de lembrete; Conflict("rule_exists") para a mesma agenda
        e as mesmas horas.
        Efeitos: grava a regra; a mesma chave devolve a já criada.
        """
        from applications.med_scheduling.service_api import SchedulingService

        center = _center(actor, write=True)
        _key(idempotency_key)
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-messages:rule:{center.pk}:{idempotency_key}")
        existing = ReminderRule.objects.filter(pk=sysid).first()
        if existing is not None:
            return rule_info(existing)
        errors: dict[str, list[str]] = {}
        try:
            schedule = SchedulingService().schedule(actor=actor, schedule_id=as_uuid(schedule_id, field="schedule_id"))
        except (NotFound, Forbidden, InvalidInput):
            errors["schedule_id"] = [gettext("Escolha uma agenda.")]
        low, high = services.REMINDER_HOURS
        if type(hours_before) is not int or not low <= hours_before <= high:
            errors["hours_before"] = [gettext("Use de 1 a 168 horas.")]
        template = MessageTemplate.objects.filter(
            center=center, kind="med_messages.reminder", pk=as_uuid(template_id, field="template_id")
        ).first()
        if template is None:
            errors["template_id"] = [gettext("Escolha um modelo de lembrete.")]
        if errors:
            raise InvalidInput(errors)
        if ReminderRule.objects.filter(center=center, schedule_id=schedule.sysid, hours_before=hours_before).exists():
            raise Conflict("rule_exists")
        row = ReminderRule(
            sysid=sysid,
            organization_id=center.organization_id,
            center=center,
            schedule_id=schedule.sysid,
            hours_before=hours_before,
            template=template,
        )
        _save_unique(row, "rule_exists")
        return rule_info(row)

    @service_method(read_only=False, since="0.1.0")
    def set_reminder_rule(
        self, *, actor: Any, rule_id: UUID, is_active: bool, template_id: UUID, expected_revision: int
    ) -> ReminderRuleInfo:
        """Turn a rule on or off, or change its template; a rule turned off cancels its queued reminders at the send.

        Autorização: alteração na central.
        Erros: NotFound; Forbidden se só lê; InvalidInput para modelo que não é de lembrete;
        Conflict("stale_revision").
        Efeitos: grava a regra.
        """
        center = _center(actor, write=True)
        row = ReminderRule.objects.filter(center=center, pk=as_uuid(rule_id, field="rule_id")).first()
        if row is None:
            raise NotFound()
        template = MessageTemplate.objects.filter(
            center=center, kind="med_messages.reminder", pk=as_uuid(template_id, field="template_id")
        ).first()
        if template is None or type(is_active) is not bool:
            raise InvalidInput({"template_id": [gettext("Escolha um modelo de lembrete.")]})
        _revision(row, expected_revision)
        row.is_active, row.template = is_active, template
        row.save(update_fields={"is_active", "template"})
        return rule_info(row)

    # ---------------------------------------------------------------- satisfaction survey (#91)

    @service_method(read_only=True, since="0.1.0")
    def survey_rules(self, *, actor: Any) -> tuple[SurveyRuleInfo, ...]:
        """The satisfaction survey of each schedule that has one.

        Autorização: leitura da central.
        Erros: NotFound sem central legível.
        Efeitos: nenhum.
        """
        center = _center(actor)
        return tuple(survey_rule_info(row) for row in SurveyRule.objects.filter(center=center))

    @service_method(read_only=False, since="0.1.0")
    def add_survey_rule(
        self, *, actor: Any, schedule_id: UUID, hours_after: int, template_id: UUID, idempotency_key: str
    ) -> SurveyRuleInfo:
        """Send a satisfaction survey ``hours_after`` each appointment of a schedule is completed.

        Autorização: alteração na central e leitura da agenda.
        Erros: NotFound sem central; Forbidden se só lê; InvalidInput para agenda ilegível, horas fora
        de 1 a 72 ou modelo que não é de pesquisa; Conflict("survey_exists") para agenda que já tem.
        Efeitos: grava a pesquisa da agenda, ligada; a mesma chave devolve a já criada.
        """
        from applications.med_scheduling.service_api import SchedulingService

        center = _center(actor, write=True)
        _key(idempotency_key)
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-messages:survey:{center.pk}:{idempotency_key}")
        existing = SurveyRule.objects.filter(pk=sysid).first()
        if existing is not None:
            return survey_rule_info(existing)
        errors: dict[str, list[str]] = {}
        try:
            schedule = SchedulingService().schedule(actor=actor, schedule_id=as_uuid(schedule_id, field="schedule_id"))
        except (NotFound, Forbidden, InvalidInput):
            errors["schedule_id"] = [gettext("Escolha uma agenda.")]
        low, high = services.SURVEY_HOURS
        if type(hours_after) is not int or not low <= hours_after <= high:
            errors["hours_after"] = [gettext("Use de 1 a 72 horas.")]
        template = MessageTemplate.objects.filter(
            center=center, kind="med_messages.survey", pk=as_uuid(template_id, field="template_id")
        ).first()
        if template is None:
            errors["template_id"] = [gettext("Escolha um modelo de pesquisa.")]
        if errors:
            raise InvalidInput(errors)
        if SurveyRule.objects.filter(center=center, schedule_id=schedule.sysid).exists():
            raise Conflict("survey_exists")
        row = SurveyRule(
            sysid=sysid,
            organization_id=center.organization_id,
            center=center,
            schedule_id=schedule.sysid,
            hours_after=hours_after,
            template=template,
        )
        _save_unique(row, "survey_exists")
        return survey_rule_info(row)

    @service_method(read_only=False, since="0.1.0")
    def set_survey_rule(self, *, actor: Any, rule_id: UUID, is_active: bool, expected_revision: int) -> SurveyRuleInfo:
        """Turn a schedule's survey on or off; off, the queued surveys of the schedule do not go.

        Autorização: alteração na central.
        Erros: NotFound; Forbidden se só lê; InvalidInput; Conflict("stale_revision").
        Efeitos: grava a pesquisa da agenda.
        """
        center = _center(actor, write=True)
        row = SurveyRule.objects.filter(center=center, pk=as_uuid(rule_id, field="rule_id")).first()
        if row is None:
            raise NotFound()
        if type(is_active) is not bool:
            raise InvalidInput({"is_active": [gettext("Escolha ligada ou desligada.")]})
        _revision(row, expected_revision)
        row.is_active = is_active
        row.save(update_fields={"is_active"})
        return survey_rule_info(row)

    @service_method(read_only=True, since="0.1.0")
    def survey_report(self, *, actor: Any, date_from: date, date_to: date) -> tuple[SurveyReportRow, ...]:
        """The answers of a period by professional: NPS, average and comments, never the patient.

        Os dias são os da organização, de ``date_from`` a ``date_to`` inclusive, até 366 dias.
        Autorização: alteração na central (o comentário é dado pessoal).
        Erros: NotFound sem central; Forbidden se só lê; InvalidInput para período invertido ou longo.
        Efeitos: nenhum.
        """
        center = _center(actor, write=True)
        if (
            not isinstance(date_from, date)
            or not isinstance(date_to, date)
            or date_from > date_to
            or (date_to - date_from).days > 365
        ):
            raise InvalidInput({"date_from": [gettext("Use um período de até um ano.")]})
        zone = _clinic_zone(actor)
        start = datetime.combine(date_from, time.min, tzinfo=zone)
        end = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=zone)
        rows = SurveyResponse.objects.filter(center=center, created_at__gte=start, created_at__lt=end).order_by(
            "professional_name", "-created_at"
        )
        grouped: dict[str, list[SurveyResponse]] = {}
        for row in rows[:5000]:
            grouped.setdefault(row.professional_name, []).append(row)
        report = []
        for name, answers in grouped.items():
            summary = services.nps(answer.score for answer in answers)
            report.append(
                SurveyReportRow(
                    name,
                    summary["answers"],
                    summary["promoters"],
                    summary["passives"],
                    summary["detractors"],
                    summary["score"],
                    (Decimal(sum(answer.score for answer in answers)) / len(answers)).quantize(
                        Decimal("0.1"), rounding=ROUND_HALF_UP
                    ),
                    tuple(answer.comment for answer in answers if answer.comment)[:50],
                )
            )
        return tuple(report)

    # ---------------------------------------------------------------- delivery and the month's usage (#92)

    @service_method(read_only=True, since="0.1.0")
    def month_usage(self, *, actor: Any, month: date) -> tuple[UsageRow, ...]:
        """The messages that went in a month of the organization, by channel and category, with the estimated cost.

        ``month`` is any day of the month. A message counts in the month of its send (``sent_at``);
        the WhatsApp cost is Meta's price of the send's day times the delivered messages.
        Autorização: alteração na central (o gestor da clínica).
        Erros: NotFound sem central; Forbidden se só lê; InvalidInput para data inválida.
        Efeitos: nenhum.
        """
        from django.utils import timezone

        center = _center(actor, write=True)
        if not isinstance(month, date) or isinstance(month, datetime):
            raise InvalidInput({"month": [gettext("Informe um mês.")]})
        zone = _clinic_zone(actor)
        first = services.month_start(month)
        start = datetime.combine(first, time.min, tzinfo=zone)
        end = datetime.combine(services.next_month(first), time.min, tzinfo=zone)
        rows = Message.objects.filter(center=center, sent_at__gte=start, sent_at__lt=end).only(
            "channel", "kind", "status", "sent_at"
        )
        totals: dict[tuple[str, str], dict[str, Any]] = {}
        for row in rows.iterator():
            category = services.category_of(row.kind)
            line = totals.setdefault(
                (row.channel, category),
                {"sent": 0, "delivered": 0, "read": 0, "failed": 0, "cost": Decimal(0), "priced": True},
            )
            line["sent"] += 1
            if row.status in (Message.Status.DELIVERED, Message.Status.READ):
                line["delivered"] += 1
                if row.channel == "whatsapp":
                    price = services.whatsapp_price(category, timezone.localtime(row.sent_at, zone).date())
                    if price is None:
                        line["priced"] = False
                    else:
                        line["cost"] += price
            if row.status == Message.Status.READ:
                line["read"] += 1
            elif row.status == Message.Status.FAILED:
                line["failed"] += 1
        return tuple(
            UsageRow(
                channel,
                category,
                line["sent"],
                line["delivered"],
                line["read"],
                line["failed"],
                line["cost"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                if channel == "whatsapp" and line["priced"]
                else None,
            )
            for (channel, category), line in sorted(totals.items())
        )

    @service_method(read_only=True, since="0.1.0")
    def appointment_messages(self, *, actor: Any, appointment_id: UUID) -> tuple[MessageInfo, ...]:
        """The messages about one appointment (reminder, offer, survey), newest first, for its panel.

        Autorização: leitura da central e da consulta (``SchedulingService.appointment``).
        Erros: NotFound sem central legível ou para consulta ilegível.
        Efeitos: nenhum.
        """
        from applications.med_scheduling.service_api import SchedulingService
        from skeleton.access.policies import authorized_queryset

        center = _center(actor)
        appointment = as_uuid(appointment_id, field="appointment_id")
        try:
            SchedulingService().appointment(actor=actor, appointment_id=appointment)
        except Forbidden:
            raise NotFound() from None
        rows = authorized_queryset(Message, user=actor, action="read").filter(center=center, subject_id=appointment)
        return tuple(message_info(row) for row in rows.order_by("-created_at", "sysid")[:HISTORY_LIMIT])

    @service_method(read_only=True, since="0.6.0")
    def reminder_states(self, *, actor: Any, appointment_ids: tuple[UUID, ...]) -> tuple[MessageState, ...]:
        """The reminder of each appointment, for the lists of the agenda: the last one that left the queue,
        or the one still in it. Only of the time the appointment has now, never of one it was moved from.

        Autorização: leitura da central e de cada consulta (``SchedulingService.appointments_by_id``); as
        ilegíveis e as sem lembrete ficam de fora.
        Erros: NotFound sem central legível; InvalidInput para mais de 200 identificadores ou identificador inválido.
        Efeitos: nenhum.
        """
        from applications.med_scheduling.service_api import SchedulingService

        from . import reminders

        center = _center(actor)
        wanted = _row_ids(appointment_ids, "appointment_ids")
        rows = _queryset(Message, actor).filter(center=center, kind=reminders.REMINDER, subject_id__in=wanted)
        rows = list(rows.exclude(status=Message.Status.CANCELLED).order_by("send_at", "created_at", "sysid"))
        having = tuple({row.subject_id: None for row in rows})
        scheduling = SchedulingService()
        starts = {
            item.sysid: item.starts_at
            for first in range(0, len(having), 50)
            for item in scheduling.appointments_by_id(actor=actor, appointment_ids=having[first : first + 50])
        }
        found: dict[UUID, Message] = {}
        for row in rows:
            if row.subject_starts_at != starts.get(row.subject_id):
                continue
            if row.status != Message.Status.QUEUED or row.subject_id not in found:
                found[row.subject_id] = row
        return tuple(_message_state(pk, found[pk]) for pk in wanted if pk in found)

    @service_method(read_only=True, since="0.6.0")
    def offer_states(self, *, actor: Any, entry_ids: tuple[UUID, ...]) -> tuple[MessageState, ...]:
        """The last offer of a freed time made to each waitlist entry, while that time is still ahead.

        Autorização: leitura da central e do cadastro de cada paciente (``PatientService.summaries``); os
        ilegíveis e os sem oferta ficam de fora.
        Erros: NotFound sem central legível; InvalidInput para mais de 200 identificadores ou identificador inválido.
        Efeitos: nenhum.
        """
        from django.utils import timezone

        from applications.med_patients.service_api import PatientService

        from . import reminders

        center = _center(actor)
        wanted = _row_ids(entry_ids, "entry_ids")
        rows = _queryset(Message, actor).filter(
            center=center,
            kind=reminders.WAITLIST_OFFER,
            waitlist_entry_id__in=wanted,
            subject_starts_at__gt=timezone.now(),
        )
        rows = rows.exclude(status=Message.Status.CANCELLED).order_by("created_at", "sysid")
        found = {row.waitlist_entry_id: row for row in rows}
        patients = tuple({row.patient_id: None for row in found.values()})
        readable = {item.sysid for item in PatientService().summaries(actor=actor, patient_ids=patients)}
        return tuple(_message_state(pk, found[pk]) for pk in wanted if pk in found and found[pk].patient_id in readable)

    # ---------------------------------------------------------------- campaigns (#129)

    @service_method(read_only=True, since="0.1.0")
    def campaigns(self, *, actor: Any) -> tuple[CampaignInfo, ...]:
        """The campaigns of the center, the latest send first, with their messages counted by situation.

        Autorização: alteração na central (o gestor da clínica).
        Erros: NotFound sem central; Forbidden se só lê.
        Efeitos: nenhum.
        """
        from django.db.models import Count

        center = _center(actor, write=True)
        rows = list(Campaign.objects.filter(center=center).order_by("-send_at", "sysid")[:HISTORY_LIMIT])
        counts: dict[UUID, dict[str, int]] = {}
        totals = (
            Message.objects.filter(campaign__in=rows).values("campaign_id", "status").annotate(total=Count("sysid"))
        )
        for line in totals:
            counts.setdefault(line["campaign_id"], {})[line["status"]] = line["total"]
        return tuple(campaign_info(row, counts.get(row.pk)) for row in rows)

    @service_method(read_only=False, since="0.1.0")
    def schedule_campaign(
        self,
        *,
        actor: Any,
        name: str,
        segment: str,
        template_id: UUID,
        send_at: datetime,
        idempotency_key: str,
        inactive_months: int | None = None,
    ) -> CampaignInfo:
        """Schedule a campaign to a ready-made segment, read on the send's day (#129).

        ``segment`` is ``birthday_day``, ``birthday_month`` or ``inactive`` (with ``inactive_months``,
        1 to 36). At ``send_at`` (now, at the earliest, up to a year ahead), each patient of the
        segment gets one message, decided by ``contact_for`` with ``med_messages.marketing``: without
        that consent nothing goes. The segments are registry and schedule data, never the record.
        Autorização: alteração na central (o gestor da clínica).
        Erros: NotFound; Forbidden se só lê; InvalidInput para nome, segmento, meses, modelo que não
        é de campanha, data passada ou distante, ou chave inválidos.
        Efeitos: grava a campanha e agenda o job ``med_messages.campaign_run``; a mesma chave
        devolve a já agendada.
        """
        from django.utils import timezone

        from . import campaigns

        center = _center(actor, write=True)
        _key(idempotency_key)
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-messages:campaign:{center.pk}:{idempotency_key}")
        existing = Campaign.objects.filter(pk=sysid).first()
        if existing is not None:
            return campaign_info(existing)
        errors: dict[str, list[str]] = {}
        if not isinstance(name, str) or not name.strip() or len(name) > 120:
            errors["name"] = [gettext("Informe um nome de até 120 caracteres.")]
        if not isinstance(segment, str) or segment not in services.SEGMENTS:
            errors["segment"] = [gettext("Escolha um dos segmentos prontos.")]
        elif segment == "inactive":
            low, high = services.INACTIVE_MONTHS
            if type(inactive_months) is not int or not low <= inactive_months <= high:
                errors["inactive_months"] = [gettext("Use de 1 a 36 meses.")]
        else:
            inactive_months = None
        template = None
        try:
            template = MessageTemplate.objects.filter(
                center=center, kind=services.CAMPAIGN_KIND, pk=as_uuid(template_id, field="template_id")
            ).first()
        except InvalidInput:
            pass
        if template is None:
            errors["template_id"] = [gettext("Escolha um modelo de campanha.")]
        now = timezone.now()
        try:
            when = as_utc(send_at)
        except (TypeError, ValueError):
            when = None
        if when is None or when < now - timedelta(minutes=5) or when > now + timedelta(days=366):
            errors["send_at"] = [gettext("Escolha um momento de agora até um ano adiante.")]
        if errors:
            raise InvalidInput(errors)
        row = Campaign(
            sysid=sysid,
            organization_id=center.organization_id,
            center=center,
            name=name.strip(),
            segment=segment,
            inactive_months=inactive_months,
            template=template,
            send_at=max(when, now),
            timezone=_clinic_zone(actor).key,
            clinic_name=_clinic_name(actor),
        )
        row.save()
        campaigns.enqueue_run(row, run_after=row.send_at, actor=actor)
        return campaign_info(row)

    @service_method(read_only=False, since="0.1.0")
    def cancel_campaign(self, *, actor: Any, campaign_id: UUID, expected_revision: int) -> CampaignInfo:
        """Stop a campaign: nothing more of it goes, and its queued messages are cancelled.

        Autorização: alteração na central (o gestor da clínica).
        Erros: NotFound; Forbidden se só lê; Conflict("stale_revision");
        Conflict("campaign_closed") para campanha concluída ou já cancelada.
        Efeitos: a campanha fica "Cancelada" e as mensagens na fila, "Cancelada", com o consumo devolvido.
        """
        from . import campaigns

        center = _center(actor, write=True)
        row = (
            Campaign.objects.select_for_update()
            .filter(center=center, pk=as_uuid(campaign_id, field="campaign_id"))
            .first()
        )
        if row is None:
            raise NotFound()
        if row.status in (Campaign.Status.DONE, Campaign.Status.CANCELLED):
            raise Conflict("campaign_closed")
        _revision(row, expected_revision)
        campaigns.cancel(row)
        return campaign_info(row)


# ------------------------------------------------------------------------------------- inbox

INBOX_TABLE = "med_messages.inbox"
CONVERSATION_LIMIT = 100
THREAD_LIMIT = 200


@dataclass(frozen=True, slots=True)
class InboxInfo:
    """The inbox (#120): whether the actor answers it and manages it, the assistant and the reopening template."""

    sysid: UUID
    name: str
    booking_assistant: bool
    reopen_template: str
    writable: bool
    manages: bool
    revision: int


@dataclass(frozen=True, slots=True)
class ConversationInfo:
    """A conversation as the inbox lists it: the number, the name WhatsApp gave, the patient if known.

    ``window_open`` says whether a free answer may go (the patient wrote in the last 24 hours);
    ``handed_off`` that the assistant passed it to the reception (#127). ``waiting_since`` is when the
    patient began to wait for an answer (#228), ``None`` when nobody waits. The lists fill ``last``,
    the last message of the conversation.
    """

    sysid: UUID
    phone: str
    contact_name: str
    patient_id: UUID | None
    status: str
    assignee_id: Any
    last_message_at: datetime
    last_inbound_at: datetime | None
    unread: int
    window_open: bool
    handed_off: bool
    revision: int
    waiting_since: datetime | None = None
    last: ConversationMessageInfo | None = None
    # Of ``conversation`` only: whether the inbox has the approved template that resumes it (``reopen``).
    can_reopen: bool = False


@dataclass(frozen=True, slots=True)
class ConversationForwardInfo:
    """A conversation handed to a professional (#228): by whom, when, the note and how it ended.

    ``live`` while the professional still answers it; ``returned`` when it went back to the
    reception, with ``return_note``. The patient sees none of it.
    """

    sysid: UUID
    to_user_id: Any
    by_user_id: Any
    note: str
    forwarded_at: datetime
    ended_at: datetime | None
    live: bool
    returned: bool
    return_note: str


@dataclass(frozen=True, slots=True)
class ForwardTarget:
    """A professional a conversation may go to (#228), with the latest appointment the actor reads of the
    patient with them: attended (``attended_at``) and to come (``next_at``)."""

    user_id: Any
    name: str
    attended_at: datetime | None = None
    next_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ConversationMessageInfo:
    """One message of a conversation, with what the provider said of an answer (#126).

    ``media_status`` says what became of the file the patient sent (#211): ``pending``,
    ``stored`` (``attachment_id`` is its attachment, opened by ``FileService.download_url``),
    ``too_large``, ``unsupported``, ``quota_exceeded``, ``failed`` or ``removed`` past the retention.
    """

    sysid: UUID
    direction: str
    kind: str
    text: str
    media_type: str
    options: tuple[str, ...]
    status: str
    error: str
    author_id: Any
    at: datetime
    delivered_at: datetime | None
    read_at: datetime | None
    redacted: bool
    media_status: str = ""
    attachment_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class QuickReplyInfo:
    sysid: UUID
    title: str
    text: str
    is_active: bool
    revision: int


def _row_ids(values: Any, field: str) -> tuple[UUID, ...]:
    if not isinstance(values, tuple) or len(values) > MAX_ROWS:
        raise InvalidInput({field: [gettext("Informe até 200 linhas.")]})
    return tuple(dict.fromkeys(as_uuid(item, field=field) for item in values))


def _message_state(row_id: UUID, row: Message) -> MessageState:
    return MessageState(row_id=row_id, status=row.status, reason=row.reason, answer=row.answer, at=row.sent_at)


def _queryset(model: type, actor: Any, action: str = "read") -> Any:
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        return authorized_queryset(model, user=actor, action=action)
    except PermissionDenied:
        return model.objects.none()


def _manages(actor: Any) -> bool:
    from skeleton.service_api.access import AccessService

    return "access.manage" in AccessService().capabilities(actor=actor)


def _inbox(actor: Any, *, write: bool = False) -> Inbox:
    """The organization's inbox: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    found = _queryset(Inbox, actor, "update" if write else "read").first()
    if found is None and write and _queryset(Inbox, actor).exists():
        raise Forbidden()
    if found is None:
        raise NotFound()
    return found


def inbox_info(actor: Any, row: Inbox) -> InboxInfo:
    writable = _queryset(Inbox, actor, "update").filter(pk=row.pk).exists()
    return InboxInfo(
        row.pk, row.name, row.booking_assistant, row.reopen_template, writable, _manages(actor), row.revision
    )


def conversation_info(
    row: Conversation, last: ConversationMessageInfo | None = None, *, can_reopen: bool = False
) -> ConversationInfo:
    from . import inbox

    return ConversationInfo(
        row.pk,
        row.phone,
        row.contact_name,
        row.patient_id,
        row.status,
        row.assignee_id,
        row.last_message_at,
        row.last_inbound_at,
        row.unread,
        inbox.window_open(row),
        row.assistant_step == "handoff",
        row.revision,
        row.waiting_since,
        last,
        can_reopen,
    )


def _listed(rows: Any) -> tuple[ConversationInfo, ...]:
    """The conversations of a list, who waits longest first, each with its last message (one query)."""
    from django.db.models import F

    ordered = rows.order_by(F("waiting_since").asc(nulls_last=True), "-last_message_at", "sysid")
    found = list(ordered[:CONVERSATION_LIMIT])
    last = {
        row.conversation_id: conversation_message_info(row)
        for row in ConversationMessage.objects.filter(conversation_id__in=[row.pk for row in found])
        .order_by("conversation_id", "-created_at", "-sysid")
        .distinct("conversation_id")
    }
    return tuple(conversation_info(row, last.get(row.pk)) for row in found)


def forward_info(row: ConversationForward) -> ConversationForwardInfo:
    return ConversationForwardInfo(
        row.pk,
        row.owner_id,
        row.forwarded_by_id,
        row.note,
        row.forwarded_at,
        row.ended_at,
        row.ended_at is None,
        row.returned,
        row.return_note,
    )


def conversation_message_info(row: ConversationMessage) -> ConversationMessageInfo:
    return ConversationMessageInfo(
        row.pk,
        row.direction,
        row.kind,
        row.text,
        row.media_type,
        tuple(str(option[1]) for option in row.options if isinstance(option, list) and len(option) > 1),
        row.status,
        row.error,
        row.author_id,
        row.at,
        row.delivered_at,
        row.read_at,
        row.redacted_at is not None,
        row.media_status,
        row.attachment_id if row.media_status == "stored" else None,
    )


def quick_reply_info(row: QuickReply) -> QuickReplyInfo:
    return QuickReplyInfo(row.pk, row.title, row.text, row.is_active, row.revision)


def _own_forwards(actor: Any, action: str = "read") -> Any:
    """The forwards the actor received; who only administers the organization answers nobody's."""
    return _queryset(ConversationForward, actor, action).filter(owner_id=actor.pk)


def _conversation(actor: Any, conversation_id: object, *, write: bool = False, lock: bool = False) -> Conversation:
    """A conversation the actor may answer: by the inbox, or by a live forward to them (#228).

    The forward is read again once the conversation is locked: it may have gone to someone else while
    this request waited.
    """
    pk = as_uuid(conversation_id, field="conversation_id")
    rows = Conversation.objects.select_for_update(of=("self",)) if lock else Conversation.objects.all()
    inbox = _queryset(Inbox, actor, "update" if write else "read").first()
    if inbox is not None:
        found = rows.filter(inbox=inbox, pk=pk).first()
        if found is None:
            raise NotFound()
        return found
    live = _own_forwards(actor, "update" if write else "read").filter(conversation_id=pk, ended_at__isnull=True)
    found = rows.filter(pk=pk).first() if live.exists() else None
    if found is None or not live.exists():
        if write and _queryset(Inbox, actor).exists():
            raise Forbidden()
        raise NotFound()
    return found


def _replies_inbox(actor: Any) -> Inbox:
    """The inbox whose ready answers the actor reads: its readers, and who has received a conversation (#228)."""
    found = _queryset(Inbox, actor).first()
    if found is None:
        own = _own_forwards(actor).select_related("conversation__inbox").first()
        found = own.conversation.inbox if own is not None else None
    if found is None:
        raise NotFound()
    return found


def _live_forward(conversation: Conversation) -> ConversationForward | None:
    return (
        ConversationForward.objects.select_for_update(of=("self",))
        .filter(conversation=conversation, ended_at__isnull=True)
        .first()
    )


def _forwarded_to(conversation: Conversation) -> Any:
    """Who has the conversation by a forward now, or ``None``."""
    rows = ConversationForward.objects.filter(conversation=conversation, ended_at__isnull=True)
    return rows.values_list("owner_id", flat=True).first()


def _end_forward(conversation: Conversation, *, unless: Any = None) -> None:
    """The live forward ends: its recipient reads the conversation no more; not when it is ``unless``'s."""
    from . import inbox

    row = _live_forward(conversation)
    if row is not None and (unless is None or row.owner_id != unless):
        inbox.end_forward(row)


def _note(value: object) -> str:
    if not isinstance(value, str) or len(value.strip()) > 500:
        raise InvalidInput({"note": [gettext("Escreva um recado de até 500 caracteres.")]})
    return value.strip()


def _answer_text(value: object, limit: int = 4096) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise InvalidInput({"text": [gettext("Escreva de 1 a %(n)s caracteres.") % {"n": limit}]})
    return value.strip()


class InboxService(ServiceAPI):
    """The patients' conversations with the clinic (#120): the inbox, the answers and the ready answers.

    The inbox is a container of its own: the reception and the administration of the clinic answer
    it (``update``); nobody else reads it. A conversation, its messages and the ready answers
    derive from it. A conversation may be forwarded to a professional (#228), who then reads and
    answers that one, and no other, until it goes back or to someone else.
    """

    app_label = APP_LABEL

    # ---------------------------------------------------------------- inbox

    @service_method(read_only=False, since="0.4.0")
    def setup(self, *, actor: Any, writer_group_ids: tuple[UUID, ...] = (), idempotency_key: str) -> InboxInfo:
        """Create the organization's inbox and give it to the groups that answer the patients.

        Autorização: a capacidade ``access.manage`` e ``create`` na tabela da caixa.
        Erros: Forbidden; InvalidInput para chave ou grupos inválidos; Conflict("already_set_up") se
        já existe uma caixa criada com outra chave.
        Efeitos: cria a caixa e concede leitura e alteração aos grupos. A mesma chave devolve a já criada.
        """
        from skeleton.access.policies import has_table_permission
        from skeleton.service_api.access import AccessService
        from skeleton.tenancy.context import current_context

        _key(idempotency_key)
        if not isinstance(writer_group_ids, tuple) or len(writer_group_ids) > 20:
            raise InvalidInput({"writer_group_ids": [gettext("Informe até 20 grupos.")]})
        groups = tuple(dict.fromkeys(as_uuid(item, field="writer_group_ids") for item in writer_group_ids))
        if not _manages(actor) or not has_table_permission(Inbox, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-messages:inbox:{organization}:{idempotency_key}")
        existing = Inbox.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up")
            return inbox_info(actor, existing)
        row = Inbox(
            sysid=sysid,
            organization_id=organization,
            owner_id=actor.pk,
            visibility="private",
            name=gettext("Conversas"),
        )
        row.save()
        access = AccessService()
        for group in groups:
            for action in ("read", "update"):
                access.grant_record_access(
                    actor=actor, table_key=INBOX_TABLE, record_id=row.pk, action=action, group_id=group
                )
        return inbox_info(actor, row)

    @service_method(read_only=True, since="0.4.0")
    def inbox(self, *, actor: Any) -> InboxInfo:
        """The organization's inbox, whether the actor answers it and whether the actor manages it.

        Autorização: leitura da caixa.
        Erros: NotFound sem caixa legível (inclusive antes do ``setup``).
        Efeitos: nenhum.
        """
        return inbox_info(actor, _inbox(actor))

    @service_method(read_only=True, since="0.4.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has its inbox (the setup step).

        Autorização: vínculo ativo do ator; não revela a caixa.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        return Inbox.objects.exists()

    @service_method(read_only=False, since="0.4.0")
    def configure(
        self, *, actor: Any, booking_assistant: bool, reopen_template: str, expected_revision: int
    ) -> InboxInfo:
        """Turn the booking assistant (#127) on or off and name the template that reopens a conversation (#126).

        The template is the name of an approved utility template of the clinic's WhatsApp, without
        variables, or "" for none.
        Autorização: leitura da caixa e a capacidade ``access.manage``.
        Erros: NotFound; Forbidden; InvalidInput para nome de modelo inválido; Conflict("stale_revision").
        Efeitos: grava as escolhas.
        """
        row = _inbox(actor)
        if not _manages(actor):
            raise Forbidden()
        if type(booking_assistant) is not bool:
            raise InvalidInput({"booking_assistant": [gettext("Informe se o assistente atende.")]})
        if not isinstance(reopen_template, str) or (reopen_template and not _WHATSAPP_TEMPLATE.match(reopen_template)):
            raise InvalidInput({"reopen_template": [gettext("Use o nome do modelo aprovado na Meta.")]})
        row = Inbox.objects.select_for_update().get(pk=row.pk)
        _revision(row, expected_revision)
        row.booking_assistant, row.reopen_template = booking_assistant, reopen_template
        row.save()
        return inbox_info(actor, row)

    # ---------------------------------------------------------------- conversations (#125)

    @service_method(read_only=True, since="0.4.0")
    def conversations(
        self, *, actor: Any, status: str = "open", mine: bool = False, unassigned: bool = False
    ) -> tuple[ConversationInfo, ...]:
        """The conversations of the inbox (at most 100): open, resolved, or ``all``.

        Who waits longest comes first, then the latest. ``mine`` keeps only the ones the actor took;
        ``unassigned`` (0.6.0) only the ones nobody did.
        Autorização: leitura da caixa.
        Erros: NotFound; InvalidInput para situação desconhecida.
        Efeitos: nenhum.
        """
        if status not in ("open", "resolved", "all"):
            raise InvalidInput({"status": [gettext("Escolha aberta, resolvida ou todas.")]})
        rows = Conversation.objects.filter(inbox=_inbox(actor)).exclude(phone="")
        if status != "all":
            rows = rows.filter(status=status)
        if mine:
            rows = rows.filter(assignee_id=actor.pk)
        if unassigned:
            rows = rows.filter(assignee_id__isnull=True)
        return _listed(rows)

    @service_method(read_only=True, since="0.6.0")
    def waiting_count(self, *, actor: Any) -> int:
        """How many patients wait for an answer: in the inbox for who reads it, else among those forwarded to the actor.

        Autorização: leitura da caixa, ou encaminhamento ao ator; zero para os demais.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        rows = Conversation.objects.filter(status=Conversation.Status.OPEN, waiting_since__isnull=False)
        box = _queryset(Inbox, actor).first()
        if box is not None:
            return rows.filter(inbox=box).count()
        live = _own_forwards(actor).filter(ended_at__isnull=True)
        return rows.filter(pk__in=live.values("conversation_id")).count()

    # ---------------------------------------------------------------- forwarding (#228)

    @service_method(read_only=True, since="0.6.0")
    def can_receive(self, *, actor: Any) -> bool:
        """Whether a conversation may be forwarded to the actor: their profile answers the ones they receive.

        Autorização: vínculo ativo do ator.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        from skeleton.access.policies import has_table_permission

        return has_table_permission(ConversationForward, user=actor, action="update")

    @service_method(read_only=True, since="0.6.0")
    def forwarded(self, *, actor: Any, status: str = "waiting") -> tuple[ConversationInfo, ...]:
        """The conversations forwarded to the actor: ``waiting`` for an answer, ``answered``, ``resolved`` or ``all``.

        Who waits longest comes first. One that went back to the reception or to someone else is not here.
        Autorização: os encaminhamentos do próprio ator; vazio para quem não recebeu nenhum.
        Erros: InvalidInput para situação desconhecida.
        Efeitos: nenhum.
        """
        if status not in ("waiting", "answered", "resolved", "all"):
            raise InvalidInput({"status": [gettext("Escolha esperando, respondidas, resolvidas ou todas.")]})
        live = _own_forwards(actor).filter(ended_at__isnull=True)
        rows = Conversation.objects.filter(pk__in=live.values("conversation_id")).exclude(phone="")
        if status == "resolved":
            rows = rows.filter(status=Conversation.Status.RESOLVED)
        elif status != "all":
            rows = rows.filter(status=Conversation.Status.OPEN, waiting_since__isnull=status == "answered")
        return _listed(rows)

    @service_method(read_only=True, since="0.6.0")
    def forwards(self, *, actor: Any, conversation_id: UUID) -> tuple[ConversationForwardInfo, ...]:
        """To whom a conversation was forwarded, oldest first (the last 20), with the notes.

        Autorização: leitura da conversa (pela caixa ou por encaminhamento ao ator).
        Erros: NotFound.
        Efeitos: nenhum.
        """
        conversation = _conversation(actor, conversation_id)
        rows = ConversationForward.objects.filter(conversation=conversation).order_by("-forwarded_at", "-sysid")[:20]
        return tuple(forward_info(row) for row in reversed(list(rows)))

    @service_method(read_only=True, since="0.6.0")
    def forward_targets(self, *, actor: Any, conversation_id: UUID) -> tuple[ForwardTarget, ...]:
        """The professionals a conversation may go to: those who attended the patient first, then by name.

        The appointments are those of the schedules the actor reads, of the last and the next 90 days.
        Autorização: alteração na conversa (pela caixa ou por encaminhamento ao ator).
        Erros: NotFound; Forbidden.
        Efeitos: nenhum.
        """
        from django.utils import timezone

        from applications.med_scheduling.service_api import SchedulingService

        conversation = _conversation(actor, conversation_id, write=True)
        now = timezone.now()
        attended: dict[Any, datetime] = {}
        coming: dict[Any, datetime] = {}
        try:
            people = SchedulingService().professionals(actor=actor)
            if conversation.patient_id is not None:
                found = SchedulingService().appointments(
                    actor=actor,
                    patient_id=conversation.patient_id,
                    start=now - timedelta(days=90),
                    end=now + timedelta(days=90),
                    page_size=100,
                )
                for item in found.items:
                    if item.status in ("completed", "in_progress"):
                        attended[item.professional_id] = item.starts_at
                    elif item.status in ("scheduled", "confirmed", "arrived") and item.starts_at >= now:
                        coming.setdefault(item.professional_id, item.starts_at)
        except (NotFound, Forbidden):
            return ()
        live = _forwarded_to(conversation)
        targets = [
            ForwardTarget(row.user_id, row.display_name, attended.get(row.sysid), coming.get(row.sysid))
            for row in people
            if row.is_active and row.user_id is not None and row.user_id not in (actor.pk, live)
        ]
        order = {True: 0, False: 1}
        targets.sort(key=lambda row: (order[row.attended_at is not None], order[row.next_at is not None], row.name))
        return tuple(targets)

    @service_method(read_only=False, since="0.6.0")
    def forward(
        self, *, actor: Any, conversation_id: UUID, to_user_id: Any, expected_revision: int, note: str = ""
    ) -> ConversationInfo:
        """Hand the conversation to a professional, or back to the reception with ``to_user_id=None``.

        The professional becomes the responsible, is told of it and from then on reads and answers
        this conversation, and no other; the answer goes out by the clinic's number. Who had it
        before by a forward reads it no more. The note is internal: the patient never sees it.
        Autorização: alteração na conversa (pela caixa ou por encaminhamento ao ator).
        Erros: NotFound; Forbidden; InvalidInput para quem não é profissional ativo da agenda, não
        pode receber conversas ou já é o responsável, e para recado acima de 500 caracteres;
        Conflict("conversation_resolved"); Conflict("not_forwarded") ao devolver o que ninguém
        recebeu; Conflict("stale_revision").
        Efeitos: encerra o encaminhamento anterior, grava o novo e avisa quem recebe, sem dado do
        paciente no aviso.
        """
        from django.utils import timezone

        from skeleton.access.policies import has_table_permission

        from . import inbox
        from .integration import notify_forward

        text = _note(note)
        conversation = _conversation(actor, conversation_id, write=True, lock=True)
        _revision(conversation, expected_revision)
        if conversation.status != Conversation.Status.OPEN:
            raise Conflict("conversation_resolved", gettext("Esta conversa já foi resolvida."))
        live = _live_forward(conversation)
        if to_user_id is None:
            if live is None:
                raise Conflict("not_forwarded", gettext("Esta conversa já está com a recepção."))
            inbox.end_forward(live, returned=True, note=text)
            conversation.assignee_id = None
            # The people of the clinic have it: the assistant (#127) does not start over.
            conversation.assistant_step, conversation.assistant_offer = "handoff", []
            conversation.save()
            return conversation_info(conversation)
        wrong = InvalidInput(
            {"to_user_id": [gettext("Escolha um profissional da agenda que possa receber conversas.")]}
        )
        names = {
            str(row.user_id): row.user_id for row in self.forward_targets(actor=actor, conversation_id=conversation.pk)
        }
        target = names.get(str(to_user_id))
        if target is None:
            raise wrong
        row = ConversationForward(
            organization_id=conversation.organization_id,
            owner_id=target,
            visibility="private",
            conversation=conversation,
            forwarded_by_id=actor.pk,
            forwarded_at=timezone.now(),
            note=text,
        )
        if not has_table_permission(ConversationForward, user=row.owner, action="update"):
            raise wrong
        if live is not None:
            inbox.end_forward(live)
        row.save()
        conversation.assignee_id = target
        conversation.assistant_step, conversation.assistant_offer = "handoff", []
        conversation.save()
        notify_forward(actor=actor, row=row)
        return conversation_info(conversation)

    @service_method(read_only=True, since="0.4.0")
    def conversation(self, *, actor: Any, conversation_id: UUID) -> ConversationInfo:
        """One conversation of the inbox.

        Autorização: leitura da caixa ou encaminhamento da conversa ao ator.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        row = _conversation(actor, conversation_id)
        return conversation_info(row, can_reopen=bool(row.inbox.reopen_template))

    @service_method(read_only=True, since="0.4.0")
    def thread(self, *, actor: Any, conversation_id: UUID) -> tuple[ConversationMessageInfo, ...]:
        """The messages of a conversation, oldest first (the last 200).

        Autorização: leitura da caixa ou encaminhamento da conversa ao ator.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        conversation = _conversation(actor, conversation_id)
        # In the order they were recorded: Meta's time has whole seconds only.
        rows = ConversationMessage.objects.filter(conversation=conversation).order_by("-created_at", "-sysid")[
            :THREAD_LIMIT
        ]
        return tuple(conversation_message_info(row) for row in reversed(list(rows)))

    @service_method(read_only=False, since="0.4.0")
    def mark_read(self, *, actor: Any, conversation_id: UUID) -> ConversationInfo:
        """The attendant read the conversation: nothing is unread any more.

        Autorização: alteração na caixa ou encaminhamento da conversa ao ator.
        Erros: NotFound; Forbidden.
        Efeitos: zera as não lidas.
        """
        row = _conversation(actor, conversation_id, write=True, lock=True)
        if row.unread:
            row.unread = 0
            row.save(update_fields={"unread"})
        return conversation_info(row)

    @service_method(read_only=True, since="0.4.0")
    def patient_conversations(self, *, actor: Any, patient_id: UUID) -> tuple[ConversationInfo, ...]:
        """The conversations tied to a patient, for the data subject's report.

        Autorização: leitura da caixa.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        rows = Conversation.objects.filter(inbox=_inbox(actor), patient_id=as_uuid(patient_id, field="patient_id"))
        return tuple(conversation_info(row) for row in rows.order_by("-last_message_at", "sysid")[:20])

    # ---------------------------------------------------------------- answers (#126)

    @service_method(read_only=False, since="0.4.0")
    def reply(self, *, actor: Any, conversation_id: UUID, text: str, idempotency_key: str) -> ConversationMessageInfo:
        """Answer the patient with a free text, inside the 24-hour window of the patient's last message.

        The answer is queued and goes by a job; its situation follows what the provider says. Who
        answers a conversation nobody took takes it.
        Autorização: alteração na caixa ou encaminhamento da conversa ao ator.
        Erros: NotFound; Forbidden; InvalidInput para texto vazio ou acima de 4096 caracteres ou
        chave inválida; Conflict("outside_window") fora da janela: só o modelo aprovado (``reopen``).
        Efeitos: grava a resposta na fila e enfileira o envio. A mesma chave devolve a mesma resposta.
        """
        from . import inbox

        key = _key(idempotency_key)
        body = _answer_text(text)
        conversation = _conversation(actor, conversation_id, write=True, lock=True)
        scoped = f"reply:{actor.pk}:{key}"
        existing = ConversationMessage.objects.filter(idempotency_key=scoped).first()
        if existing is not None:
            if existing.conversation_id != conversation.pk:
                raise NotFound()
            return conversation_message_info(existing)
        if not inbox.window_open(conversation):
            raise Conflict("outside_window", gettext("Passaram 24 horas da última mensagem do paciente."))
        if conversation.assignee_id is None:
            conversation.assignee_id = actor.pk
            conversation.save(update_fields={"assignee"})
        row = inbox.queue(
            conversation,
            kind=ConversationMessage.Kind.TEXT,
            text=body,
            author_id=actor.pk,
            idempotency_key=scoped,
            actor=actor,
        )
        return conversation_message_info(row)

    @service_method(read_only=False, since="0.4.0")
    def reopen(self, *, actor: Any, conversation_id: UUID, idempotency_key: str) -> ConversationMessageInfo:
        """Outside the window, send the inbox's approved template, which invites the patient to answer.

        Counted in the WhatsApp utility meter, as a reminder is.
        Autorização: alteração na caixa ou encaminhamento da conversa ao ator.
        Erros: NotFound; Forbidden; InvalidInput para chave inválida; Conflict("no_template") sem
        modelo na caixa; Conflict("window_open") dentro da janela, onde vai texto livre;
        Conflict("quota_exceeded") no limite do plano.
        Efeitos: grava o modelo na fila, registra o consumo e enfileira o envio. A mesma chave devolve o mesmo.
        """
        from skeleton.service_api.billing import BillingService

        from . import inbox

        key = _key(idempotency_key)
        conversation = _conversation(actor, conversation_id, write=True, lock=True)
        scoped = f"reopen:{actor.pk}:{key}"
        existing = ConversationMessage.objects.filter(idempotency_key=scoped).first()
        if existing is not None:
            if existing.conversation_id != conversation.pk:
                raise NotFound()
            return conversation_message_info(existing)
        if not conversation.inbox.reopen_template:
            raise Conflict("no_template", gettext("Escolha o modelo aprovado que retoma a conversa."))
        if inbox.window_open(conversation):
            raise Conflict("window_open", gettext("O paciente escreveu nas últimas 24 horas: responda com texto."))
        row = inbox.queue(
            conversation,
            kind=ConversationMessage.Kind.TEMPLATE,
            text=conversation.inbox.reopen_template,
            author_id=actor.pk,
            idempotency_key=scoped,
            actor=actor,
        )
        try:
            BillingService().record_usage(actor=actor, meter=inbox.TEMPLATE_METER, idempotency_key=inbox.usage_key(row))
        except Conflict:
            raise Conflict("quota_exceeded", gettext("O limite de mensagens do plano foi atingido.")) from None
        return conversation_message_info(row)

    @service_method(read_only=False, since="0.4.0")
    def take(self, *, actor: Any, conversation_id: UUID, expected_revision: int) -> ConversationInfo:
        """The actor takes the conversation: the assistant stops answering it.

        Autorização: alteração na caixa ou encaminhamento da conversa ao ator.
        Erros: NotFound; Forbidden; Conflict("stale_revision").
        Efeitos: o ator passa a ser o responsável; termina o encaminhamento a outra pessoa.
        """
        row = _conversation(actor, conversation_id, write=True, lock=True)
        _revision(row, expected_revision)
        if row.assignee_id != actor.pk:
            _end_forward(row, unless=actor.pk)
            row.assignee_id = actor.pk
            row.save()
        return conversation_info(row)

    @service_method(read_only=False, since="0.4.0")
    def release(self, *, actor: Any, conversation_id: UUID, expected_revision: int) -> ConversationInfo:
        """Leave the conversation without a responsible, for another attendant to take.

        Autorização: alteração na caixa ou encaminhamento da conversa ao ator.
        Erros: NotFound; Forbidden; Conflict("stale_revision").
        Efeitos: a conversa fica sem responsável; termina o encaminhamento, se havia.
        """
        row = _conversation(actor, conversation_id, write=True, lock=True)
        _revision(row, expected_revision)
        if row.assignee_id is not None:
            _end_forward(row)
            row.assignee_id = None
            row.save()
        return conversation_info(row)

    @service_method(read_only=False, since="0.4.0")
    def set_status(self, *, actor: Any, conversation_id: UUID, status: str, expected_revision: int) -> ConversationInfo:
        """Resolve the conversation, or open it again.

        A resolved conversation has no responsible and the assistant starts over at the patient's
        next message; a new message of the patient opens it again. Who resolved a forwarded one (#228)
        keeps reading it until the patient writes again, and has it back when opening it.
        Autorização: alteração na caixa ou encaminhamento da conversa ao ator.
        Erros: NotFound; Forbidden; InvalidInput para situação desconhecida; Conflict("stale_revision").
        Efeitos: grava a situação.
        """
        if status not in (Conversation.Status.OPEN, Conversation.Status.RESOLVED):
            raise InvalidInput({"status": [gettext("Escolha aberta ou resolvida.")]})
        row = _conversation(actor, conversation_id, write=True, lock=True)
        _revision(row, expected_revision)
        if row.status != status:
            row.status = status
            if status == Conversation.Status.RESOLVED:
                row.assignee_id, row.unread = None, 0
                row.assistant_step, row.assistant_offer = "", []
                row.waiting_since = None
            else:
                row.assignee_id = _forwarded_to(row)
            row.save()
        return conversation_info(row)

    # ---------------------------------------------------------------- ready answers (#126)

    @service_method(read_only=True, since="0.4.0")
    def quick_replies(self, *, actor: Any, active_only: bool = True) -> tuple[QuickReplyInfo, ...]:
        """The ready answers of the inbox, by title.

        Autorização: leitura da caixa, ou ter recebido uma conversa encaminhada.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        rows = QuickReply.objects.filter(inbox=_replies_inbox(actor))
        if active_only:
            rows = rows.filter(is_active=True)
        return tuple(quick_reply_info(row) for row in rows.order_by("title", "sysid"))

    @service_method(read_only=False, since="0.4.0")
    def add_quick_reply(self, *, actor: Any, title: str, text: str, idempotency_key: str) -> QuickReplyInfo:
        """A new ready answer.

        Autorização: alteração na caixa.
        Erros: NotFound; Forbidden; InvalidInput para título (até 60) ou texto (até 1000) inválidos ou
        chave inválida; Conflict("duplicate_title").
        Efeitos: grava a resposta pronta. A mesma chave do mesmo ator devolve a já criada.
        """
        from skeleton.tenancy.context import current_context

        key = _key(idempotency_key)
        inbox = _inbox(actor, write=True)
        name = _answer_text(title, 60)
        body = _answer_text(text, 1000)
        sysid = uuid.uuid5(
            uuid.NAMESPACE_URL, f"med-messages:quick-reply:{current_context().organization_id}:{actor.pk}:{key}"
        )
        existing = QuickReply.objects.filter(pk=sysid).first()
        if existing is not None:
            return quick_reply_info(existing)
        if QuickReply.objects.filter(inbox=inbox, title__iexact=name).exists():
            raise Conflict("duplicate_title", gettext("Já existe uma resposta pronta com este título."))
        row = QuickReply(sysid=sysid, organization_id=inbox.organization_id, inbox=inbox, title=name, text=body)
        _save_unique(row, "duplicate_title")
        return quick_reply_info(row)

    @service_method(read_only=False, since="0.4.0")
    def set_quick_reply(self, *, actor: Any, reply_id: UUID, is_active: bool, expected_revision: int) -> QuickReplyInfo:
        """Turn a ready answer off, or on again.

        Autorização: alteração na caixa.
        Erros: NotFound; Forbidden; InvalidInput; Conflict("stale_revision").
        Efeitos: grava a escolha.
        """
        if type(is_active) is not bool:
            raise InvalidInput({"is_active": [gettext("Informe se a resposta está ativa.")]})
        inbox = _inbox(actor, write=True)
        row = QuickReply.objects.select_for_update().filter(inbox=inbox, pk=as_uuid(reply_id, field="reply_id")).first()
        if row is None:
            raise NotFound()
        _revision(row, expected_revision)
        if row.is_active != is_active:
            row.is_active = is_active
            row.save()
        return quick_reply_info(row)
