"""How the patient portal plugs into the core and Medvita Core: the admission, the patients' resolver, the setup step and the patient's panel."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.utils.translation import gettext, gettext_lazy

APP_LABEL = "med_portal"
# The states of a link in the base's five tones; "expired" is an invitation past its validity.
LINK_STATUS = "med_portal.link"


def setup_done(*, actor: Any) -> bool:
    from .service_api import PortalService

    return PortalService().is_set_up(actor=actor)


def patient_panel(*, actor: Any, patient_id: UUID, request: Any = None) -> dict[str, Any] | None:
    """Panel "Portal do paciente" of the patient page: the links and, for who writes, the invitations.

    Hidden for who does not read the portal. The recipients offered are the patient and the
    guardians marked as legal representative; one without email in the registry is shown with
    the reason, never invited.
    """
    from applications.med_patients.service_api import PatientService
    from skeleton.service_api import NotFound

    from .service_api import PortalService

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
    recipients = [("patient", patient.display_name, gettext("Paciente"), bool(patient.email))]
    recipients += [
        (str(guardian.sysid), guardian.name, gettext("Representante legal"), bool(guardian.email))
        for guardian in guardians
        if guardian.is_legal_representative
    ]
    offers = [
        {"value": value, "name": name, "role": role, "has_email": has_email, "again": value in invited}
        for value, name, role, has_email in recipients
        if value not in active
    ]
    roles = {"patient": gettext("Paciente"), "guardian": gettext("Representante legal")}
    if not links and not (writable and offers):
        return None
    return {
        "rows": [(link, "expired" if link.expired else link.status, roles[link.recipient]) for link in links],
        "offers": offers if writable else [],
        "writable": writable,
        "patient_id": patient_id,
        "status_domain": LINK_STATUS,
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


def register_all() -> None:
    """Called in ``ready()``: the admission, the resolver, the states, the setup step and the panel."""
    from applications.med_patients.service_api import SetupStep, register_portal_patients, register_setup_step
    from skeleton.service_api.external import register_external_admission
    from skeleton.system.slots import contribute
    from skeleton.web.vocabulary import register_status

    from .service_api import admit, portal_patient_ids

    register_external_admission(APP_LABEL, admit)
    register_portal_patients("med_portal.links", portal_patient_ids)
    register_status(
        LINK_STATUS,
        {
            "invited": (gettext_lazy("Convidado"), "brand"),
            "expired": (gettext_lazy("Convite vencido"), "warning"),
            "active": (gettext_lazy("Com acesso"), "success"),
            "revoked": (gettext_lazy("Revogado"), "neutral"),
        },
    )
    register_setup_step(
        SetupStep("med_portal.portal", gettext("Portal do paciente"), "med_portal:setup", setup_done, 49)
    )
    for contribution in contributions():
        contribute(contribution)
