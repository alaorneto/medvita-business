"""The prepayment of the online booking (#49): the consumers and the deadline job, in ``system_context``.

An appointment booked in the portal (``AppointmentNotice.booked_online``) on a schedule the account
lists in ``prepaid_schedules``, paid privately and with the billing code of its kind, gets its
charge (``FinanceService.create_charge_by_origin``) and a payment link open until the deadline.

- **Paid** (``payments._register`` calls :func:`on_link_paid`): the app confirms the appointment for
  the patient (``SchedulingService.confirm_by_patient``).
- **Past the deadline unpaid** (:func:`deadline_job`): the app cancels the appointment for the
  patient (``cancel_by_patient``), the charge (``cancel_charge_by_origin``) and the link.
- **Cancelled first** (:func:`on_appointment_cancelled`): the charge and the link are cancelled.

A payment the provider confirms after the deadline is still registered when the charge is open; on
a cancelled charge it stays on the link with ``charge_not_open``, for the clinic to refund.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from django.db import transaction
from django.utils import timezone

from .models import PaymentAccount, PaymentLink, Prepayment

APP_LABEL = "med_online_payments"
DEADLINE_JOB = "med_online_payments.prepayment_deadline"
LINK_JOB = "med_online_payments.create_link"
REASON = "Pagamento antecipado não feito no prazo"
CANCELLED_REASON = "Consulta cancelada antes do pagamento antecipado"


def origin_key(appointment_id: Any) -> str:
    return f"prepay:{appointment_id}"


def _enqueue(job_type: str, payload: tuple[tuple[str, str], ...], key: str, run_after: Any = None) -> None:
    from skeleton.service_api.jobs import JobService

    JobService().enqueue(actor=None, job_type=job_type, payload=payload, idempotency_key=key, run_after=run_after)


def on_appointment_booked(envelope: Any) -> None:
    """``med_scheduling.appointment_booked``: ask the prepayment of an online booking on a prepaid schedule."""
    from applications.med_finance.service_api import ChargeItemInput, FinanceService
    from applications.med_scheduling.service_api import SchedulingService
    from skeleton.service_api import Conflict, InvalidInput, NotFound

    account = PaymentAccount.objects.order_by("created_at").first()
    if account is None or not account.prepaid_schedules:
        return
    try:
        notice = SchedulingService().appointment_notice(actor=None, appointment_id=envelope.record_sysid)
    except NotFound:
        return
    if (
        not notice.booked_online
        or str(notice.schedule_id) not in account.prepaid_schedules
        or notice.payment_kind != "private"
        or notice.status != "scheduled"
        or Prepayment.objects.filter(appointment_id=notice.appointment_id).exists()
    ):
        return
    now = timezone.now()
    deadline = min(now + timedelta(hours=account.prepay_hours), notice.starts_at)
    row = Prepayment(
        sysid=uuid.uuid5(uuid.NAMESPACE_URL, f"med-online-payments:prepayment:{notice.appointment_id}"),
        organization_id=account.organization_id,
        account=account,
        appointment_id=notice.appointment_id,
        patient_id=notice.patient_id,
        starts_at=notice.starts_at,
        deadline=deadline,
    )
    if not notice.billing_code:
        row.status, row.reason = Prepayment.Status.FAILED, "no_billing_code"
    elif deadline <= now:
        row.status, row.reason = Prepayment.Status.FAILED, "too_late"
    else:
        try:
            with transaction.atomic():
                charge = FinanceService().create_charge_by_origin(
                    actor=None,
                    origin_app=APP_LABEL,
                    origin_key=origin_key(notice.appointment_id),
                    patient_id=notice.patient_id,
                    items=(ChargeItemInput(code=notice.billing_code),),
                    appointment_id=notice.appointment_id,
                )
        except (InvalidInput, NotFound):
            row.status, row.reason = Prepayment.Status.FAILED, "no_price"
        except Conflict as error:
            row.status, row.reason = Prepayment.Status.FAILED, error.code[:40]
        else:
            row.charge_id = charge.sysid
    row.save()
    if row.status != Prepayment.Status.WAITING:
        return
    link = PaymentLink(
        sysid=uuid.uuid5(uuid.NAMESPACE_URL, f"med-online-payments:prepayment-link:{row.pk}"),
        organization_id=account.organization_id,
        account=account,
        charge_id=row.charge_id,
        title=f"Consulta {notice.code}",
        amount=charge.balance,
        methods=PaymentLink.Methods.ALL,
        max_installments=account.max_installments,
        expires_at=deadline,
    )
    link.save()
    row.link = link
    row.save(update_fields={"link"})
    _enqueue(LINK_JOB, (("link_id", str(link.pk)),), f"link:{link.pk}")
    _enqueue(DEADLINE_JOB, (("prepayment_id", str(row.pk)),), f"prepayment-deadline:{row.pk}", deadline)


def on_link_paid(link: PaymentLink) -> None:
    """The payment of a prepayment's link was registered: confirm the appointment for the patient."""
    from applications.med_scheduling.service_api import SchedulingService
    from skeleton.service_api import Conflict, NotFound

    row = Prepayment.objects.select_for_update().filter(link=link).first()
    if row is None or row.status not in (Prepayment.Status.WAITING, Prepayment.Status.EXPIRED):
        return
    row.status, row.reason = Prepayment.Status.PAID, ""
    try:
        with transaction.atomic():
            SchedulingService().confirm_by_patient(
                actor=None, appointment_id=row.appointment_id, expected_starts_at=row.starts_at
            )
    except Conflict as error:
        row.reason = error.code[:40]  # Moved or cancelled since: the clinic decides with the patient.
    except NotFound:
        row.reason = "missing"
    row.save(update_fields={"status", "reason"})


def _close(row: Prepayment, status: str, reason: str) -> None:
    """Cancel the charge and the link of a prepayment that will not be paid."""
    from applications.med_finance.service_api import FinanceService
    from skeleton.service_api import Conflict, NotFound

    row.status = status
    if row.link_id:
        PaymentLink.objects.filter(
            pk=row.link_id, status__in=(PaymentLink.Status.PENDING, PaymentLink.Status.OPEN)
        ).update(status=PaymentLink.Status.CANCELLED)
    if row.charge_id:
        try:
            with transaction.atomic():
                FinanceService().cancel_charge_by_origin(
                    actor=None, origin_app=APP_LABEL, origin_key=origin_key(row.appointment_id), reason=reason
                )
        except (Conflict, NotFound) as error:
            row.reason = getattr(error, "code", "missing")[:40]
    row.save(update_fields={"status", "reason"})


def deadline_job(*, prepayment_id: Any) -> None:
    """At the deadline: an unpaid prepayment cancels the appointment, the charge and the link."""
    from applications.med_scheduling.service_api import SchedulingService
    from skeleton.service_api import Conflict, NotFound

    with transaction.atomic():
        row = Prepayment.objects.select_for_update().filter(pk=prepayment_id).first()
        if row is None or row.status != Prepayment.Status.WAITING:
            return
        if row.deadline > timezone.now():
            return  # Run early (a retry): the job of the deadline runs again then.
        try:
            with transaction.atomic():
                SchedulingService().cancel_by_patient(
                    actor=None, appointment_id=row.appointment_id, expected_starts_at=row.starts_at
                )
        except (Conflict, NotFound) as error:
            row.reason = getattr(error, "code", "missing")[:40]
        _close(row, Prepayment.Status.EXPIRED, REASON)


def on_appointment_cancelled(envelope: Any) -> None:
    """``med_scheduling.appointment_cancelled``: the waiting prepayment of the appointment is cancelled."""
    with transaction.atomic():
        row = (
            Prepayment.objects.select_for_update()
            .filter(appointment_id=envelope.record_sysid, status=Prepayment.Status.WAITING)
            .first()
        )
        if row is not None:
            _close(row, Prepayment.Status.CANCELLED, CANCELLED_REASON)
