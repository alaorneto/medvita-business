"""Lab results received from laboratories (#42, ADR 3): the verifier, the job, the order index and the retention.

A laboratory calls ``POST /hooks/<organization>/med_interop/lab_results/`` with a FHIR R4 Bundle
(``fhir/lab.py``) signed with its own secret. The core calls ``LabVerifier.verify`` in
``system_context`` of the organization: an unknown or disabled source, a stale timestamp, a wrong
signature, a malformed event id or a Bundle this app cannot read answer 401 and nothing is written.
A verified call is recorded once per event id by the core, and ``receive_job`` keeps the result in
this app and matches it, in the system: the patient by CPF and birth date
(``PatientService.recognize_patient``) and the order by its code (the index kept from
``lab_order_issued``). Nothing goes to the chart here: a person who writes it confirms.

Nothing of the body, the headers or the secret is ever logged or put in an error.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from datetime import timedelta
from typing import Any
from uuid import UUID

from django.utils import timezone

from .fhir import lab

APP_LABEL = "med_interop"
WEBHOOK_CODE = "lab_results"
RECEIVE_JOB = "med_interop.receive_lab_result"
EXPIRE_JOB = "med_interop.expire_lab_results"
ORDER_EVENT = "med_records.lab_order_issued"
SOURCE_HEADER = "x-medvita-source"
TIMESTAMP_HEADER = "x-medvita-timestamp"
EVENT_HEADER = "x-medvita-event"
SIGNATURE_HEADER = "x-medvita-signature"
# The largest call, with the report's PDF in base64: a PDF of about 7,5 MB.
MAX_BODY = 10 * 1024 * 1024
# How far the laboratory's clock may be from ours, either way.
TOLERANCE = timedelta(minutes=5)
EVENT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\-]{0,99}")
SOURCE_KEY = re.compile(r"lab_[0-9a-f]{16}")
# A result nobody confirmed nor discarded expires after this, and its content is erased (ADR 3).
RETENTION = timedelta(days=30)


def signature(secret: str, timestamp: str, body: bytes) -> str:
    """The HMAC-SHA256 of ``"<timestamp>.<body>"`` with the source's secret, in hexadecimal."""
    return hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


class LabVerifier:
    """The verifier of the laboratories' calls, run by the core in ``system_context`` of the organization."""

    def verify(self, request: Any) -> Any:
        from skeleton.service_api.inbound_webhooks import InboundEvent, InboundRejected

        from .models import LabSource

        key = request.header(SOURCE_HEADER)
        if not SOURCE_KEY.fullmatch(key):
            raise InboundRejected("unknown_source")
        source = LabSource.objects.filter(key=key, active=True).first()
        secret = source.secret.reveal() if source is not None and source.secret else ""
        if not secret:
            raise InboundRejected("unknown_source")
        stamp = request.header(TIMESTAMP_HEADER)
        if not (stamp.isascii() and stamp.isdigit()) or len(stamp) > 12:
            raise InboundRejected("invalid_timestamp")
        if abs(request.received_at.timestamp() - int(stamp)) > TOLERANCE.total_seconds():
            raise InboundRejected("stale_timestamp")
        given = request.header(SIGNATURE_HEADER).removeprefix("sha256=")
        # As bytes: ``compare_digest`` raises on a text outside ASCII, which would answer 500.
        if not hmac.compare_digest(signature(secret, stamp, request.body).encode(), given.encode("utf-8", "replace")):
            raise InboundRejected("invalid_signature")
        event = request.header(EVENT_HEADER)
        if not EVENT_ID.fullmatch(event):
            raise InboundRejected("invalid_event")
        try:
            lab.read(request.body)
        except lab.LabBundleError as error:
            raise InboundRejected(f"bundle_{error.code}") from None
        return InboundEvent(event_id=f"{key}:{event}", event_type="lab_result")

    def challenge(self, request: Any) -> str | None:
        return None


def reasons(patient_id: UUID | None, order_code: str, order: Any) -> tuple[str, ...]:
    """Why a received result waits for review: anything the system cannot be certain of."""
    found = []
    if patient_id is None:
        found.append("patient_unknown")
    if order_code and order is None:
        found.append("order_unknown")
    if order is not None and patient_id is not None and order.patient_id != patient_id:
        found.append("order_other_patient")
    return tuple(found)


def receive_job(*, delivery_id: Any) -> None:
    """The job of the webhook: keep the verified result and match it, once per delivery."""
    from applications.med_patients.service_api import PatientService
    from skeleton.service_api.inbound_webhooks import InboundWebhookService

    from .models import InteropBook, LabOrderIndex, LabSource, ReceivedResult

    delivery = InboundWebhookService().delivery(actor=None, delivery_id=delivery_id)
    if delivery.body_purged or ReceivedResult.objects.filter(delivery_id=delivery.sysid).exists():
        return
    source = LabSource.objects.filter(key=delivery.event_id.split(":", 1)[0]).first()
    book = InteropBook.objects.order_by("created_at").first()
    if source is None or book is None:
        return
    try:
        report = lab.read(delivery.content())
    except lab.LabBundleError:
        return  # The verifier read it; a Bundle that changed is not kept.
    patient_id = PatientService().recognize_patient(actor=None, cpf=report.cpf, birth_date=report.birth_date)
    order = LabOrderIndex.objects.filter(code=report.order_code).first() if report.order_code else None
    why = reasons(patient_id, report.order_code, order)
    ReceivedResult(
        organization_id=book.organization_id,
        book=book,
        source=source,
        delivery_id=delivery.sysid,
        received_at=delivery.received_at,
        status=ReceivedResult.Status.REVIEW if why else ReceivedResult.Status.READY,
        reasons=",".join(why),
        cpf=report.cpf,
        birth_date=report.birth_date,
        patient_name=report.patient_name,
        patient_id=patient_id,
        order_code=report.order_code,
        order_id=order.order_id if order is not None and "order_other_patient" not in why else None,
        chart_id=order.chart_id if order is not None and "order_other_patient" not in why else None,
        collected_on=report.collected_on,
        results=[item.as_json() for item in report.results],
        pdf=report.pdf or b"",
    ).save()


def on_lab_order_issued(envelope: Any) -> None:
    """``lab_order_issued``: the order's code, chart and patient, so a result that cites the code finds it."""
    from .models import InteropBook, LabOrderIndex

    data = envelope.data
    try:
        code = str(data["code"])
        chart_id = UUID(str(data["chart"]))
        patient_id = UUID(str(data["patient"]))
    except (KeyError, ValueError):
        return
    book = InteropBook.objects.order_by("created_at").first()
    if book is None or not code or LabOrderIndex.objects.filter(order_id=envelope.record_sysid).exists():
        return
    LabOrderIndex(
        organization_id=book.organization_id,
        book=book,
        order_id=envelope.record_sysid,
        code=code[:40],
        chart_id=chart_id,
        patient_id=patient_id,
    ).save()


def expire_job() -> None:
    """Daily: a result left waiting past the retention expires and its content is erased (never deleted)."""
    from .models import ReceivedResult

    limit = timezone.now() - RETENTION
    waiting = (ReceivedResult.Status.REVIEW, ReceivedResult.Status.READY)
    for row in ReceivedResult.objects.filter(status__in=waiting, received_at__lt=limit).order_by("sysid")[:500]:
        row.status = ReceivedResult.Status.EXPIRED
        erase(row)
        row.save()


def erase(row: Any) -> None:
    """Erase what identifies the person and the results: what was received leaves only its references."""
    row.cpf = ""
    row.birth_date = None
    row.patient_name = ""
    row.results = []
    row.pdf = b""
    row.erased_at = timezone.now()
