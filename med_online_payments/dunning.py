"""The dunning scale (#130): overdue charges get a message with their payment link on given days.

The clinic sets up to three steps, in days after the due date (1, 7 and 15, for example). A daily
job runs as who set the scale (``run_as="actor"``, like the intake's scan), so it reads only the
charges that person reads: each overdue charge with a patient gets the latest step it reached and
has not had, never two steps in one day nor a step again. The step reuses the charge's live link
or asks a new one for the balance; when the link has the provider's page, a system job sends it by
the Mensagens app (``send_link``, kind ``med_online_payments.dunning_<n>``, a template per step that
the clinic edits there). A payment, the charge paid or cancelled stops what is waiting, and an
outstanding charge only is read, so the next steps stop too.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.service_api.jobs import JobService

from .models import DunningNotice, PaymentAccount, PaymentLink

APP_LABEL = "med_online_payments"
SCAN_JOB = "med_online_payments.dunning_scan"
SEND_JOB = "med_online_payments.dunning_send"
MAX_STEPS = 3
MAX_DAYS = 90
SCAN_HOUR = time(9)
LIVE = (PaymentLink.Status.PENDING, PaymentLink.Status.OPEN)
# The messages of the steps, found by the Mensagens app in the service registry (``link_messages``).
LINK_MESSAGES = tuple(
    (
        f"{APP_LABEL}.dunning_{step}",
        f"Conta em aberto: {step}º aviso",
        "Há uma conta em aberto com a clínica. Para pagar por Pix ou cartão, acesse: {link}",
        "med_patients.contact",
    )
    for step in range(1, MAX_STEPS + 1)
)


def kind(step: int) -> str:
    return f"{APP_LABEL}.dunning_{step}"


def check_days(days: Any) -> tuple[int, ...]:
    """The scale as given: up to three whole days from 1 to 90, increasing; raises ``InvalidInput``."""
    from django.utils.translation import gettext

    if not isinstance(days, tuple | list) or len(days) > MAX_STEPS:
        raise InvalidInput({"days": [gettext("Informe até três passos.")]})
    values = tuple(days)
    if any(type(value) is not int or not 1 <= value <= MAX_DAYS for value in values) or list(values) != sorted(
        set(values)
    ):
        raise InvalidInput({"days": [gettext("Use dias de 1 a 90 depois do vencimento, em ordem crescente.")]})
    return values


def next_step(days: tuple[int, ...], overdue: int, sent: set[int] | frozenset[int]) -> int | None:
    """The step (1-based) a charge overdue for ``overdue`` days gets today, or ``None``.

    The latest step reached, if it and no later one was sent: a charge that skipped a step (the
    scale came later, or the charge was out of reach) gets only the current one.
    """
    reached = [index for index, value in enumerate(days, start=1) if value <= overdue]
    if not reached:
        return None
    step = reached[-1]
    if any(value >= step for value in sent):
        return None
    return step


def schedule(actor: Any, generation: Any, when: datetime) -> None:
    JobService().enqueue(
        actor=actor,
        job_type=SCAN_JOB,
        payload=(("generation", str(generation)),),
        idempotency_key=f"dunning-scan:{generation}:{when.isoformat()}",
        run_after=when,
    )


def _zone(actor: Any) -> ZoneInfo:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        name = SchedulingService().practice(actor=actor).timezone
    except NotFound:
        name = ""  # The agenda is not set up: the suite's zone.
    return ZoneInfo(name or "America/Sao_Paulo")


def scan(*, actor: Any, generation: Any) -> None:
    """The day's step of each overdue charge the actor reads; then the next day's scan."""
    from applications.med_finance.service_api import FinanceService

    account = PaymentAccount.objects.select_for_update().first()
    if account is None or str(account.dunning_generation) != str(generation) or not account.dunning_days:
        return
    zone = _zone(actor)
    now = timezone.now()
    today = now.astimezone(zone).date()
    if account.dunned_on != today:
        account.dunned_on = today
        account.save(update_fields={"dunned_on"})
        days = tuple(account.dunning_days)
        cursor = None
        while True:
            page = FinanceService().charges(
                actor=actor, outstanding=True, end=today - timedelta(days=days[0]), cursor=cursor, page_size=100
            )
            for charge in page.items:
                _step(actor, account, charge, days, today)
            cursor = page.next_cursor
            if not cursor:
                break
    following = datetime.combine(today + timedelta(days=1), SCAN_HOUR, tzinfo=zone)
    schedule(actor, generation, following)


def _step(actor: Any, account: PaymentAccount, charge: Any, days: tuple[int, ...], today: date) -> None:
    from .service_api import OnlinePaymentsService

    if charge.patient_id is None or charge.balance < 1:
        return
    sent = set(DunningNotice.objects.filter(charge_id=charge.sysid).values_list("step", flat=True))
    step = next_step(days, (today - charge.due_date).days, sent)
    if step is None:
        return
    link = (
        PaymentLink.objects.filter(charge_id=charge.sysid, status__in=LIVE, expires_at__gt=timezone.now())
        .order_by("-created_at")
        .first()
    )
    if link is None:
        try:
            with transaction.atomic():
                created = OnlinePaymentsService().create_link(
                    actor=actor, charge_id=charge.sysid, methods="all", idempotency_key=f"dunning:{charge.sysid}:{step}"
                )
        except (Conflict, Forbidden, NotFound, InvalidInput):
            return
        link = PaymentLink.objects.get(pk=created.sysid)
    notice = DunningNotice(
        sysid=uuid.uuid5(uuid.NAMESPACE_URL, f"med-online-payments:dunning:{charge.sysid}:{step}"),
        organization_id=account.organization_id,
        account=account,
        charge_id=charge.sysid,
        patient_id=charge.patient_id,
        step=step,
        days_overdue=min((today - charge.due_date).days, 32767),
        link=link,
    )
    notice.save()
    if link.status == PaymentLink.Status.OPEN:
        _enqueue_send(actor, notice)


def _enqueue_send(actor: Any, notice: DunningNotice) -> None:
    JobService().enqueue(
        actor=actor,
        job_type=SEND_JOB,
        payload=(("notice_id", str(notice.pk)),),
        idempotency_key=f"dunning-send:{notice.pk}",
    )


def on_link_ready(link: PaymentLink) -> None:
    """The link job finished: the steps waiting for it are sent, or skipped if the provider refused it."""
    waiting = DunningNotice.objects.select_for_update().filter(link=link, status=DunningNotice.Status.WAITING)
    for notice in waiting:
        if link.status == PaymentLink.Status.OPEN:
            _enqueue_send(None, notice)
        else:
            _skip(notice, "link_failed")


def send_job(*, notice_id: Any) -> None:
    """Send a step's message with its link, by the Mensagens app; a closed link skips it."""
    from skeleton.service_api.registry import service_registry

    notice = DunningNotice.objects.select_for_update().filter(pk=notice_id, status=DunningNotice.Status.WAITING).first()
    if notice is None:
        return
    link = notice.link
    if link is None or link.status != PaymentLink.Status.OPEN or not link.url or link.expires_at <= timezone.now():
        _skip(notice, "paid" if link is not None and link.status == PaymentLink.Status.PAID else "link_closed")
        return
    sender = next((cls for cls in service_registry().get("io.medvita.messages", ()) if hasattr(cls, "send_link")), None)
    if sender is None:
        _skip(notice, "no_messages")
        return
    try:
        message = sender().send_link(
            actor=None,
            patient_id=notice.patient_id,
            kind=kind(notice.step),
            url=link.url,
            expires_at=link.expires_at,
            source_ref=notice.pk,
            idempotency_key=str(notice.pk),
        )
    except (Forbidden, InvalidInput) as error:
        _skip(notice, getattr(error, "code", "") or "refused")
        return
    except Conflict as error:
        if error.code != "not_set_up":
            raise
        _skip(notice, "no_messages")
        return
    notice.status, notice.message_id, notice.reason = DunningNotice.Status.SENT, message.sysid, ""
    # A message refused on the spot (no consent, no contact) never reached the patient: no channel.
    notice.channel = "" if message.status in ("blocked", "failed") else message.channel
    notice.save(update_fields={"status", "message_id", "reason", "channel"})


def _skip(notice: DunningNotice, reason: str) -> None:
    notice.status, notice.reason = DunningNotice.Status.SKIPPED, reason[:40]
    notice.save(update_fields={"status", "reason"})


def on_charge_closed(envelope: Any) -> None:
    """``med_finance.charge_paid``, ``charge_cancelled`` and ``charge_written_off``: the waiting step is not sent.

    A write-off of part of the balance (#254) stops it too: the link was asked for the balance before it.
    """
    reason = envelope.event_type.rpartition(".charge_")[2]
    _stop(envelope.record_sysid, reason)


def on_payment_registered(envelope: Any) -> None:
    """``med_finance.payment_registered``: a payment between the scan and the message stops the step."""
    charge = dict(envelope.data).get("charge")
    if charge:
        _stop(charge, "payment")


def _stop(charge_id: Any, reason: str) -> None:
    for notice in DunningNotice.objects.select_for_update().filter(
        charge_id=charge_id, status=DunningNotice.Status.WAITING
    ):
        _skip(notice, reason)
