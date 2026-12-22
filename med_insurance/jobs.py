"""The eligibility check at the operator, in system jobs of the core (#111, ADR 6).

The person's request (``InsuranceService.request_eligibility``) is authorized as that person and
enqueues the first job; the reception reads the book but does not write it, so the check is
recorded there, in the job, with a ``sysid`` that comes from the request's key: the same request
is the same check. Two jobs, because the core rolls a job back when it fails (as the NFS-e does):
the first records the check ("Consultando") and enqueues the second, which calls the operator, once
per check (its key is the check's ``sysid``). A network failure or the operator's own error raises
``Unavailable`` and the core tries the call again, up to ``MAX_ATTEMPTS``; a check still without an
answer after ``STALE_AFTER`` is shown as "Sem resposta" (the core gives the app no signal when it
stops trying). A refusal is final. The password is revealed only here, for the message, and never
logged.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from django.utils import timezone

from skeleton.service_api import Forbidden, InvalidInput, NotFound, Unavailable
from skeleton.service_api.jobs import JobService

from . import backends
from .models import EligibilityCheck, InsuranceBook, Operator, OperatorWebservice
from .tiss import eligibility

ELIGIBILITY_JOB = "med_insurance.check_eligibility"
CALL_JOB = "med_insurance.call_eligibility"
# The call's attempts (the job type's): 30 s, 1, 2 and 4 min apart, about 8 minutes in all.
MAX_ATTEMPTS = 5
# A check still asked after this is shown without an answer: the core stopped trying long before.
STALE_AFTER = timedelta(minutes=30)
_NAMESPACE = uuid.UUID("5d0b7c1e-6a35-4c39-9b49-1f7d2a8e0b11")
Status = EligibilityCheck.Status


def check_id(organization_id: Any, appointment_id: Any, request: str) -> uuid.UUID:
    """The check's ``sysid`` from the request: the same request is the same check."""
    return uuid.uuid5(_NAMESPACE, f"{organization_id}:{appointment_id}:{request}")


def check_eligibility(
    *, appointment_id: str, patient_id: str, coverage_id: str, operator_id: str, requested_by: str, request: str
) -> None:
    """Record the check of the request, once, with the card read from the Core, and enqueue the call."""
    from applications.med_patients.service_api import PatientService

    operator = Operator.objects.filter(pk=operator_id).first()
    if operator is None:
        return
    sysid = check_id(operator.organization_id, appointment_id, request)
    if EligibilityCheck.objects.filter(pk=sysid).exists():
        return
    try:
        coverage = PatientService().coverage(actor=None, coverage_id=uuid.UUID(coverage_id))
    except NotFound:
        return
    if str(coverage.patient_id) != patient_id or not coverage.card_number:
        return
    row = EligibilityCheck(
        sysid=sysid,
        organization_id=operator.organization_id,
        book_id=operator.book_id,
        operator=operator,
        appointment_id=appointment_id,
        patient_id=patient_id,
        coverage_id=coverage.sysid,
        card_number=coverage.card_number[:20],
        requested_by=requested_by or None,
    )
    row.save()
    JobService().enqueue(
        actor=None, job_type=CALL_JOB, payload=(("check_id", str(row.pk)),), idempotency_key=f"insurance-call:{row.pk}"
    )


def _finish(row: EligibilityCheck, status: str, reason: str = "", valid_until: Any = None) -> None:
    row.status, row.reason = status, reason[:120]
    row.card_valid_until = valid_until
    row.answered_at = timezone.now()
    row.save(update_fields={"status", "reason", "card_valid_until", "answered_at"})


def _clinic_now() -> Any:
    """Now on the clinic's clock (the transaction's date and time), outside a page too."""
    from zoneinfo import ZoneInfo

    from applications.med_patients.service_api import clinic_timezone

    return timezone.now().astimezone(ZoneInfo(clinic_timezone(actor=None).name))


def call_eligibility(*, check_id: str) -> None:
    """Ask the operator about the check's card and keep the answer; ``Unavailable`` for the core to try again."""
    row = EligibilityCheck.objects.select_for_update().filter(pk=check_id).first()
    if row is None or row.status != Status.QUEUED:
        return
    service = OperatorWebservice.objects.filter(operator_id=row.operator_id, is_active=True).first()
    if service is None or not service.password:
        _finish(row, Status.FAILED, "no_webservice")
        return
    operator = Operator.objects.get(pk=row.operator_id)
    book = InsuranceBook.objects.get(pk=row.book_id)
    if not (operator.provider_code or book.provider_cnpj):
        _finish(row, Status.FAILED, "no_provider")
        return
    message = eligibility.request(
        eligibility.EligibilityRequest(
            transaction=row.pk.hex[:12],
            sent_at=_clinic_now(),
            operator_ans=operator.ans_code,
            provider_code=operator.provider_code,
            provider_cnpj=book.provider_cnpj,
            login=service.login,
            password=service.password.reveal(),
            card_number=row.card_number,
            card_valid_until=None,
        )
    )
    try:
        answer = backends.backend().eligibility(url=service.eligibility_url, message=message)
    except Forbidden as error:
        _finish(row, Status.FAILED, "host_not_declared" if "host_not_declared" in error.code else "refused_host")
        return
    except InvalidInput:
        _finish(row, Status.FAILED, "invalid_url")
        return
    try:
        result = eligibility.read(answer.body, operator_ans=operator.ans_code, card_number=row.card_number)
    except eligibility.Unreadable as error:
        if error.retry or answer.status >= 500:
            raise Unavailable() from None
        _finish(row, Status.FAILED, error.reason)
        return
    if result.status == eligibility.ELIGIBLE:
        _finish(row, Status.ELIGIBLE, "", result.card_valid_until)
    elif result.status == eligibility.NOT_ELIGIBLE:
        _finish(row, Status.NOT_ELIGIBLE, ",".join(result.codes), result.card_valid_until)
    else:
        _finish(row, Status.FAILED, "refused:" + ",".join(result.codes))
