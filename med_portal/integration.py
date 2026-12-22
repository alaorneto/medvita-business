"""How the patient portal plugs into the core and Medvita Core: the admission, the patients' resolver, the slots of the portal's home and the patient's panel."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.utils.translation import gettext, gettext_lazy

from skeleton.system.slots import Slot

APP_LABEL = "med_portal"
HOME_TASKS = "med_portal.home_tasks"
HOME_LINKS = "med_portal.home_links"
# The states of a link in the base's five tones; "expired" is an invitation past its validity.
LINK_STATUS = "med_portal.link"
DOCUMENT_STATUS = "med_portal.document"


def patient_panel(*, actor: Any, patient_id: UUID, request: Any = None) -> dict[str, Any] | None:
    """Panel "Portal do paciente" of the patient page: the links and, for who writes, the invitations.

    Hidden for who does not read the portal. The recipients offered are the patient and the
    guardians marked as legal representative; one without email in the registry is shown with
    the reason, never invited. For an adult patient, the other guardians are offered as
    companions (#193), with what each will see, chosen with the patient's authorization.
    """
    from applications.med_patients.service_api import PatientService
    from skeleton.service_api import NotFound

    from .service_api import COMPANION_SCOPES, PortalService, _adult, e164, phone_ready

    service = PortalService()
    try:
        portal = service.portal(actor=actor)
        links = service.links_for_patient(actor=actor, patient_id=patient_id)
        patient = PatientService().get(actor=actor, patient_id=patient_id)
        guardians = PatientService().guardians(actor=actor, patient_id=patient_id)
    except NotFound:
        return None
    active = {_key(link) for link in links if link.status == "active"}
    invited = {_key(link) for link in links if link.status == "invited"}
    writable = portal.writable and patient.writable and patient.status == "active"
    by_phone = phone_ready()
    recipients: list[tuple[Any, ...]] = [
        (
            "patient",
            patient.display_name,
            gettext("Paciente"),
            bool(patient.email),
            by_phone and bool(e164(patient.phone)),
            False,
        )
    ]
    adult = _adult(patient)
    recipients += [
        (
            str(guardian.sysid),
            guardian.name,
            gettext("Representante legal") if guardian.is_legal_representative else gettext("Acompanhante"),
            bool(guardian.email),
            by_phone and bool(e164(guardian.phone)),
            not guardian.is_legal_representative,
        )
        for guardian in guardians
        if guardian.is_legal_representative or adult
    ]
    offers = [
        {
            "value": value,
            "name": name,
            "role": role,
            "has_email": has_email,
            "has_phone": has_phone,
            "again": value in invited,
            "companion": companion,
        }
        for value, name, role, has_email, has_phone, companion in recipients
        if value not in active
    ]
    roles = {
        "patient": gettext("Paciente"),
        "guardian": gettext("Representante legal"),
        "companion": gettext("Acompanhante"),
    }
    if not links and not (writable and offers):
        return None
    return {
        "rows": [(link, "expired" if link.expired else link.status, roles[link.recipient]) for link in links],
        "offers": offers if writable else [],
        "writable": writable,
        "patient_id": patient_id,
        "status_domain": LINK_STATUS,
        "companion_scopes": [(scope, SCOPE_LABELS[scope]) for scope in COMPANION_SCOPES],
        "by_phone": by_phone,
    }


SCOPE_LABELS = {
    "appointments": gettext_lazy("Agenda"),
    "documents": gettext_lazy("Documentos"),
    "receipts": gettext_lazy("Recibos"),
}


def _key(link: Any) -> str:
    return "patient" if link.guardian_id is None else str(link.guardian_id)


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        SlotContribution(
            slot="med_patients.summary",
            name="med_portal.access_panel",
            owner_app=APP_LABEL,
            label=gettext_lazy("Portal do paciente"),
            order=60,
            context=patient_panel,
            template="med_portal/_patient_panel.html",
        ),
    )


# What the other apps put on the portal's home, by the slot's name only, with no dependency on this app
# nor this one on them (docs/service-api.md has the contract of each).
HOME_SLOTS = (
    # What is left to do (#227): rows of the core's action list, which the page merges in one list.
    Slot(
        name=HOME_TASKS,
        owner_app=APP_LABEL,
        kind="panel",
        subject=("organization_id",),
        label=gettext_lazy("O que falta fazer"),
        description=gettext_lazy(
            "Linhas da lista do que a pessoa tem a fazer no portal: pagar, responder, entrar na sala."
        ),
        audience="external",
        limit=12,
    ),
    # A page of the app in the portal (#227): a card with a title and a sentence.
    Slot(
        name=HOME_LINKS,
        owner_app=APP_LABEL,
        kind="highlight",
        subject=("organization_id",),
        label=gettext_lazy("Outros serviços do portal"),
        description=gettext_lazy("Cartões que levam às páginas de outros aplicativos no portal do paciente."),
        audience="external",
        limit=12,
    ),
    # A box of the app's own (#47), for what is neither a task nor a page.
    Slot(
        name="med_portal.home_panels",
        owner_app=APP_LABEL,
        kind="panel",
        subject=("organization_id",),
        label=gettext_lazy("Painéis do portal"),
        description=gettext_lazy("Quadros na página inicial do portal do paciente, depois do que falta fazer."),
        audience="external",
        limit=8,
    ),
)


def register_all() -> None:
    """Called in ``ready()``: the admission, the resolver, the notices, the states, the public page and the slots."""
    from applications.med_patients.service_api import register_portal_patients
    from skeleton.service_api.external import (
        register_external_admission,
        register_external_signup,
        register_portal_card,
    )
    from skeleton.service_api.public_links import register_public_link
    from skeleton.system.slots import contribute, declare_slot
    from skeleton.web.vocabulary import register_status

    from . import jobs
    from .change import change
    from .forms import SignupForm
    from .notices import register_notices
    from .phone import register_phone_channel
    from .service_api import CHANGE_SCOPE, admit, portal_patient_ids, recognize_signup

    register_external_admission(APP_LABEL, admit)
    register_portal_patients("med_portal.links", portal_patient_ids)
    register_notices()
    jobs.register()
    register_phone_channel()
    register_external_signup(APP_LABEL, form=SignupForm, recognizer=recognize_signup)
    register_status(
        LINK_STATUS,
        {
            "invited": (gettext_lazy("Convidado"), "brand"),
            "expired": (gettext_lazy("Convite vencido"), "warning"),
            "active": (gettext_lazy("Com acesso"), "success"),
            "revoked": (gettext_lazy("Revogado"), "neutral"),
        },
    )
    # #198: a document of the portal whose PDF the professional signed.
    register_status(DOCUMENT_STATUS, {"signed": (gettext_lazy("Assinado"), "success")})
    register_public_link(f"{APP_LABEL}.{CHANGE_SCOPE}", change)
    register_portal_card(APP_LABEL, description=gettext_lazy("Consultas, documentos e recibos"), icon="calendar")
    for contribution in contributions():
        contribute(contribution)
    for slot in HOME_SLOTS:
        declare_slot(slot)
