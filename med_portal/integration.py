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


def plan_delivery(*, actor: Any, patient_id: UUID, request: Any = None) -> Any:
    """Whether the patient receives in the portal, where the nutrition add-on hands the meal plan over (#227).

    ``None`` (nothing is said) for who does not read the portal or the patient. A companion counts only
    with the documents among what the patient let them see.
    """
    from skeleton.service_api import NotFound
    from skeleton.system.slots import Notice

    from .service_api import PortalService

    try:
        links = PortalService().links_for_patient(actor=actor, patient_id=patient_id)
    except NotFound:
        return None
    active = [link for link in links if link.status == "active"]
    recipients = {link.recipient for link in active if link.recipient != "companion" or "documents" in link.scopes}
    if "patient" in recipients:
        return Notice(
            "success",
            gettext("O paciente tem acesso ao portal"),
            gettext("O plano entregue pelo portal chega a ele por lá."),
        )
    if "guardian" in recipients:
        return Notice(
            "success",
            gettext("O representante legal tem acesso ao portal"),
            gettext("O plano entregue pelo portal chega a ele, no lugar do paciente."),
        )
    patient_page = {"href_name": "med_portal:patient_access", "href_args": ("patient_id",)}
    if recipients:
        return Notice(
            "info",
            gettext("Só um acompanhante vê os documentos no portal"),
            gettext("O paciente não tem acesso próprio. Convide na página dele ou entregue o plano no papel."),
            **patient_page,
        )
    invited = [link for link in links if link.status == "invited" and link.recipient != "companion"]
    if any(not link.expired for link in invited):
        return Notice(
            "warning",
            gettext("O convite do portal ainda não foi aceito"),
            gettext("Até o aceite, o paciente não vê o plano por lá. Se ele precisa agora, entregue no papel."),
            **patient_page,
        )
    if invited:
        return Notice(
            "warning",
            gettext("O convite do portal venceu sem ser aceito"),
            gettext("Mande outro convite na página do paciente ou entregue o plano no papel."),
            **patient_page,
        )
    return Notice(
        "warning",
        gettext("O paciente ainda não tem acesso ao portal"),
        gettext("Convide na página do paciente ou entregue o plano no papel."),
        **patient_page,
    )


def booking_portal(*, actor: Any) -> Any:
    """What the online booking checklist of the agenda says of the portal (medvita-core#463)."""
    from applications.med_scheduling.service_api import BookingPortalStatus
    from skeleton.service_api import Unavailable
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.external import ExternalAccessService

    from .service_api import PortalService

    try:
        url = ExternalAccessService().portal_url(actor=actor)
    except Unavailable:
        url = ""
    configures = "apps.manage" in AccessService().capabilities(actor=actor)
    return BookingPortalStatus(
        is_open=PortalService().is_in_use(actor=actor),
        url=url,
        configure_url_name="med_portal:settings_portal" if configures else "",
    )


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
        # A slot of the Nutri add-on, by its name only: without it, nothing is drawn.
        SlotContribution(
            slot="med_nutrition.plan_delivery",
            name="med_portal.plan_delivery",
            owner_app=APP_LABEL,
            label=gettext_lazy("Portal do paciente"),
            context=plan_delivery,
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
    from applications.med_scheduling.service_api import BookingPortal, register_booking_portal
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
    register_booking_portal(BookingPortal(f"{APP_LABEL}.portal", booking_portal))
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
