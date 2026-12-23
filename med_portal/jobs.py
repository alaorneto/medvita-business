"""Waiting for the PDF of an issued document, so the patient is told once there is something to open (#227).

The portal shows an issued document by its PDF only, and the core renders the PDF in a job of its
own. So the notice goes in three jobs, each with identifiers only:

1. ``PREPARE``, as who issued the document: nobody asked for a PDF yet, so it asks for one
   (``RecordsService.issue_document_pdf``, one key per document). It never waits: a job that fails is
   rolled back, and the request with it.
2. ``WAIT``, as who asked for the PDF (``med_records.document_pdf_requested``), because the Medvita Core
   shows the PDFs of a document only to who reads it. ``available`` goes on; ``pending`` and ``rendering``
   raise, so the core tries again, up to ``MAX_ATTEMPTS``; ``failed`` alone, or a document the person no
   longer reads, ends without a notice.
3. ``TELL``, in ``system_context``: ``notices.tell`` checks the access, the contact and the consent again.

Two requests of the PDF are two events and two waits, but one notice: its key is the document.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.utils.translation import gettext_lazy

from skeleton.jobs.registry import JobType, register_job_type

APP_LABEL = "med_portal"
PREPARE = "med_portal.prepare_document"
WAIT = "med_portal.wait_document_pdf"
TELL = "med_portal.tell_document"
# 30 s, 1, 2, 4 and 8 min apart, about 15 minutes in all: a PDF takes seconds, a stopped worker more.
MAX_ATTEMPTS = 6


def prepare(*, actor: Any, document_id: str) -> None:
    """Ask for the PDF of a document just issued, unless its author already did."""
    from applications.med_records.service_api import RecordsService
    from skeleton.service_api import NotFound

    records = RecordsService()
    pk = UUID(str(document_id))
    try:
        if not records.document_pdfs(actor=actor, document_id=pk):
            records.issue_document_pdf(actor=actor, document_id=pk, idempotency_key=f"{APP_LABEL}:document:{pk}")
    except NotFound:
        return


def wait(*, actor: Any, document_id: str, patient_id: str) -> None:
    """Go on to the notice once a PDF of the document exists; raise while it is being made."""
    from applications.med_records.service_api import RecordsService
    from skeleton.service_api import NotFound, Unavailable
    from skeleton.tenancy.context import current_context

    try:
        states = {pdf.state for pdf in RecordsService().document_pdfs(actor=actor, document_id=UUID(str(document_id)))}
    except NotFound:
        return
    if "available" in states:
        enqueue(TELL, None, current_context().organization_id, document_id=document_id, patient_id=patient_id)
    elif states - {"failed"}:
        raise Unavailable(code="pdf_not_ready")


def tell(*, document_id: str, patient_id: str) -> None:
    from . import notices

    notices.tell(UUID(str(patient_id)), "document", str(document_id))


_DOCUMENT = {"document_id": "uuid", "patient_id": "uuid"}
TYPES = {
    kind.code: kind
    for kind in (
        JobType(
            code=PREPARE,
            handler=prepare,
            payload_schema={"document_id": "uuid"},
            run_as="actor",
            max_attempts=3,
            owner_app=APP_LABEL,
            label=gettext_lazy("Gerar o PDF de um documento emitido para o portal"),
        ),
        JobType(
            code=WAIT,
            handler=wait,
            payload_schema=_DOCUMENT,
            run_as="actor",
            max_attempts=MAX_ATTEMPTS,
            owner_app=APP_LABEL,
            label=gettext_lazy("Esperar o PDF do documento para avisar o paciente"),
        ),
        JobType(
            code=TELL,
            handler=tell,
            payload_schema=_DOCUMENT,
            run_as="system",
            max_attempts=3,
            owner_app=APP_LABEL,
            label=gettext_lazy("Avisar o paciente de um documento novo no portal"),
        ),
    )
}


def enqueue(code: str, actor_id: Any, organization_id: Any, **payload: Any) -> None:
    TYPES[code].enqueue(
        actor=actor_id,
        organization_id=organization_id,
        payload={name: str(value) for name, value in payload.items()},
    )


def register() -> None:
    for kind in TYPES.values():
        register_job_type(kind)
