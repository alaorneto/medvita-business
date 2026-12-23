"""Service API of the patient portal: the portal, the invitation of a patient and what the portal shows (ADR 1).

Authorization (``docs/spec.md``): the portal is the container (``read``/``update``). A link is also
restricted to who reads its patient (``PatientService.get``); inviting or revoking asks for
``update`` on the portal and on the patient's registry. Inside the portal (``allow_external``) the
app's own link authorizes: the core admitted the person, and the resolver of Medvita Core
(``register_portal_patients``) returns only the patients of the person's active links.

The invitation goes to the email of the registry, the patient's or a legal representative's, never
to an address typed in the request. The link keeps no email.
"""

from __future__ import annotations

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

from .models import Portal, PortalLink, PortalTerm, PortalTermAcceptance, PortalTermVersion

APP_LABEL = "med_portal"
PORTAL_TABLE = "med_portal.portal"
LIVE = (PortalLink.Status.INVITED, PortalLink.Status.ACTIVE)

# The public page where the patient moves or cancels an appointment (#227), and how long its link lives.
LINK_TABLE = "med_portal.portallink"
CHANGE_SCOPE = "change"
CHANGE_MINUTES = 30
CHANGEABLE = ("scheduled", "confirmed")

__all__ = [
    "ChangeLink",
    "LinkInfo",
    "PendingTerm",
    "PortalInfo",
    "PortalPatient",
    "PortalService",
    "TermAcceptance",
    "TermInfo",
]
# The longest text of a term the clinic writes (a page of a consent form, with room to spare).
TERM_BODY_LIMIT = 20000


# --------------------------------------------------------------------------------------- DTOs


@dataclass(frozen=True, slots=True)
class PortalInfo:
    sysid: UUID
    name: str
    writable: bool
    revision: int


@dataclass(frozen=True, slots=True)
class LinkInfo:
    """A link of a patient; ``recipient_name`` is the patient's or the guardian's name, for the clinic's page.

    ``expired`` is an invitation not accepted by ``invited_until``.
    """

    sysid: UUID
    patient_id: UUID
    recipient: str
    guardian_id: UUID | None
    recipient_name: str
    status: str
    invited_until: datetime | None
    accepted_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime
    revision: int
    expired: bool
    # A companion's (#193): what they see, who recorded the patient's authorization and when.
    scopes: tuple[str, ...] = ()
    authorized_at: datetime | None = None
    revoked_in_portal: bool = False
    # #191: "email" or "phone" (WhatsApp, by the Mensagens app).
    channel: str = "email"


@dataclass(frozen=True, slots=True)
class PortalPatient:
    """What the portal shows of a patient of the person: never contacts or documents.

    ``scopes`` are the Medvita Core's ``PORTAL_SCOPES`` the person has for the patient (#193): all
    of them for the patient and the legal representative; a companion's choice otherwise. ``is_self``
    says the person is the patient, and ``relationship`` is the registry's code of the legal
    representative ("mother", "father"...), only when asked for (#227).
    """

    sysid: UUID
    code: str
    display_name: str
    birth_date: date | None
    scopes: tuple[str, ...] = ()
    is_self: bool = False
    relationship: str = ""


@dataclass(frozen=True, slots=True)
class ChangeLink:
    """The address of the page that moves or cancels an appointment (#227); it exists only in this answer."""

    url: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class TermInfo:
    """A term of the portal (#132) with the text of its current version; ``purpose_label`` is the registry's."""

    sysid: UUID
    purpose: str
    purpose_label: str
    title: str
    body: str
    version: int
    is_active: bool
    published_at: datetime
    revision: int


@dataclass(frozen=True, slots=True)
class PendingTerm:
    """A term a patient of the person has not accepted in its current version (#132)."""

    term_id: UUID
    patient_id: UUID
    patient_name: str
    title: str
    version: int
    body: str


@dataclass(frozen=True, slots=True)
class TermAcceptance:
    """The evidence of an acceptance (#132): the version, the patient, when, and the consent of the registry."""

    sysid: UUID
    term_id: UUID
    version: int
    patient_id: UUID
    accepted_at: datetime
    digest: str
    consent_id: UUID


def portal_info(row: Portal, *, writable: bool) -> PortalInfo:
    return PortalInfo(row.pk, row.name, writable, row.revision)


def link_info(row: PortalLink, recipient_name: str = "") -> LinkInfo:
    return LinkInfo(
        row.pk,
        row.patient_id,
        row.recipient,
        row.guardian_id,
        recipient_name,
        row.status,
        as_utc(row.invited_until) if row.invited_until else None,
        as_utc(row.accepted_at) if row.accepted_at else None,
        as_utc(row.revoked_at) if row.revoked_at else None,
        as_utc(row.created_at),
        row.revision,
        row.status == PortalLink.Status.INVITED
        and row.invited_until is not None
        and row.invited_until <= timezone.now(),
        tuple(row.scopes or ()),
        as_utc(row.authorized_at) if row.authorized_at else None,
        row.revoked_in_portal,
        row.channel,
    )


# ------------------------------------------------------------------------------------ helpers


def _key(value: object, field: str = "idempotency_key") -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 200:
        raise InvalidInput({field: [gettext("Use uma chave de 1 a 200 caracteres.")]})
    return value


def _check_revision(row: Any, expected_revision: object) -> None:
    if type(expected_revision) is not int or expected_revision < 1:
        raise InvalidInput({"expected_revision": [gettext("Informe a revisão inteira do registro.")]})
    if row.revision != expected_revision:
        raise Conflict("stale_revision")


def _portal(actor: Any, *, write: bool = False) -> Portal:
    """The organization's portal: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        found = authorized_queryset(Portal, user=actor, action="read").first()
    except PermissionDenied:
        raise NotFound() from None
    if found is None:
        raise NotFound()
    if write and not _writable(actor, found):
        raise Forbidden()
    return found


def _writable(actor: Any, portal: Portal) -> bool:
    """Whether the actor updates the portal; without the table's ``update`` (a reader's profile), no."""
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        return authorized_queryset(Portal, user=actor, action="update").filter(pk=portal.pk).exists()
    except PermissionDenied:
        return False


def _patient(actor: Any, patient_id: object) -> Any:
    """The patient as the actor reads it, by the patients service (``NotFound`` when unreadable)."""
    from applications.med_patients.service_api import PatientService

    return PatientService().get(actor=actor, patient_id=as_uuid(patient_id, field="patient_id"))


def _names(actor: Any, patient: Any) -> dict[str, str]:
    from applications.med_patients.service_api import PatientService

    names = {"patient": patient.display_name}
    for guardian in PatientService().guardians(actor=actor, patient_id=patient.sysid):
        names[str(guardian.sysid)] = guardian.name
    return names


# What a companion may be authorized to see (#193): never ``act`` (booking, answering, consenting).
COMPANION_SCOPES = ("appointments", "documents", "receipts")
ADULT_AGE = 18


def _adult(patient: Any) -> bool:
    """A patient of 18 or more by the registry's birth date: who may authorize a companion (#193)."""
    if patient.birth_date is None:
        return False
    today = timezone.localdate()
    born = patient.birth_date
    return (today.year - born.year - ((today.month, today.day) < (born.month, born.day))) >= ADULT_AGE


def e164(phone: str) -> str:
    """A number of the registry in E.164 (#191): Brazilian numbers without the country code get +55."""
    digits = "".join(character for character in str(phone or "") if character.isdigit())
    if len(digits) in (10, 11) and not str(phone).strip().startswith("+"):
        digits = "55" + digits
    return f"+{digits}" if 8 <= len(digits) <= 15 and digits[0] != "0" else ""


def phone_ready() -> bool:
    """Whether a phone invitation can go (#191): the Mensagens app active, which delivers by WhatsApp."""
    from skeleton.service_api.registry import service_registry
    from skeleton.system.applications import application_state

    try:
        if not application_state("med_messages")["effective"]:
            return False
    except KeyError:
        return False
    return any(hasattr(cls, "send_access") for cls in service_registry().get("io.medvita.messages", ()))


def _address(email: str, phone: str, channel: str, who: str) -> str:
    """The registry's email or phone (E.164) of the recipient, by the channel chosen."""
    if channel == "phone":
        number = e164(phone)
        if not number:
            raise InvalidInput(
                {"recipient": [gettext("%(who)s não tem telefone no cadastro. Complete-o antes.") % {"who": who}]}
            )
        return number
    if not email:
        raise InvalidInput(
            {"recipient": [gettext("%(who)s não tem e-mail no cadastro. Complete-o antes.") % {"who": who}]}
        )
    return email


def _invitation_email(
    actor: Any, patient: Any, recipient: str, scopes: tuple[str, ...], channel: str = "email"
) -> tuple[str, UUID | None, str]:
    """The registry's email (or phone, #191) of the recipient, the guardian and the kind of link.

    The patient and a legal representative see everything; a guardian who is not the legal
    representative is a companion (#193), only of an adult patient and only with ``scopes``.
    """
    from applications.med_patients.service_api import PatientService

    if recipient == "patient":
        if scopes:
            raise InvalidInput({"scopes": [gettext("O paciente vê tudo no portal.")]})
        return (
            _address(patient.email, patient.phone, channel, gettext("O cadastro do paciente")),
            None,
            (PortalLink.Recipient.PATIENT),
        )
    guardian_id = as_uuid(recipient, field="recipient")
    for guardian in PatientService().guardians(actor=actor, patient_id=patient.sysid):
        if guardian.sysid != guardian_id:
            continue
        if guardian.is_legal_representative:
            if scopes:
                raise InvalidInput({"scopes": [gettext("O representante legal vê tudo no portal.")]})
            kind = PortalLink.Recipient.GUARDIAN
        else:
            if not scopes:
                raise InvalidInput(
                    {"recipient": [gettext("Escolha o que o acompanhante vê, com a autorização do paciente.")]}
                )
            if not _adult(patient):
                raise InvalidInput(
                    {"recipient": [gettext("Só o paciente maior de idade autoriza um acompanhante no portal.")]}
                )
            kind = PortalLink.Recipient.COMPANION
        return _address(guardian.email, guardian.phone, channel, gettext("O responsável")), guardian_id, kind
    raise InvalidInput({"recipient": [gettext("Responsável desconhecido.")]})


def _scopes(value: object) -> tuple[str, ...]:
    if not isinstance(value, tuple | list) or any(item not in COMPANION_SCOPES for item in value):
        raise InvalidInput({"scopes": [gettext("Escolha entre agenda, documentos e recibos.")]})
    return tuple(item for item in COMPANION_SCOPES if item in value)


def _digest(title: str, body: str) -> str:
    import hashlib

    return hashlib.sha256(f"{title}\n\n{body}".encode()).hexdigest()


def _term_text(title: object, body: object) -> tuple[str, str]:
    errors: dict[str, list[str]] = {}
    title = title.strip() if isinstance(title, str) else ""
    body = body.replace("\r\n", "\n").strip() if isinstance(body, str) else ""
    if not 1 <= len(title) <= 160:
        errors["title"] = [gettext("Informe o título, com até 160 caracteres.")]
    if not 1 <= len(body) <= TERM_BODY_LIMIT:
        errors["body"] = [gettext("Escreva o texto do termo, com até 20.000 caracteres.")]
    if errors:
        raise InvalidInput(errors)
    return title, body


def _purposes(actor: Any) -> dict[str, str]:
    from applications.med_patients.service_api import PatientService

    return {item.code: str(item.label) for item in PatientService().consent_purposes(actor=actor)}


def _current(term: PortalTerm) -> PortalTermVersion:
    return PortalTermVersion.objects.get(term=term, number=term.current_version)


def term_info(term: PortalTerm, labels: dict[str, str]) -> TermInfo:
    version = _current(term)
    return TermInfo(
        term.pk,
        term.purpose,
        labels.get(term.purpose, term.purpose),
        version.title,
        version.body,
        version.number,
        term.is_active,
        as_utc(version.created_at),
        term.revision,
    )


def _terms(actor: Any, portal: Portal) -> Any:
    from skeleton.access.policies import authorized_queryset

    return authorized_queryset(PortalTerm, user=actor, action="read").filter(portal=portal)


# ------------------------------------------------------------------------------------ admission


def admit(access_id: UUID, user_id: UUID, subject_ref: UUID) -> None:
    """The core's admission handler: the accepted invitation's link becomes active with the access.

    Runs in ``system_context`` of the organization, in the transaction of the acceptance; raising
    undoes it. A link revoked (or already used) refuses the acceptance.
    """
    row = PortalLink.objects.select_for_update().filter(pk=subject_ref).first()
    if row is None:
        _admit_signup(access_id, subject_ref)
        return
    if row.status != PortalLink.Status.INVITED:
        raise LookupError("The invitation's link is not open.")
    row.status, row.access_id, row.accepted_at = PortalLink.Status.ACTIVE, access_id, timezone.now()
    row.save(update_fields={"status", "access_id", "accepted_at"})


def _admit_signup(access_id: UUID, patient_id: UUID) -> None:
    """A self signup (#192): the core's subject is the patient ``recognize_signup`` found.

    An invitation still open to the patient becomes this access; otherwise a new active link of the
    patient. The core's subject of the link is then the patient (``channel="signup"``).
    """
    portal = Portal.objects.first()
    if portal is None:
        raise LookupError("The portal is not set up.")
    live = (
        PortalLink.objects.select_for_update()
        .filter(patient_id=patient_id, recipient_key="patient", status__in=LIVE)
        .first()
    )
    if live is not None and live.status == PortalLink.Status.ACTIVE:
        raise LookupError("The patient already has an access.")
    now = timezone.now()
    if live is not None:
        live.status, live.access_id, live.accepted_at, live.channel = PortalLink.Status.ACTIVE, access_id, now, "signup"
        live.save(update_fields={"status", "access_id", "accepted_at", "channel"})
        return
    PortalLink(
        sysid=uuid.uuid5(uuid.NAMESPACE_URL, f"med-portal:signup:{portal.organization_id}:{patient_id}:{access_id}"),
        organization_id=portal.organization_id,
        portal=portal,
        patient_id=patient_id,
        recipient=PortalLink.Recipient.PATIENT,
        recipient_key="patient",
        status=PortalLink.Status.ACTIVE,
        access_id=access_id,
        accepted_at=now,
        channel="signup",
    ).save()


def recognize_signup(*, user_id: UUID, email: str, data: dict[str, Any]) -> UUID | None:
    """The recognizer of the core's self signup (#192): the adult patient of the verified email and birth date.

    Runs in the system context of the organization, in the admission's transaction. ``None`` for
    anything else (a minor, who enters through the legal representative's invitation, included),
    so the person sees the core's neutral answer whatever the reason; the patient who already has
    an access is not recognized again.
    """
    from applications.med_patients.service_api import PatientService

    if Portal.objects.first() is None:
        return None
    patients = PatientService()
    patient_id = patients.recognize_portal_patient(actor=None, email=email, birth_date=data.get("birth_date"))
    if patient_id is None or not _adult(patients.summary(actor=None, patient_id=patient_id)):
        return None
    if PortalLink.objects.filter(
        patient_id=patient_id, recipient_key="patient", status=PortalLink.Status.ACTIVE
    ).exists():
        return None
    return patient_id


def portal_patient_ids(*, actor: Any, access_id: UUID) -> tuple[Any, ...]:
    """The resolver of Medvita Core: the patients of the access's active links (``register_portal_patients``).

    A companion's link gives ``(patient, scopes)`` (#193); the patient's and the legal
    representative's, the bare ``sysid``: everything.
    """
    rows = PortalLink.objects.filter(access_id=access_id, status=PortalLink.Status.ACTIVE)
    return tuple(
        (row.patient_id, tuple(row.scopes)) if row.recipient == PortalLink.Recipient.COMPANION else row.patient_id
        for row in rows.order_by("accepted_at", "sysid")[:50]
    )


def _acting(actor: Any) -> Any:
    """The patients the person acts for (scope ``act``): the patient's and the legal representative's links."""
    from applications.med_patients.service_api import PatientService

    return PatientService().portal_patients(actor=actor, scope="act")


# ------------------------------------------------------------------------------------ service


class PortalService(ServiceAPI):
    """The patient portal: who is invited for which patient, and what the person sees inside the portal."""

    app_label = APP_LABEL
    # #191: the messages of a phone invitation, found by the Mensagens app in the service registry.
    link_messages = (
        (
            "med_portal.phone_invitation",
            "Convite para o portal do paciente",
            "A clínica convidou você para o portal do paciente. Para entrar, acesse: {link}",
            "med_patients.contact",
        ),
        (
            "med_portal.phone_code",
            "Código de acesso ao portal do paciente",
            "Seu código de acesso ao portal do paciente é {codigo}. Não o informe a ninguém.",
            "med_patients.contact",
            "codigo",
        ),
    )

    # ---------------------------------------------------------------- portal

    @service_method(read_only=False, since="0.4.0")
    def setup(
        self,
        *,
        actor: Any,
        writer_group_ids: tuple[UUID, ...] = (),
        reader_group_ids: tuple[UUID, ...] = (),
        idempotency_key: str,
    ) -> PortalInfo:
        """Create the organization's portal and share it with groups.

        Turning the core's portal on (Pessoas externas) stays with who manages external people.
        Autorização: a capacidade ``access.manage`` e ``create`` na tabela do portal.
        Erros: Forbidden; InvalidInput para chave ou grupos inválidos; Conflict("already_set_up") se já
        existe um portal criado com outra chave.
        Efeitos: cria o portal e concede leitura (e alteração aos escritores) aos grupos. A mesma chave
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
        if not has_table_permission(Portal, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-portal:portal:{organization}:{idempotency_key}")
        existing = Portal.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up")
            return portal_info(existing, writable=True)
        portal = Portal(
            sysid=sysid, organization_id=organization, owner_id=actor.pk, visibility="private", name=gettext("Portal")
        )
        portal.save()
        for group, actions in groups.items():
            for action in actions:
                access.grant_record_access(
                    actor=actor, table_key=PORTAL_TABLE, record_id=portal.pk, action=action, group_id=group
                )
        return portal_info(portal, writable=True)

    @service_method(read_only=True, since="0.4.0")
    def portal(self, *, actor: Any) -> PortalInfo:
        """The organization's portal, and whether the actor writes it.

        Autorização: leitura do portal.
        Erros: NotFound sem portal legível (inclusive antes do ``setup``).
        Efeitos: nenhum.
        """
        row = _portal(actor)
        return portal_info(row, writable=_writable(actor, row))

    @service_method(read_only=True, since="0.4.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has the portal, for the clinic setup assistant.

        Autorização: nenhuma além do contexto (só diz se existe).
        Erros: nenhum além do contrato.
        Efeitos: nenhum.
        """
        return Portal.objects.exists()

    @service_method(read_only=True, since="0.6.0")
    def is_in_use(self, *, actor: Any) -> bool:
        """Whether patients enter the portal: it is set up and somebody was already invited or signed up (#227).

        The core has no read of its own switch of the portal (Pessoas externas), but it refuses an
        invitation while it is off: a link is the proof that it was on.
        Autorização: nenhuma além do contexto (só diz se existe).
        Erros: nenhum além do contrato.
        Efeitos: nenhum.
        """
        return Portal.objects.exists() and PortalLink.objects.exists()

    # ---------------------------------------------------------------- links

    @service_method(read_only=True, since="0.4.0")
    def links_for_patient(self, *, actor: Any, patient_id: UUID) -> tuple[LinkInfo, ...]:
        """The links of a patient, newest first, with the recipient's name of the registry.

        Autorização: leitura do portal e do cadastro do paciente.
        Erros: NotFound para portal ou paciente ilegível.
        Efeitos: nenhum.
        """
        from skeleton.access.policies import authorized_queryset

        portal = _portal(actor)
        patient = _patient(actor, patient_id)
        names = _names(actor, patient)
        rows = authorized_queryset(PortalLink, user=actor, action="read").filter(
            portal=portal, patient_id=patient.sysid
        )
        return tuple(
            link_info(row, names.get(row.recipient_key, "")) for row in rows.order_by("-created_at", "sysid")[:20]
        )

    @service_method(read_only=False, since="0.4.0")
    def invite(
        self,
        *,
        actor: Any,
        patient_id: UUID,
        recipient: str,
        idempotency_key: str,
        scopes: tuple[str, ...] = (),
        channel: str = "email",
    ) -> LinkInfo:
        """Invite the patient, a legal representative or a companion to the portal by the email of the registry.

        With ``channel="phone"`` (#191, desde 0.4.0), by the registry's phone instead: the core sends
        the link and, on the invitation page, a one-time code, delivered by WhatsApp through the
        Mensagens app; only who confirms the number is admitted. Never a number typed here.

        ``recipient`` is ``"patient"`` or the ``sysid`` of a guardian. A guardian marked as legal
        representative sees everything; any other guardian is a companion (#193): the adult patient
        authorized them at the clinic, and ``scopes`` (of ``COMPANION_SCOPES``) say what they see.
        An invitation still open for the same recipient is sent again (the core revokes the old one).
        Autorização: alteração do portal e do cadastro do paciente.
        Erros: NotFound para portal ou paciente ilegível; Forbidden se só lê o portal ou o cadastro;
        InvalidInput sem e-mail (ou telefone) no cadastro, canal desconhecido, telefone sem o app
        Mensagens ativo, para acompanhante sem escopos ou de paciente menor,
        escopo desconhecido ou paciente que não está ativo; Conflict("already_active") se o destinatário já tem acesso;
        Conflict("external_disabled") com o portal do núcleo desligado.
        Efeitos: grava a ligação (convidado) e o convite do núcleo, que manda o e-mail com o link. A
        mesma chave devolve a ligação já convidada, sem novo e-mail.
        """
        from skeleton.service_api.external import ExternalAccessService
        from skeleton.tenancy.context import current_context

        portal = _portal(actor, write=True)
        key = _key(idempotency_key)
        if not isinstance(recipient, str) or not recipient:
            raise InvalidInput({"recipient": [gettext("Escolha quem recebe o convite.")]})
        patient = _patient(actor, patient_id)
        if not patient.writable:
            raise Forbidden()
        if patient.status != "active" or patient.anonymized_at or patient.processing_restricted:
            raise InvalidInput({"patient_id": [gettext("Só paciente ativo recebe convite para o portal.")]})
        chosen = _scopes(scopes)
        if channel not in ("email", "phone"):
            raise InvalidInput({"channel": [gettext("Escolha e-mail ou WhatsApp.")]})
        if channel == "phone" and not phone_ready():
            raise InvalidInput({"channel": [gettext("O convite pelo WhatsApp pede o aplicativo Mensagens ativo.")]})
        address, guardian_id, kind = _invitation_email(actor, patient, recipient, chosen, channel)
        recipient_key = "patient" if guardian_id is None else str(guardian_id)
        names = _names(actor, patient)
        live = (
            PortalLink.objects.select_for_update()
            .filter(patient_id=patient.sysid, recipient_key=recipient_key, status__in=LIVE)
            .first()
        )
        if live is not None and live.status == PortalLink.Status.ACTIVE:
            raise Conflict("already_active", gettext("Este destinatário já tem acesso ao portal."))
        organization = current_context().organization_id
        row = live or PortalLink(
            sysid=uuid.uuid5(
                uuid.NAMESPACE_URL, f"med-portal:link:{organization}:{patient.sysid}:{recipient_key}:{key}"
            ),
            organization_id=organization,
            portal=portal,
            patient_id=patient.sysid,
            recipient=kind,
            guardian_id=guardian_id,
            recipient_key=recipient_key,
            scopes=list(chosen),
            authorized_by=actor.pk if chosen else None,
            authorized_at=timezone.now() if chosen else None,
            channel=channel,
        )
        if live is not None and live.recipient != kind:
            raise Conflict("recipient_changed", gettext("O convite aberto é de outro tipo. Cancele-o antes."))
        if live is not None and tuple(live.scopes or ()) != chosen:
            raise Conflict("scopes_changed", gettext("O convite aberto tem outros escopos. Cancele-o antes."))
        contact = {"phone": address} if channel == "phone" else {"email": address}
        invitation = ExternalAccessService().invite(
            actor=actor, app_label=APP_LABEL, subject_ref=row.pk, idempotency_key=f"{row.pk}:{key}", **contact
        )
        row.invitation_id, row.invitation_revision = invitation.sysid, invitation.revision
        row.invited_until, row.channel = invitation.expires_at, channel
        if live is None:
            row.save()
        else:
            row.save(update_fields={"invitation_id", "invitation_revision", "invited_until", "channel"})
        return link_info(row, names.get(recipient_key, ""))

    @service_method(read_only=False, since="0.4.0")
    def revoke(self, *, actor: Any, link_id: UUID, expected_revision: int) -> LinkInfo:
        """Revoke a link: the patient leaves the person's portal on the next request; nothing is deleted.

        An open invitation is revoked in the core; when the person has no other active link, the
        core's access is revoked too.
        Autorização: alteração do portal e do cadastro do paciente.
        Erros: NotFound; Forbidden se só lê; Conflict("stale_revision"); Conflict("not_live") para
        ligação já revogada.
        Efeitos: grava a ligação como revogada e revoga o convite ou o acesso no núcleo.
        """
        from skeleton.access.policies import authorized_queryset
        from skeleton.service_api.external import ExternalAccessService

        portal = _portal(actor, write=True)
        row = (
            authorized_queryset(PortalLink, user=actor, action="read")
            .select_for_update()
            .filter(pk=as_uuid(link_id, field="link_id"), portal=portal)
            .first()
        )
        if row is None:
            raise NotFound()
        patient = _patient(actor, row.patient_id)
        if not patient.writable:
            raise Forbidden()
        _check_revision(row, expected_revision)
        if row.status not in LIVE:
            raise Conflict("not_live", gettext("Esta ligação já foi revogada."))
        external = ExternalAccessService()
        if row.status == PortalLink.Status.INVITED:
            try:
                external.revoke_invitation(
                    actor=actor, invitation_id=row.invitation_id, expected_revision=row.invitation_revision
                )
            except (NotFound, Conflict):
                pass  # Accepted, revoked or resent meanwhile: the handler refuses a revoked link anyway.
        elif (
            not PortalLink.objects.filter(access_id=row.access_id, status=PortalLink.Status.ACTIVE)
            .exclude(pk=row.pk)
            .exists()
        ):
            # The core's subject of a self signup's link is the patient (#192); of an invitation's, the link.
            subject = row.patient_id if row.channel == "signup" else row.pk
            access = external.access_for(actor=actor, app_label=APP_LABEL, subject_ref=subject)
            if access is not None and access.is_active:
                external.revoke(actor=actor, access_id=access.sysid, expected_revision=access.revision)
        row.status, row.revoked_at, row.revoked_by = PortalLink.Status.REVOKED, timezone.now(), actor.pk
        row.save(update_fields={"status", "revoked_at", "revoked_by"})
        return link_info(row, _names(actor, patient).get(row.recipient_key, ""))

    # ---------------------------------------------------------------- terms (#132)

    @service_method(read_only=True, since="0.4.0")
    def terms(self, *, actor: Any) -> tuple[TermInfo, ...]:
        """The terms of the portal, by title, each with the text of its current version.

        Autorização: leitura do portal.
        Erros: NotFound sem portal legível.
        Efeitos: nenhum.
        """
        portal = _portal(actor)
        labels = _purposes(actor)
        return tuple(term_info(row, labels) for row in _terms(actor, portal).order_by("title", "sysid"))

    @service_method(read_only=False, since="0.4.0")
    def create_term(self, *, actor: Any, purpose: str, title: str, body: str, idempotency_key: str) -> TermInfo:
        """A term the portal asks the patient to accept, for one consent purpose of the registry; version 1.

        Autorização: alteração no portal.
        Erros: NotFound sem portal; Forbidden para quem só lê; InvalidInput para finalidade, título, texto
        ou chave; Conflict("term_exists") quando a finalidade já tem termo.
        Efeitos: grava o termo e a versão 1. A mesma chave devolve o mesmo termo.
        """
        portal = _portal(actor, write=True)
        key = _key(idempotency_key)
        labels = _purposes(actor)
        if not isinstance(purpose, str) or purpose not in labels:
            raise InvalidInput({"purpose": [gettext("Escolha uma finalidade de consentimento do cadastro.")]})
        title, body = _term_text(title, body)
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-portal:term:{portal.pk}:{key}")
        existing = PortalTerm.objects.filter(pk=sysid).first()
        if existing is not None:
            return term_info(existing, labels)
        if PortalTerm.objects.filter(purpose=purpose).exists():
            raise Conflict("term_exists")
        term = PortalTerm(
            sysid=sysid, organization_id=portal.organization_id, portal=portal, purpose=purpose, title=title
        )
        term.save()
        PortalTermVersion(
            organization_id=portal.organization_id,
            term=term,
            number=1,
            title=title,
            body=body,
            digest=_digest(title, body),
        ).save()
        return term_info(term, labels)

    @service_method(read_only=False, since="0.4.0")
    def publish_term_version(
        self, *, actor: Any, term_id: UUID, title: str, body: str, expected_revision: int
    ) -> TermInfo:
        """A new version of the term's text: every patient is asked to accept it again in the portal.

        The same text as the current version changes nothing.
        Autorização: alteração no portal.
        Erros: NotFound para termo inexistente ou ilegível; Forbidden para quem só lê; InvalidInput para
        título ou texto; Conflict("stale_revision").
        Efeitos: grava a versão nova e a torna a atual.
        """
        portal = _portal(actor, write=True)
        term = _terms(actor, portal).select_for_update().filter(pk=as_uuid(term_id, field="term_id")).first()
        if term is None:
            raise NotFound()
        _check_revision(term, expected_revision)
        title, body = _term_text(title, body)
        labels = _purposes(actor)
        if _current(term).digest == _digest(title, body):
            return term_info(term, labels)
        number = term.current_version + 1
        PortalTermVersion(
            organization_id=term.organization_id,
            term=term,
            number=number,
            title=title,
            body=body,
            digest=_digest(title, body),
        ).save()
        term.current_version, term.title = number, title
        term.save()
        return term_info(term, labels)

    @service_method(read_only=False, since="0.4.0")
    def set_term_active(self, *, actor: Any, term_id: UUID, is_active: bool, expected_revision: int) -> TermInfo:
        """Turn a term off (the portal stops asking for it) or on again; the acceptances stay.

        Autorização: alteração no portal.
        Erros: NotFound; Forbidden para quem só lê; InvalidInput; Conflict("stale_revision").
        Efeitos: muda a situação do termo.
        """
        portal = _portal(actor, write=True)
        term = _terms(actor, portal).select_for_update().filter(pk=as_uuid(term_id, field="term_id")).first()
        if term is None:
            raise NotFound()
        if type(is_active) is not bool:
            raise InvalidInput({"is_active": [gettext("Informe se o termo fica ativo.")]})
        _check_revision(term, expected_revision)
        if term.is_active != is_active:
            term.is_active = is_active
            term.save()
        return term_info(term, _purposes(actor))

    @service_method(read_only=True, since="0.4.0", allow_external=True)
    def terms_to_accept(self, *, actor: Any) -> tuple[PendingTerm, ...]:
        """The active terms each patient of the person has not accepted in the current version.

        Autorização: só no portal, pela ligação desta app.
        Erros: Forbidden fora do portal; NotFound sem acesso externo ativo.
        Efeitos: nenhum.
        """
        patients = _acting(actor)
        if not patients:
            return ()
        terms = list(PortalTerm.objects.filter(is_active=True).order_by("title", "sysid"))
        versions = {(row.term_id, row.number): row for row in PortalTermVersion.objects.filter(term__in=terms)}
        accepted = set(
            PortalTermAcceptance.objects.filter(
                patient_id__in=[item.sysid for item in patients],
                version__in=[versions[(t.pk, t.current_version)] for t in terms],
            ).values_list("version__term_id", "patient_id")
        )
        return tuple(
            PendingTerm(term.pk, patient.sysid, patient.display_name, version.title, version.number, version.body)
            for patient in patients
            for term in terms
            if (term.pk, patient.sysid) not in accepted
            for version in (versions[(term.pk, term.current_version)],)
        )

    @service_method(read_only=False, since="0.4.0", allow_external=True)
    def accept_term(self, *, actor: Any, term_id: UUID, patient_id: UUID, version: int) -> TermAcceptance:
        """Accept, for a patient of the person, the version of the term the page showed; the registry records the consent.

        ``version`` is the one the person read: a term changed since then is refused, so nobody
        accepts a text they did not see. Accepting again returns the same evidence.
        Autorização: só no portal, pela ligação desta app.
        Erros: Forbidden fora do portal; NotFound para termo inativo, inexistente ou paciente não ligado;
        Conflict("term_changed"); os conflitos do cadastro ("anonymized", "processing_restricted").
        Efeitos: grava a evidência do aceite e o consentimento do cadastro (``collected_via="portal"``).
        """
        from applications.med_patients.service_api import PatientService
        from skeleton.service_api.external import ExternalAccessService

        pk = as_uuid(patient_id, field="patient_id")
        if pk not in {item.sysid for item in _acting(actor)}:
            raise NotFound()
        term = (
            PortalTerm.objects.select_for_update().filter(pk=as_uuid(term_id, field="term_id"), is_active=True).first()
        )
        if term is None:
            raise NotFound()
        if type(version) is not int or version != term.current_version:
            raise Conflict("term_changed")
        current = _current(term)
        existing = PortalTermAcceptance.objects.filter(version=current, patient_id=pk).first()
        if existing is not None:
            return _acceptance(existing, term)
        access = ExternalAccessService().me(actor=actor)
        row = PortalTermAcceptance(
            organization_id=term.organization_id,
            version=current,
            patient_id=pk,
            access_id=access.sysid,
            user_id=actor.pk,
            digest=current.digest,
            accepted_at=timezone.now(),
            consent_id=uuid.uuid4(),
        )
        consent = PatientService().grant_consent_in_portal(
            actor=actor,
            patient_id=pk,
            purpose=term.purpose,
            term_version=str(current.number),
            evidence_note=gettext("Aceite no Portal do paciente, registro %(record)s.") % {"record": row.sysid},
        )
        row.consent_id = consent.sysid
        row.save()
        return _acceptance(row, term)

    # ---------------------------------------------------------------- inside the portal

    @service_method(read_only=True, since="0.4.0", allow_external=True)
    def my_patients(self, *, actor: Any, with_relationship: bool = False) -> tuple[PortalPatient, ...]:
        """The patients the person of the portal acts for: the ones of their active links.

        ``with_relationship`` (since 0.6.0) also reads what the legal representative is to each patient
        in the registry, one read per represented patient.
        Autorização: só no portal, pela ligação desta app (``register_portal_patients``).
        Erros: Forbidden fora do portal; NotFound sem acesso externo ativo.
        Efeitos: nenhum.
        """
        from applications.med_patients.service_api import PORTAL_SCOPES, PatientService
        from skeleton.service_api.external import ExternalAccessService

        access = ExternalAccessService().me(actor=actor)
        scopes: dict[UUID, set[str]] = {}
        mine: set[UUID] = set()
        guardians: dict[UUID, UUID] = {}
        for row in PortalLink.objects.filter(access_id=access.sysid, status=PortalLink.Status.ACTIVE):
            seen = set(row.scopes) if row.recipient == PortalLink.Recipient.COMPANION else set(PORTAL_SCOPES)
            scopes.setdefault(row.patient_id, set()).update(seen)
            if row.recipient == PortalLink.Recipient.PATIENT:
                mine.add(row.patient_id)
            elif row.recipient == PortalLink.Recipient.GUARDIAN and row.guardian_id:
                guardians[row.patient_id] = row.guardian_id
        relationships: dict[UUID, str] = {}
        if with_relationship:
            for patient_id in set(guardians) - mine:
                try:
                    found = PatientService().portal_guardians(actor=actor, patient_id=patient_id)
                except NotFound:
                    continue
                relationships[patient_id] = next(
                    (item.relationship for item in found if item.sysid == guardians[patient_id]), ""
                )
        return tuple(
            PortalPatient(
                row.sysid,
                row.code,
                row.display_name,
                row.birth_date,
                tuple(item for item in PORTAL_SCOPES if item in scopes.get(row.sysid, ())),
                row.sysid in mine,
                relationships.get(row.sysid, ""),
            )
            for row in PatientService().portal_patients(actor=actor)
        )

    @service_method(read_only=False, since="0.6.0", allow_external=True)
    def change_link(self, *, actor: Any, appointment_id: UUID) -> ChangeLink:
        """The person's way to the page that moves or cancels a future appointment (#227), for 30 minutes.

        The agenda moves and cancels for the patient only from a public link the app checked
        (``SchedulingService.reschedule_by_patient`` and ``cancel_by_patient``); this one hangs from the
        person's own active link, which the page checks again.
        Autorização: só no portal, pelo vínculo do paciente com o escopo ``act`` (agir por ele).
        Erros: Forbidden fora do portal; NotFound para consulta de paciente por quem a pessoa não age;
        Conflict("not_changeable") para consulta que já começou, encerrada ou cancelada.
        Efeitos: emite um link público de uma resposta, válido por 30 minutos.
        """
        from applications.med_scheduling.service_api import SchedulingService
        from skeleton.service_api.external import ExternalAccessService
        from skeleton.service_api.public_links import PublicLinkService

        pk = as_uuid(appointment_id, field="appointment_id")
        patients = {item.sysid for item in _acting(actor)}
        rows = SchedulingService().portal_appointments(actor=actor) if patients else ()
        found = next((row for row in rows if row.sysid == pk and row.patient_id in patients), None)
        if found is None:
            raise NotFound()
        now = timezone.now()
        if found.status not in CHANGEABLE or found.starts_at <= now:
            raise Conflict("not_changeable")
        access = ExternalAccessService().me(actor=actor)
        link = (
            PortalLink.objects.filter(
                access_id=access.sysid, patient_id=found.patient_id, status=PortalLink.Status.ACTIVE
            )
            .exclude(recipient=PortalLink.Recipient.COMPANION)
            .first()
        )
        if link is None:
            raise NotFound()
        issued = PublicLinkService().issue(
            actor=actor,
            scope=CHANGE_SCOPE,
            table_key=LINK_TABLE,
            record_id=link.pk,
            expires_at=min(now + timedelta(minutes=CHANGE_MINUTES), found.starts_at),
            max_uses=1,
        )
        return ChangeLink(issued.url or issued.path, issued.expires_at)

    @service_method(read_only=True, since="0.4.0", allow_external=True)
    def portal_companions(self, *, actor: Any) -> tuple[LinkInfo, ...]:
        """In the portal (#193): the companions of the patients the person acts for, invited or active.

        Autorização: só no portal, pelo vínculo do paciente com o escopo ``act`` (o paciente ou o representante).
        Erros: Forbidden fora do portal; NotFound sem acesso externo ativo.
        Efeitos: nenhum.
        """
        from applications.med_patients.service_api import PatientService

        patients = {item.sysid for item in _acting(actor)}
        if not patients:
            return ()
        rows = list(
            PortalLink.objects.filter(
                patient_id__in=patients, recipient=PortalLink.Recipient.COMPANION, status__in=LIVE
            ).order_by("created_at", "sysid")[:20]
        )
        names: dict[UUID, dict[str, str]] = {}
        for row in rows:
            if row.patient_id not in names:
                names[row.patient_id] = {
                    str(item.sysid): item.name
                    for item in PatientService().portal_guardians(actor=actor, patient_id=row.patient_id)
                }
        return tuple(link_info(row, names[row.patient_id].get(row.recipient_key, "")) for row in rows)

    @service_method(read_only=False, since="0.4.0", allow_external=True)
    def revoke_companion(self, *, actor: Any, link_id: UUID) -> LinkInfo:
        """In the portal (#193): the patient (or the legal representative) takes the companion out.

        The companion loses the patient on the next request; the core's access of the companion
        stays until the clinic revokes it, with no patient to show.
        Autorização: só no portal, pelo vínculo do paciente com o escopo ``act``.
        Erros: Forbidden fora do portal; NotFound para ligação que não é de acompanhante de um
        paciente da pessoa; Conflict("not_live") para ligação já revogada.
        Efeitos: grava a ligação como revogada pelo paciente.
        """
        patients = {item.sysid for item in _acting(actor)}
        row = (
            PortalLink.objects.select_for_update()
            .filter(
                pk=as_uuid(link_id, field="link_id"),
                patient_id__in=patients,
                recipient=PortalLink.Recipient.COMPANION,
            )
            .first()
        )
        if row is None:
            raise NotFound()
        if row.status not in LIVE:
            raise Conflict("not_live", gettext("Esta ligação já foi revogada."))
        row.status, row.revoked_at, row.revoked_in_portal = PortalLink.Status.REVOKED, timezone.now(), True
        row.save(update_fields={"status", "revoked_at", "revoked_in_portal"})
        return link_info(row)


def _acceptance(row: PortalTermAcceptance, term: PortalTerm) -> TermAcceptance:
    return TermAcceptance(
        row.pk, term.pk, row.version.number, row.patient_id, as_utc(row.accepted_at), row.digest, row.consent_id
    )
