"""How the Interoperabilidade app plugs into Medvita Core: the job, the statuses, the setup step and the tab.

The tab "Vacinas" of the patient page (``med_patients.tabs``) shows the patient's doses to who reads
the book and a chart of the patient; the data subject's report lists them. Everything is read through
the app's own service, which authorizes as the actor.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.utils.translation import gettext, gettext_lazy

APP_LABEL = "med_interop"
STATUS_DOMAIN = "med_interop.record"
RECEIVED_DOMAIN = "med_interop.received"
SOURCE_DOMAIN = "med_interop.lab_source"
TAB_CODE = "med_interop.vaccines"


def reads_tab(*, actor: Any, patient_id: UUID) -> bool:
    """``visible`` of the "Vacinas" tab: who reads the book and a chart of the patient, or writes an archive.

    The first dose opens the chart, so who writes the book and an archive sees the tab before it.
    ``NotFound`` (no book readable) hides it.
    """
    from applications.med_records.service_api import RecordsService

    from .service_api import InteropService

    book = InteropService().book(actor=actor)
    records = RecordsService()
    if records.charts_for_patient(actor=actor, patient_id=patient_id):
        return True
    return book.writable and any(archive.writable for archive in records.archives(actor=actor))


def patient_data(*, actor: Any, patient_id: UUID) -> tuple[tuple[str, str], ...]:
    """Section of the data subject's report: each dose the actor reads, its vaccine and its situation."""
    from django.utils import timezone

    from skeleton.service_api import NotFound

    from .models import VaccineRecord
    from .service_api import InteropService

    try:
        rows = InteropService().patient_records(actor=actor, patient_id=patient_id)
    except NotFound:
        return ()
    labels = dict(VaccineRecord.Status.choices)
    return tuple(
        (
            gettext("Vacina aplicada em %(day)s") % {"day": timezone.localtime(row.applied_at).strftime("%d/%m/%Y")},
            f"{row.vaccine_name} · {labels[row.status]}",
        )
        for row in rows
    )


def setup_done(*, actor: Any) -> bool:
    from .service_api import InteropService

    return InteropService().is_set_up(actor=actor)


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        SlotContribution(
            slot="med_patients.tabs",
            name=f"{TAB_CODE}_tab",
            owner_app=APP_LABEL,
            label=gettext("Vacinas"),
            order=36,
            visible=reads_tab,
            url_name="med_interop:patient",
        ),
    )


def register_jobs() -> None:
    from skeleton.jobs.registry import JobType, register_job_type

    from . import jobs

    register_job_type(
        JobType(
            code=jobs.SEND_JOB,
            handler=jobs.send_job,
            payload_schema={"record_id": "uuid"},
            run_as="system",
            max_attempts=jobs.MAX_ATTEMPTS,
            backoff=jobs.BACKOFF,
            owner_app=APP_LABEL,
            queue="default",
        )
    )
    register_lab_results()


def register_lab_results() -> None:
    """#42: the webhook of the laboratories, its job, the order index and the daily retention."""
    from datetime import timedelta

    from skeleton.events.registry import register_consumer
    from skeleton.jobs.periodic import register_periodic
    from skeleton.jobs.registry import JobType, register_job_type
    from skeleton.service_api.inbound_webhooks import register_inbound_webhook

    from . import inbound

    register_job_type(
        JobType(
            code=inbound.RECEIVE_JOB,
            handler=inbound.receive_job,
            payload_schema={"delivery_id": "uuid"},
            run_as="system",
            owner_app=APP_LABEL,
            queue="default",
        )
    )
    register_job_type(
        JobType(code=inbound.EXPIRE_JOB, handler=inbound.expire_job, run_as="system", owner_app=APP_LABEL)
    )
    register_periodic(inbound.EXPIRE_JOB, inbound.EXPIRE_JOB, every=timedelta(hours=24))
    register_inbound_webhook(
        f"{APP_LABEL}.{inbound.WEBHOOK_CODE}",
        inbound.LabVerifier(),
        inbound.RECEIVE_JOB,
        max_body_bytes=inbound.MAX_BODY,
    )
    register_consumer(
        inbound.ORDER_EVENT, "med_interop.on_lab_order_issued", inbound.on_lab_order_issued, owner_app=APP_LABEL
    )


def register_all() -> None:
    """Called in ``ready()``: the job, the statuses, the registries of Medvita Core and the tab."""
    from applications.med_patients.service_api import SetupStep, register_patient_data_provider, register_setup_step
    from skeleton.system.slots import contribute
    from skeleton.web.vocabulary import register_status

    register_jobs()
    register_status(
        STATUS_DOMAIN,
        {
            "pending": (gettext_lazy("A enviar"), "warning"),
            "sending": (gettext_lazy("Enviando"), "brand"),
            "sent": (gettext_lazy("Enviado"), "success"),
            "refused": (gettext_lazy("Recusado"), "danger"),
            "replaced": (gettext_lazy("Substituído"), "neutral"),
        },
    )
    register_status(
        RECEIVED_DOMAIN,
        {
            "review": (gettext_lazy("Revisar"), "warning"),
            "ready": (gettext_lazy("Pronto para lançar"), "brand"),
            "confirmed": (gettext_lazy("Lançado"), "success"),
            "dismissed": (gettext_lazy("Descartado"), "neutral"),
            "expired": (gettext_lazy("Expirado"), "neutral"),
        },
    )
    register_status(
        SOURCE_DOMAIN,
        {"active": (gettext_lazy("Ligado"), "success"), "inactive": (gettext_lazy("Desligado"), "neutral")},
    )
    register_patient_data_provider("med_interop.vaccines", patient_data)
    register_setup_step(
        SetupStep(
            "med_interop.book",
            gettext("Interoperabilidade"),
            "med_interop:setup",
            setup_done,
            76,
            description=gettext_lazy(
                "Envia as vacinas aplicadas ao Ministério da Saúde e recebe os exames dos laboratórios."
            ),
        )
    )
    for contribution in contributions():
        contribute(contribution)
