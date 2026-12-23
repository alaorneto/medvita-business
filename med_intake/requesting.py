"""The requests of the Pré-consulta (#173): the birth date check, the public link and what the schedule's events change.

The request keeps a keyed digest of the patient's birth date (``salted_hmac`` with the server's
secret and the request), read once from Medvita Core by the member who asks for the answer: the
public page compares what the patient types without ever reading the registry. Five wrong dates
block the request and revoke its link; the reception sends it again.

The link is the core's (``PublicLinkService``, scope ``answer``), issued for as long as the core
allows (90 days); the page itself refuses after ``deadline``, the appointment's start, which the
rescheduling moves. A cancelled appointment cancels its open requests, empties their drafts and
revokes their links. These functions run in the caller's transaction; the consumers run in
``system_context``.

The public page never revokes the link it is visited by (the core counts that link's use right
after the page): an answer or a block hands the revocation to the job ``med_intake.revoke_link``,
which runs after the visit; until then the page itself refuses the request, which is no longer open.
"""

from __future__ import annotations

import datetime as dt
from typing import Any
from uuid import UUID

from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from skeleton.service_api import NotFound

from .models import IntakeRequest

SCOPE = "answer"
TABLE = "med_intake.intakerequest"
LINK_DAYS = 90
MAX_USES = 100
MAX_ATTEMPTS = 5
OPEN = (IntakeRequest.Status.PENDING, IntakeRequest.Status.BLOCKED)
# The appointments a request may be made for, while they have not started.
SENDABLE = ("scheduled", "confirmed", "arrived")
EXPIRED = "expired"
REVOKE_JOB = "med_intake.revoke_link"


def birth_check(request_id: UUID, birth_date: dt.date) -> str:
    """The digest of ``birth_date`` for one request: never the same for two requests."""
    return salted_hmac(f"med_intake.birth_date:{request_id}", birth_date.isoformat(), algorithm="sha256").hexdigest()


def birth_matches(row: IntakeRequest, birth_date: dt.date | None) -> bool:
    if birth_date is None or not row.birth_check:
        return False
    return constant_time_compare(birth_check(row.pk, birth_date), row.birth_check)


def status(row: IntakeRequest, now: dt.datetime | None = None) -> str:
    """The status a page shows: an open request past its deadline is ``expired``."""
    if row.status in OPEN and row.deadline <= (now or timezone.now()):
        return EXPIRED
    return str(row.status)


def revoke(row: IntakeRequest, actor: Any = None) -> None:
    """Revoke the current link of ``row`` (in memory: the caller saves); ``actor`` is the member, if any."""
    from skeleton.service_api.public_links import PublicLinkService

    if row.link_id is not None:
        try:
            PublicLinkService().revoke(actor=actor, link_id=row.link_id)
        except NotFound:
            pass
    row.link_id = None


def revoke_later(row: IntakeRequest) -> None:
    """Hand the revocation of ``row``'s link to a job (in memory: the caller saves); for the public page."""
    from skeleton.service_api.jobs import JobService

    if row.link_id is not None:
        JobService().enqueue(
            actor=None,
            job_type=REVOKE_JOB,
            payload=(("link_id", str(row.link_id)),),
            idempotency_key=f"med-intake-revoke-{row.link_id}",
        )
    row.link_id = None


def revoke_job(*, link_id: Any) -> None:
    """The job ``med_intake.revoke_link``: a link already revoked or gone is left as it is."""
    from skeleton.service_api.public_links import PublicLinkService

    try:
        PublicLinkService().revoke(actor=None, link_id=UUID(str(link_id)))
    except NotFound:
        pass


def issue(actor: Any, row: IntakeRequest) -> Any:
    """Revoke the request's link and issue a new one; saves ``row`` and returns the ``IssuedLink``."""
    from skeleton.service_api.public_links import PublicLinkService

    revoke(row, actor)
    # A minute short of the core's 90 days: its own clock reads a little later.
    expires_at = timezone.now() + dt.timedelta(days=LINK_DAYS) - dt.timedelta(minutes=1)
    issued = PublicLinkService().issue(
        actor=actor, scope=SCOPE, table_key=TABLE, record_id=row.pk, expires_at=expires_at, max_uses=MAX_USES
    )
    row.link_id = issued.sysid
    row.links_issued += 1
    row.save()
    return issued


def cancel_for_appointment(appointment_id: UUID) -> int:
    """The open requests of a cancelled appointment: cancelled, draft emptied, link revoked. How many."""
    count = 0
    for row in IntakeRequest.objects.select_for_update().filter(appointment_id=appointment_id, status__in=OPEN):
        revoke(row)
        row.status, row.draft, row.cancelled_at = IntakeRequest.Status.CANCELLED, {}, timezone.now()
        row.save()
        count += 1
    return count


def move_deadline(appointment_id: UUID) -> int:
    """The requests of a rescheduled appointment take its new start: how many open ones got a new deadline.

    An answered request moves too, because the review queue is ordered by the appointment's start.
    """
    from applications.med_scheduling.service_api import SchedulingService

    try:
        notice = SchedulingService().appointment_notice(actor=None, appointment_id=appointment_id)
    except NotFound:
        return 0
    if notice.status not in SENDABLE:
        return cancel_for_appointment(appointment_id)
    count = 0
    rows = IntakeRequest.objects.select_for_update().filter(appointment_id=appointment_id)
    for row in rows.exclude(deadline=notice.starts_at).exclude(status=IntakeRequest.Status.CANCELLED):
        row.deadline = notice.starts_at
        row.save()
        count += row.status in OPEN
    return count


def on_appointment_cancelled(envelope: Any) -> None:
    """``med_scheduling.appointment_cancelled`` (also the old appointment of a move to another schedule)."""
    cancel_for_appointment(envelope.record_sysid)


def on_form_answered(envelope: Any) -> None:
    """``med_intake.form_answered``: the link of a request answered in the portal (#47) is revoked here, in system context."""
    row = IntakeRequest.objects.select_for_update().filter(pk=envelope.record_sysid).first()
    if row is not None and row.link_id is not None:
        revoke(row)
        row.save()


def on_appointment_rescheduled(envelope: Any) -> None:
    """``med_scheduling.appointment_rescheduled``: the link keeps working until the new start."""
    move_deadline(envelope.record_sysid)
