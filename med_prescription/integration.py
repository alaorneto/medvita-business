"""How the Prescription app plugs in: the kind of clinical document, the setup step and the chart's panel."""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext, gettext_lazy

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
    """The panel "Prescrição" of the chart tab: the prescriptions and the button to write one.

    The page already reads the chart; the service reads the pad and the chart again. Without a
    readable pad or chart, or with a chart of another patient, the panel does not show.
    """
    from django.template.context_processors import csrf

    from applications.med_records.service_api import RecordsService
    from skeleton.service_api import Forbidden, NotFound

    from .service_api import PrescriptionService

    service = PrescriptionService()
    try:
        chart = RecordsService().chart(actor=actor, chart_id=chart_id)
        if str(chart.patient_id) != str(patient_id):
            return None
        pad = service.pad(actor=actor)
        rows = service.prescriptions(actor=actor, chart_id=chart_id)
    except (NotFound, Forbidden):
        return None
    return {
        "rows": rows,
        "chart_id": chart_id,
        "can_prescribe": pad.writable and chart.writable,
        "status_domain": STATUS,
        # The core draws the panel without the request's values (alaorneto/skeleton#1498).
        **(csrf(request) if request is not None else {}),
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
            label=gettext_lazy("Envio ao paciente"),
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
        SetupStep("med_prescription.pad", gettext("Prescrição"), "med_prescription:setup", setup_done, 75)
    )
    for contribution in contributions():
        contribute(contribution)
