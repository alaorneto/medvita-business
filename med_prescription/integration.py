"""How the Prescription app plugs in: the kind of clinical document, the setup step and the screens of the Prontuário.

The slots are named here, never imported (#230): "Nova receita" on the chart, the prescription beside
the draft of an encounter, the drafts of the person, the favourites beside the other templates, the
renewals as a tab of the work, and the prescription still in draft when an encounter is signed. Each
``context`` or ``visible`` authorizes through ``PrescriptionService`` and ``RecordsService``.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext, gettext_lazy, ngettext

APP_LABEL = "med_prescription"
STATUS = "med_prescription.prescription"
# The prescription each controlled substance asks for, in the five fixed tones (#101).
CONTROL = "med_prescription.control"
KIND = "med_prescription.kind"
RENEWAL = "med_prescription.renewal"


def setup_done(*, actor: Any) -> bool:
    from .service_api import PrescriptionService

    return PrescriptionService().is_set_up(actor=actor)


def chart_panel(*, actor: Any, patient_id: Any, chart_id: Any, request: Any = None) -> dict[str, Any] | None:
    """The panel "Prescrição" of the chart tab: the prescriptions, issued and the actor's drafts.

    The page already reads the chart; the service reads the pad and the chart again. Without a
    readable pad or chart, or with a chart of another patient, the panel does not show. A new one
    starts in the header of the tab ("Nova receita").
    """
    from skeleton.service_api import Forbidden, NotFound

    from .service_api import PrescriptionService

    try:
        _chart_of(actor, patient_id, chart_id)
        rows = PrescriptionService().prescriptions(actor=actor, chart_id=chart_id)
    except (NotFound, Forbidden):
        return None
    return {"rows": rows, "status_domain": STATUS}


def _chart_of(actor: Any, patient_id: Any, chart_id: Any) -> Any:
    """The chart, read by the Prontuário, of this patient: anything else is NotFound."""
    from applications.med_records.service_api import RecordsService
    from skeleton.service_api import NotFound

    chart = RecordsService().chart(actor=actor, chart_id=chart_id)
    if str(chart.patient_id) != str(patient_id):
        raise NotFound()
    return chart


def prescribes(*, actor: Any, organization_id: Any) -> bool:
    """Who writes in the pad of this organization; without a readable pad (``NotFound``) nothing shows."""
    from skeleton.tenancy.context import current_context

    from .service_api import PrescriptionService

    return organization_id == current_context().organization_id and PrescriptionService().pad(actor=actor).writable


def prescribes_in_chart(*, actor: Any, patient_id: Any, chart_id: Any) -> bool:
    """ "Nova receita" in the header of the chart: who writes in the chart and in the pad."""
    from .service_api import PrescriptionService

    return _chart_of(actor, patient_id, chart_id).writable and PrescriptionService().pad(actor=actor).writable


def draft_rows(*, request: Any, actor: Any, organization_id: Any) -> dict[str, Any] | None:
    """The draft prescriptions of the person, in "Meus rascunhos": nothing for who has none."""
    from skeleton.service_api import Forbidden, NotFound

    from .service_api import PrescriptionService

    try:
        if not prescribes(actor=actor, organization_id=organization_id):
            return None
        # One already reviewed has its draft document among the documents of the same page, leading here too.
        rows = tuple(row for row in PrescriptionService().own_drafts(actor=actor) if row.document_id is None)
    except (NotFound, Forbidden):
        return None
    return {"rows": rows} if rows else None


def encounter_panel(
    *, actor: Any, patient_id: Any, chart_id: Any, encounter_id: Any, request: Any = None
) -> dict[str, Any] | None:
    """ "Receita" beside the draft of the encounter: write one, go on with it, send the issued one."""
    from django.template.context_processors import csrf

    from skeleton.service_api import Forbidden, NotFound

    from .service_api import PrescriptionService

    service = PrescriptionService()
    try:
        chart = _chart_of(actor, patient_id, chart_id)
        pad = service.pad(actor=actor)
        rows = service.prescriptions(actor=actor, chart_id=chart_id)
    except (NotFound, Forbidden):
        return None
    return {
        "rows": [row for row in rows if row.encounter_id == encounter_id],
        "patient_id": patient_id,
        "chart_id": chart_id,
        "encounter_id": encounter_id,
        "can_prescribe": pad.writable and chart.writable,
        "can_share": pad.writable,
        # The core draws the panel without the request's values (alaorneto/skeleton#1498).
        **(csrf(request) if request is not None else {}),
    }


def sign_review(*, request: Any, actor: Any, encounter_id: Any) -> dict[str, Any] | None:
    """In the review before signing: a prescription of this encounter still in draft is not issued with it."""
    from applications.med_records.service_api import RecordsService
    from skeleton.service_api import Forbidden, NotFound

    from .service_api import PrescriptionService

    try:
        header = RecordsService().encounter(actor=actor, encounter_id=encounter_id).header
        rows = PrescriptionService().prescriptions(actor=actor, chart_id=header.chart_id)
    except (NotFound, Forbidden):
        return None
    # A draft with nothing written yet has nothing to issue.
    drafts = [row for row in rows if row.encounter_id == encounter_id and row.status == "draft" and row.item_count]
    return {"rows": drafts} if drafts else None


def home_rows(*, request: Any, actor: Any, organization_id: Any) -> dict[str, Any] | None:
    """The renewal requests that wait for the person, one line of "Para resolver" on the home: only how many."""
    from django.urls import reverse

    from skeleton.service_api import Forbidden, NotFound

    from .service_api import PrescriptionService

    try:
        total = PrescriptionService().pending_renewals(actor=actor)
    except (NotFound, Forbidden):
        return None
    if not total:
        return None
    url = reverse("med_prescription:renewals", args=(organization_id,))
    title = ngettext("%(count)d pedido de renovação de receita", "%(count)d pedidos de renovação de receita", total)
    return {
        "rows": [
            {
                "title": title % {"count": total},
                "detail": gettext("O paciente espera a sua resposta no portal."),
                "icon": "documents",
                "action": {"label": gettext("Responder"), "url": url},
            }
        ]
    }


def document_panel(*, actor: Any, document_id: Any, request: Any = None) -> dict[str, Any] | None:
    """Panel of the issued clinical document that carries a prescription (#104): the patient's link."""
    from skeleton.service_api import Forbidden, NotFound

    from .service_api import PrescriptionService

    service = PrescriptionService()
    try:
        info = service.prescription_for_document(actor=actor, document_id=document_id)
        pad = service.pad(actor=actor)
    except (NotFound, Forbidden):
        return None
    from . import services

    channel = services.CHANNELS.get(info.sharing.channel, "") if info.sharing else ""
    return {"prescription": info, "sharing": info.sharing, "channel_label": channel, "can_share": pad.writable}


def portal_link(*, request: Any, actor: Any, organization_id: Any) -> Any:
    """The card "Renovar receita" of the portal's home (#131, #227): only when there is a prescription to renew."""
    from skeleton.system.slots import Highlight

    from .service_api import PrescriptionService

    if not PrescriptionService().portal_renewables(actor=actor):
        return None
    return Highlight(
        label=gettext("Renovar receita"),
        value=gettext("Peça ao médico sem marcar consulta"),
        href_name="med_prescription_portal:renewals",
    )


RENEWAL_NOTICE = "med_prescription.renewal_requested"


def renewal_link(user: Any, row: Any) -> str | None:
    """Where the notice leads: the author's queue of renewal requests."""
    from django.urls import reverse

    return reverse("med_prescription:renewals", args=(row.organization_id,))


def renewal_authorized(user: Any, notification: Any) -> bool:
    """Re-checked at fan-out (system context of the organization): the author still writes in the pad."""
    from skeleton.access.policies import authorized_queryset

    from .models import PrescriptionPad

    return authorized_queryset(PrescriptionPad, user=user, action="update").exists()


def on_renewal_requested(envelope: Any) -> None:
    """``med_prescription.renewal_requested``: tell the author, in the inbox, that a patient asked for a renewal.

    The notice names no patient nor medicine: the queue shows them to who reads the chart.
    """
    from skeleton.service_api.notifications import NotificationService, Recipients

    from .models import RenewalRequest

    row = RenewalRequest.objects.filter(pk=envelope.record_sysid, status=RenewalRequest.Status.PENDING).first()
    if row is None:
        return
    NotificationService().notify(
        actor=None,
        type_code=RENEWAL_NOTICE,
        recipients=Recipients(users=(row.author,)),
        dedupe_key=f"{RENEWAL_NOTICE}:{row.pk}",
    )


def register_renewals() -> None:
    from skeleton.events.registry import EventType, register_consumer, register_event_type
    from skeleton.notifications.registry import NotificationType, register_notification_type

    from .service_api import RENEWAL_EVENT, RENEWAL_TABLE

    register_event_type(
        EventType(code=RENEWAL_EVENT, table_key=RENEWAL_TABLE, payload_fields=("source",), owner_app=APP_LABEL)
    )
    register_consumer(RENEWAL_EVENT, "med_prescription.notify_renewal", on_renewal_requested, owner_app=APP_LABEL)
    register_notification_type(
        NotificationType(
            code=RENEWAL_NOTICE,
            label="Pedido de renovação de receita",  # A plain string: the core inbox returns it as is.
            payload_fields=(),
            owner_app=APP_LABEL,
            open_url=renewal_link,
            authorize=renewal_authorized,
            description=gettext_lazy("Quando um paciente pede, no portal, a renovação de uma receita sua."),
            title=gettext_lazy("Pedido de renovação de receita"),
            body=gettext_lazy("Um paciente pediu no portal a renovação de uma receita sua."),
        )
    )


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        SlotContribution(
            slot="med_records.chart_overview",
            name="med_prescription.prescriptions",
            owner_app=APP_LABEL,
            label=gettext_lazy("Prescrição"),
            order=30,
            context=chart_panel,
            template="med_prescription/_chart_panel.html",
        ),
        SlotContribution(
            slot="med_records.chart_actions",
            name="med_prescription.new",
            owner_app=APP_LABEL,
            label=gettext_lazy("Nova receita"),
            order=10,
            visible=prescribes_in_chart,
            url_name="med_prescription:new",
        ),
        SlotContribution(
            slot="med_records.encounter_draft_panels",
            name="med_prescription.encounter",
            owner_app=APP_LABEL,
            label=gettext_lazy("Receita"),
            order=10,
            context=encounter_panel,
            template="med_prescription/_encounter_panel.html",
        ),
        SlotContribution(
            slot="med_records.sign_review",
            name="med_prescription.sign_review",
            owner_app=APP_LABEL,
            label=gettext_lazy("Receita em rascunho"),
            order=10,
            context=sign_review,
            template="med_prescription/_sign_review.html",
        ),
        SlotContribution(
            slot="med_records.drafts",
            name="med_prescription.drafts",
            owner_app=APP_LABEL,
            label=gettext_lazy("Receitas em rascunho"),
            order=10,
            context=draft_rows,
            template="med_prescription/_drafts.html",
        ),
        SlotContribution(
            slot="med_records.work_tabs",
            name="med_prescription.renewals_tab",
            owner_app=APP_LABEL,
            label=gettext_lazy("Renovações de receita"),
            order=10,
            icon="documents",
            visible=prescribes,
            url_name="med_prescription:renewals",
        ),
        SlotContribution(
            slot="med_records.template_tabs",
            name="med_prescription.favorites_tab",
            owner_app=APP_LABEL,
            label=gettext_lazy("Receitas favoritas"),
            order=10,
            visible=prescribes,
            url_name="med_prescription:favorites",
        ),
        SlotContribution(
            slot="med_patients.home_to_finish",
            name="med_prescription.home_renewals",
            owner_app=APP_LABEL,
            label=gettext_lazy("Renovações de receita"),
            order=30,
            visible=prescribes,
            context=home_rows,
            template="skeleton/web/components/action-list.html",
        ),
        SlotContribution(
            slot="med_portal.home_links",
            name="med_prescription.renewals",
            owner_app=APP_LABEL,
            label=gettext_lazy("Renovação de receita"),
            context=portal_link,
            icon="documents",
            order=30,
        ),
        SlotContribution(
            slot="med_records.document_panels",
            name="med_prescription.document",
            owner_app=APP_LABEL,
            label=gettext_lazy("Entregar ao paciente"),
            order=50,
            context=document_panel,
            template="med_prescription/_document_panel.html",
        ),
    )


def register_all() -> None:
    """Called in ``ready()``."""
    from applications.med_patients.service_api import SetupStep, register_setup_step
    from applications.med_records.service_api import DocumentKind, register_document_kind
    from skeleton.service_api.public_links import register_public_link
    from skeleton.system.slots import contribute
    from skeleton.web.vocabulary import register_status

    from . import sharing
    from .service_api import DOCUMENT_KIND, QUALIFIED_LINK_SCOPE

    register_public_link(QUALIFIED_LINK_SCOPE, sharing.download)
    register_document_kind(
        DocumentKind(
            DOCUMENT_KIND,
            gettext_lazy("Receita"),
            gettext_lazy("Paciente: {{patient_name}}\n\n"),
            notice=gettext_lazy(
                "Receita da Prescrição: os itens são escritos na receita estruturada, que também emite a receita "
                "de controle especial em duas vias."
            ),
            # Only these pages know the rules of the controlled lists: no common page writes the kind.
            editor="med_prescription:document_editor",
        )
    )
    register_status(
        STATUS,
        {
            "draft": (gettext_lazy("Rascunho"), "neutral"),
            "issued": (gettext_lazy("Emitida"), "success"),
        },
    )
    register_status(
        CONTROL,
        {
            "common": (gettext_lazy("Sem retenção"), "neutral"),
            "special": (gettext_lazy("Controle especial"), "warning"),
            "limit": (gettext_lazy("Controle especial até o limite"), "warning"),
            "notification": (gettext_lazy("Notificação em papel"), "danger"),
            "proscribed": (gettext_lazy("Uso proscrito"), "danger"),
        },
    )
    register_status(
        KIND,
        {
            "common": (gettext_lazy("Receita comum"), "neutral"),
            "special": (gettext_lazy("Controle especial"), "brand"),
        },
    )
    register_status(
        RENEWAL,
        {
            "pending": (gettext_lazy("Aguardando o médico"), "warning"),
            "approved": (gettext_lazy("Aprovado"), "success"),
            "refused": (gettext_lazy("Recusado"), "danger"),
        },
    )
    register_renewals()
    register_setup_step(
        SetupStep(
            "med_prescription.pad",
            gettext("Prescrição"),
            "med_prescription:setup",
            setup_done,
            75,
            description=gettext_lazy(
                "A receita com os medicamentos do catálogo da Anvisa, enviada ao paciente por link."
            ),
        )
    )
    for contribution in contributions():
        contribute(contribution)
