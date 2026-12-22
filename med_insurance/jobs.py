"""The calls to the operator's TISS webservice, in system jobs of the core (ADR 6).

**The eligibility check (#111).**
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

**The prior authorization (#241, ADR 11)** goes the same way: ``request_authorization`` records it with
its guide number and enqueues ``call_authorization``, once per request; ``refresh_authorization`` notes
that its situation was asked and enqueues the same call with another operation. The message is
always about the same guide number, so an operator that got the request and whose answer was lost
sees the same guide again. The clinical indication goes by its record's id: its text is never in a
job's payload.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from django.utils import timezone

from skeleton.service_api import Forbidden, InvalidInput, NotFound, Unavailable
from skeleton.service_api.jobs import JobService

from . import backends
from .models import Authorization, ClinicalIndication, EligibilityCheck, InsuranceBook, Operator, OperatorWebservice
from .tiss import authorization, domains, eligibility, envelope
from .tiss.validation import TissXmlError

ELIGIBILITY_JOB = "med_insurance.check_eligibility"
CALL_JOB = "med_insurance.call_eligibility"
AUTHORIZATION_JOB = "med_insurance.request_authorization"
REFRESH_JOB = "med_insurance.refresh_authorization"
AUTHORIZATION_CALL_JOB = "med_insurance.call_authorization"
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


def _send(call: Any, url: str, message: bytes) -> backends.Answer | str:
    """The operator's answer, or the reason the core refused the address; ``Unavailable`` goes through."""
    try:
        return call(url=url, message=message)
    except Forbidden as error:
        return "host_not_declared" if "host_not_declared" in error.code else "refused_host"
    except InvalidInput:
        return "invalid_url"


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
    answer = _send(backends.backend().eligibility, service.eligibility_url, message)
    if isinstance(answer, str):
        _finish(row, Status.FAILED, answer)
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


# ---------------------------------------------------------------- the prior authorization (#241)

State = Authorization.Status
# The situations an operator still has to decide or already approved: one per appointment.
OPEN = (State.QUEUED, State.ANALYSIS, State.JUSTIFICATION, State.DOCUMENTS, State.APPROVED)
# The situations worth asking the operator about again.
WAITING = (State.ANALYSIS, State.JUSTIFICATION, State.DOCUMENTS)
REQUEST, STATUS = "request", "status"


def is_stale(row: Authorization) -> bool:
    """The last call has no answer and the core stopped trying long ago."""
    waiting = row.answered_at is None or row.answered_at < row.asked_at
    return waiting and row.asked_at < timezone.now() - STALE_AFTER


def request_authorization(
    *,
    appointment_id: str,
    patient_id: str,
    coverage_id: str,
    operator_id: str,
    procedure_code: str,
    council_code: str,
    council_number: str,
    council_state: str,
    cbos: str,
    indication_id: str,
    requested_by: str,
    request: str,
) -> None:
    """Record the authorization of the request, once, with its guide number, and enqueue the call.

    A second request for an appointment with one open does nothing. One that failed, or whose
    answer never came, leaves its guide number to the new request.
    """
    from applications.med_patients.service_api import PatientService
    from applications.med_scheduling.service_api import SchedulingService
    from skeleton.service_api.sequences import SequenceService

    from .models import TussProcedure
    from .service_api import GUIDE_SEQUENCE

    operator = Operator.objects.select_for_update().filter(pk=operator_id).first()
    if operator is None:
        return
    sysid = check_id(operator.organization_id, appointment_id, f"authorization:{request}")
    if Authorization.objects.filter(pk=sysid).exists():
        return
    earlier = Authorization.objects.select_for_update().filter(appointment_id=appointment_id).first()
    if earlier is not None and earlier.status == State.QUEUED and is_stale(earlier):
        _close(earlier, State.FAILED, "unavailable")
    if earlier is not None and earlier.status in OPEN:
        return
    try:
        coverage = PatientService().coverage(actor=None, coverage_id=uuid.UUID(coverage_id))
        notice = SchedulingService().appointment_notice(actor=None, appointment_id=uuid.UUID(appointment_id))
    except NotFound:
        return
    term = TussProcedure.objects.filter(code=procedure_code).values_list("term", flat=True).first()
    if str(coverage.patient_id) != patient_id or not coverage.card_number or term is None:
        return
    if earlier is not None and earlier.status == State.FAILED and earlier.operator_id == operator.pk:
        number = earlier.guide_number
    else:
        number = SequenceService().next_number(actor=None, key=GUIDE_SEQUENCE).formatted
    indication = ClinicalIndication.objects.filter(pk=indication_id).first() if indication_id else None
    row = Authorization(
        sysid=sysid,
        organization_id=operator.organization_id,
        book_id=operator.book_id,
        operator=operator,
        appointment_id=appointment_id,
        patient_id=patient_id,
        coverage_id=coverage.sysid,
        card_number=coverage.card_number[:20],
        guide_number=number,
        procedure_code=procedure_code,
        procedure_term=term,
        professional_name=(notice.professional_name or "")[:200],
        council_code=council_code,
        council_number=council_number,
        council_state=council_state,
        cbos=cbos,
        indication=indication,
        requested_by=requested_by or None,
        asked_at=timezone.now(),
    )
    row.save()
    _enqueue_authorization(row, REQUEST, "")


def refresh_authorization(*, authorization_id: str, request: str) -> None:
    """Note that the situation was asked again and enqueue the call."""
    row = Authorization.objects.select_for_update().filter(pk=authorization_id).first()
    if row is None or row.status not in WAITING:
        return
    row.asked_at = timezone.now()
    row.save(update_fields={"asked_at"})
    _enqueue_authorization(row, STATUS, request)


def _enqueue_authorization(row: Authorization, operation: str, request: str) -> None:
    JobService().enqueue(
        actor=None,
        job_type=AUTHORIZATION_CALL_JOB,
        payload=(("authorization_id", str(row.pk)), ("operation", operation), ("request", request)),
        idempotency_key=f"insurance-authorization-call:{row.pk}:{operation}:{request}",
    )


def _close(row: Authorization, status: str, reason: str = "", **values: Any) -> None:
    changed = {"status": status, "reason": reason[:120], "answered_at": timezone.now()} | values
    for field, value in changed.items():
        setattr(row, field, value)
    row.save(update_fields=set(changed))


def _fail(row: Authorization, operation: str, reason: str) -> None:
    """The call got no answer worth keeping: a request failed; the situation stays as it was, with the reason."""
    _close(row, State.FAILED if operation == REQUEST else row.status, reason)


def _procedure(row: Authorization, guide: Any, provider_name: str, today: Any) -> authorization.ProcedureRequest:
    """What the request writes; the professional's indication is read here, for the message only."""
    indication = ClinicalIndication.objects.filter(pk=row.indication_id).first() if row.indication_id else None
    return authorization.ProcedureRequest(
        guide=guide,
        provider_name=provider_name,
        professional_name=row.professional_name,
        council_code=row.council_code,
        council_number=row.council_number,
        council_uf=domains.uf_codes().get(row.council_state, ""),
        cbos=row.cbos,
        asked_on=today,
        procedure_code=row.procedure_code,
        procedure_term=row.procedure_term,
        indication=indication.text if indication is not None else "",
    )


def call_authorization(*, authorization_id: str, operation: str, request: str) -> None:
    """Send the request, or ask its situation, and keep the answer; ``Unavailable`` for the core to try again.

    An approval goes to the guide of the visit when it is already issued and in no batch
    (``apply_authorization``); a guide issued later takes it by itself.
    """
    from .service_api import apply_authorization

    row = Authorization.objects.select_for_update().filter(pk=authorization_id).first()
    if row is None or row.status not in ((State.QUEUED,) if operation == REQUEST else WAITING):
        return
    service = OperatorWebservice.objects.filter(operator_id=row.operator_id, is_active=True).first()
    url = ""
    if service is not None and service.password:
        url = service.authorization_url if operation == REQUEST else service.authorization_status_url
    if not url:
        _fail(row, operation, "no_webservice")
        return
    operator = Operator.objects.get(pk=row.operator_id)
    book = InsuranceBook.objects.get(pk=row.book_id)
    if not (operator.provider_code or book.provider_cnpj):
        _fail(row, operation, "no_provider")
        return
    now = _clinic_now()
    sender = envelope.Sender(
        transaction=uuid.uuid5(row.pk, f"{operation}:{request}").hex[:12],
        sent_at=now,
        operator_ans=operator.ans_code,
        provider_code=operator.provider_code,
        provider_cnpj=book.provider_cnpj,
        login=service.login,
        password=service.password.reveal(),
    )
    guide = authorization.GuideKey(row.guide_number, row.card_number)
    client = backends.backend()
    try:
        if operation == REQUEST:
            message = authorization.request(sender, _procedure(row, guide, book.provider_name, now.date()))
        else:
            message = authorization.status_request(sender, guide)
    except TissXmlError:  # says the element, never the value; the schema refuses what we wrote
        _fail(row, operation, "invalid_request")
        return
    if operation == REQUEST:
        answer, name = _send(client.authorization, url, message), authorization.REQUEST_ANSWER
    else:
        answer, name = _send(client.authorization_status, url, message), authorization.STATUS_ANSWER
    if isinstance(answer, str):
        _fail(row, operation, answer)
        return
    try:
        result = authorization.read(
            answer.body, name, operator_ans=operator.ans_code, guide=guide, procedure_code=row.procedure_code
        )
    except envelope.Unreadable as error:
        if error.retry or answer.status >= 500:
            raise Unavailable() from None
        _fail(row, operation, error.reason)
        return
    if result.status == authorization.REFUSED:
        _fail(row, operation, "refused:" + ",".join(result.codes))
        return
    approved = result.status == State.APPROVED
    _close(
        row,
        result.status,
        ",".join(result.codes),
        operator_guide_number=result.operator_guide_number or row.operator_guide_number,
        authorization_code=result.authorization_code,
        authorized_on=(result.authorized_on or now.date()) if approved else None,
        valid_until=result.valid_until,
    )
    if approved:
        apply_authorization(row)
