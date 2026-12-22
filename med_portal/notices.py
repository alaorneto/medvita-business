"""The notices of what is new in the portal (#194), on the patient's preferred channel.

The consumers of the owner apps' events (a document issued by the chart, a receipt issued by the
desk) tell the patient that there is something new in the portal, with the address of the page that
lists it and never the content: no kind of document, no amount, no name. A document is told once its
PDF exists, since the portal shows it by the PDF only (``jobs``, #227). Only a patient with a live access to the portal (a
link of theirs, of the legal representative or of a companion) is told, through
``PatientService.send_notice``, which rechecks the contact and the consent of the registry on
every call. They run in ``system_context`` (``actor=None``); a failure of the provider is left for
the next notice, never retried here: the portal already shows what is new.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.utils.translation import gettext

APP_LABEL = "med_portal"
PURPOSE = "med_patients.contact"


# The page of the portal with what is new (#227): the address names the kind the text already says, nothing else.
PATHS = {"document": "documentos/", "receipt": "recibos/"}


def text(kind: str, url: str) -> str:
    """The notice: what kind of thing is new and the portal's address; nothing of its content."""
    texts = {
        "document": gettext("Há um documento novo para você no portal do paciente da clínica. Acesse: %(url)s"),
        "receipt": gettext("Há um recibo novo para você no portal do paciente da clínica. Acesse: %(url)s"),
    }
    return texts[kind] % {"url": url}


def has_access(patient_id: UUID) -> bool:
    """Whether somebody enters the portal for the patient today: without it there is nobody to tell."""
    from .models import PortalLink

    return PortalLink.objects.filter(patient_id=patient_id, status=PortalLink.Status.ACTIVE).exists()


def tell(patient_id: UUID, kind: str, key: str) -> str:
    """Tell the patient something is new in the portal, on the page that has it; returns what happened, as a code."""
    from applications.med_patients.service_api import PatientService
    from skeleton.service_api import Conflict, InvalidInput, NotFound, Unavailable
    from skeleton.service_api.external import ExternalAccessService

    if not has_access(patient_id):
        return "no_access"
    try:
        url = ExternalAccessService().portal_url(actor=None, path=f"apps/{APP_LABEL}/{PATHS[kind]}")
        result = PatientService().send_notice(
            actor=None,
            patient_id=patient_id,
            purpose=PURPOSE,
            text=text(kind, url),
            idempotency_key=f"{APP_LABEL}:{kind}:{key}",
        )
    except Unavailable:
        return "unavailable"
    except (NotFound, InvalidInput, Conflict):
        return "refused"
    return "queued" if result.queued else result.reason or "not_sent"


def on_document_issued(envelope: Any) -> None:
    """``med_records.document_issued``: have its PDF made, which is what the portal shows (#227).

    The notice waits for ``document_pdf_requested``, which the request of the PDF publishes.
    """
    from . import jobs

    patient = dict(envelope.data).get("patient")
    if patient and envelope.actor_id and has_access(UUID(str(patient))):
        jobs.enqueue(jobs.PREPARE, envelope.actor_id, envelope.organization_id, document_id=envelope.record_sysid)


def on_document_pdf_requested(envelope: Any) -> None:
    """``med_records.document_pdf_requested``: wait for the PDF, as who asked for it, and then tell."""
    from . import jobs

    patient = dict(envelope.data).get("patient")
    if patient and envelope.actor_id and has_access(UUID(str(patient))):
        jobs.enqueue(
            jobs.WAIT,
            envelope.actor_id,
            envelope.organization_id,
            document_id=envelope.record_sysid,
            patient_id=patient,
        )


def on_receipt_issued(envelope: Any) -> None:
    """``med_finance.receipt_issued``: the receipt's second copy is in the portal."""
    from applications.med_finance.service_api import FinanceService
    from skeleton.service_api import NotFound

    try:
        notice = FinanceService().receipt_notice(actor=None, receipt_id=envelope.record_sysid)
    except NotFound:
        return
    if not notice.voided:
        tell(notice.patient_id, "receipt", str(notice.receipt_id))


def register_notices() -> None:
    from skeleton.events.registry import register_consumer

    register_consumer(
        "med_records.document_issued", "med_portal.notice_document", on_document_issued, owner_app=APP_LABEL
    )
    register_consumer(
        "med_records.document_pdf_requested",
        "med_portal.notice_document_pdf",
        on_document_pdf_requested,
        owner_app=APP_LABEL,
    )
    register_consumer("med_finance.receipt_issued", "med_portal.notice_receipt", on_receipt_issued, owner_app=APP_LABEL)
