"""How the Prescription app plugs in: the kind of clinical document, the setup step and the chart's panel."""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext, gettext_lazy

APP_LABEL = "med_prescription"
STATUS = "med_prescription.prescription"
# The prescription each controlled substance asks for, in the five fixed tones (#101).
CONTROL = "med_prescription.control"
KIND = "med_prescription.kind"


def setup_done(*, actor: Any) -> bool:
    from .service_api import PrescriptionService

    return PrescriptionService().is_set_up(actor=actor)


def chart_panel(*, actor: Any, patient_id: Any, chart_id: Any, request: Any = None) -> dict[str, Any] | None:
    """The panel "Prescrição" of the chart tab: the prescriptions and the button to write one.

    The page already reads the chart; the service reads the pad and the chart again. Without a
    readable pad or chart, or with a chart of another patient, the panel does not show.
    """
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
    register_setup_step(
        SetupStep("med_prescription.pad", gettext("Prescrição"), "med_prescription:setup", setup_done, 75)
    )
    for contribution in contributions():
        contribute(contribution)
