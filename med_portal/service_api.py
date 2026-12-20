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
from datetime import date, datetime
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

from .models import Portal, PortalLink

APP_LABEL = "med_portal"
PORTAL_TABLE = "med_portal.portal"
LIVE = (PortalLink.Status.INVITED, PortalLink.Status.ACTIVE)

__all__ = ["LinkInfo", "PortalInfo", "PortalPatient", "PortalService"]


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
    invited_until: datetime
    accepted_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime
    revision: int
    expired: bool


@dataclass(frozen=True, slots=True)
class PortalPatient:
    """What the portal shows of a patient of the person: never contacts or documents."""

    sysid: UUID
    code: str
    display_name: str
    birth_date: date | None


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
        as_utc(row.invited_until),
        as_utc(row.accepted_at) if row.accepted_at else None,
        as_utc(row.revoked_at) if row.revoked_at else None,
        as_utc(row.created_at),
        row.revision,
        row.status == PortalLink.Status.INVITED and row.invited_until <= timezone.now(),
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


def _invitation_email(actor: Any, patient: Any, recipient: str) -> tuple[str, UUID | None]:
    """The registry's email of the recipient: the patient's, or a legal representative's."""
    from applications.med_patients.service_api import PatientService

    if recipient == "patient":
        if not patient.email:
            raise InvalidInput({"recipient": [gettext("O cadastro do paciente não tem e-mail. Complete-o antes.")]})
        return patient.email, None
    guardian_id = as_uuid(recipient, field="recipient")
    for guardian in PatientService().guardians(actor=actor, patient_id=patient.sysid):
        if guardian.sysid != guardian_id:
            continue
        if not guardian.is_legal_representative:
            raise InvalidInput({"recipient": [gettext("Só o representante legal recebe convite para o portal.")]})
        if not guardian.email:
            raise InvalidInput({"recipient": [gettext("O responsável não tem e-mail no cadastro. Complete-o antes.")]})
        return guardian.email, guardian_id
    raise InvalidInput({"recipient": [gettext("Responsável desconhecido.")]})


# ------------------------------------------------------------------------------------ admission


def admit(access_id: UUID, user_id: UUID, subject_ref: UUID) -> None:
    """The core's admission handler: the accepted invitation's link becomes active with the access.

    Runs in ``system_context`` of the organization, in the transaction of the acceptance; raising
    undoes it. A link revoked (or already used) refuses the acceptance.
    """
    row = PortalLink.objects.select_for_update().filter(pk=subject_ref).first()
    if row is None or row.status != PortalLink.Status.INVITED:
        raise LookupError("The invitation's link is not open.")
    row.status, row.access_id, row.accepted_at = PortalLink.Status.ACTIVE, access_id, timezone.now()
    row.save(update_fields={"status", "access_id", "accepted_at"})


def portal_patient_ids(*, actor: Any, access_id: UUID) -> tuple[UUID, ...]:
    """The resolver of Medvita Core: the patients of the access's active links (``register_portal_patients``)."""
    rows = PortalLink.objects.filter(access_id=access_id, status=PortalLink.Status.ACTIVE)
    return tuple(rows.order_by("accepted_at", "sysid").values_list("patient_id", flat=True)[:50])


# ------------------------------------------------------------------------------------ service


class PortalService(ServiceAPI):
    """The patient portal: who is invited for which patient, and what the person sees inside the portal."""

    app_label = APP_LABEL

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
    def invite(self, *, actor: Any, patient_id: UUID, recipient: str, idempotency_key: str) -> LinkInfo:
        """Invite the patient, or a legal representative, to the portal by the email of the registry.

        ``recipient`` is ``"patient"`` or the ``sysid`` of a guardian marked as legal representative.
        An invitation still open for the same recipient is sent again (the core revokes the old one).
        Autorização: alteração do portal e do cadastro do paciente.
        Erros: NotFound para portal ou paciente ilegível; Forbidden se só lê o portal ou o cadastro;
        InvalidInput sem e-mail no cadastro, para responsável que não é representante legal ou
        paciente que não está ativo; Conflict("already_active") se o destinatário já tem acesso;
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
        email, guardian_id = _invitation_email(actor, patient, recipient)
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
            recipient=PortalLink.Recipient.PATIENT if guardian_id is None else PortalLink.Recipient.GUARDIAN,
            guardian_id=guardian_id,
            recipient_key=recipient_key,
        )
        invitation = ExternalAccessService().invite(
            actor=actor, email=email, app_label=APP_LABEL, subject_ref=row.pk, idempotency_key=f"{row.pk}:{key}"
        )
        row.invitation_id, row.invitation_revision = invitation.sysid, invitation.revision
        row.invited_until = invitation.expires_at
        if live is None:
            row.save()
        else:
            row.save(update_fields={"invitation_id", "invitation_revision", "invited_until"})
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
            access = external.access_for(actor=actor, app_label=APP_LABEL, subject_ref=row.pk)
            if access is not None and access.is_active:
                external.revoke(actor=actor, access_id=access.sysid, expected_revision=access.revision)
        row.status, row.revoked_at = PortalLink.Status.REVOKED, timezone.now()
        row.save(update_fields={"status", "revoked_at"})
        return link_info(row, _names(actor, patient).get(row.recipient_key, ""))

    # ---------------------------------------------------------------- inside the portal

    @service_method(read_only=True, since="0.4.0", allow_external=True)
    def my_patients(self, *, actor: Any) -> tuple[PortalPatient, ...]:
        """The patients the person of the portal acts for: the ones of their active links.

        Autorização: só no portal, pela ligação desta app (``register_portal_patients``).
        Erros: Forbidden fora do portal; NotFound sem acesso externo ativo.
        Efeitos: nenhum.
        """
        from applications.med_patients.service_api import PatientService

        return tuple(
            PortalPatient(row.sysid, row.code, row.display_name, row.birth_date)
            for row in PatientService().portal_patients(actor=actor)
        )
