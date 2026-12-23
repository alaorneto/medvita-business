"""The public page where the patient moves or cancels an appointment they found in the portal (#227).

``PortalService.change_link`` issues the link in the portal, on the person's own ``PortalLink``. The
core checks it (``/l/<org>/<token>/``) and calls ``change`` in ``system_context`` of the organization,
which is where the agenda takes the patient's answer (``reschedule_by_patient`` and
``cancel_by_patient``, with their own rules: published slots, notice, the time the page showed).

The page reads everything again: the link must still be active and of who acts for the patient, and
the appointment one of that patient still to happen. The address carries identifiers and the slot
looked at, never a name.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.utils.translation import gettext, gettext_lazy

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.service_api.public_links import PublicLinkPage, PublicLinkVisit

from . import timetable
from .models import PortalLink
from .service_api import CHANGEABLE

TEMPLATE = "med_portal/public_change.html"
CANCEL, MOVE = "cancelar", "remarcar"
# What the page takes from a GET, declared in ``runtime.public_links``.
QUERY = ("consulta", "acao", "de", "quando")
GONE = gettext_lazy("Esta consulta não pode mais ser mudada por aqui.")
REFUSALS = {
    "slot_unavailable": gettext_lazy("Este horário acabou de ser ocupado. Escolha outro."),
    "stale": gettext_lazy("O horário desta consulta mudou enquanto a página estava aberta."),
    "rescheduled": gettext_lazy("O horário desta consulta mudou enquanto a página estava aberta."),
    "started": gettext_lazy("Esta consulta já começou."),
}


def _page(context: dict[str, Any], status: int = 200) -> PublicLinkPage:
    return PublicLinkPage(TEMPLATE, context, status=status)


def _appointment(link: PortalLink, value: str) -> Any:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        pk = UUID(value)
    except ValueError:
        return None
    rows = SchedulingService().patient_appointments(actor=None, patient_id=link.patient_id)
    return next((row for row in rows if row.sysid == pk and row.status in CHANGEABLE), None)


def clinics_of(notice: Any) -> tuple[Any, ...]:
    """The clinic at the foot of the page: the practice of the appointment when there are several, or all of them."""
    from applications.med_scheduling.service_api import SchedulingService

    found = SchedulingService().clinic_contacts(actor=None)
    if notice is None or len(found) < 2:
        return found
    wanted = tuple(" ".join(text.split()) for text in (notice.clinic_name, notice.clinic_address, notice.clinic_phone))
    return tuple(item for item in found if (item.name, item.address, item.phone) == wanted)[:1] or found


def _published(appointment: Any) -> bool:
    """Whether the clinic lets the patient choose another time: the schedule and the kind still published."""
    from applications.med_scheduling.service_api import SchedulingService

    if appointment.mode != "booked":
        return False
    return any(
        schedule.sysid == appointment.schedule_id
        and any(kind.sysid == appointment.appointment_type_id for kind in schedule.types)
        for schedule in SchedulingService().public_schedules(actor=None)
    )


def change(visit: PublicLinkVisit) -> PublicLinkPage:
    """GET: what is about to happen, or the free hours. POST: the move or the cancellation, once."""
    from applications.med_scheduling.service_api import SchedulingService

    base = {"portal_url": reverse("med_portal_portal:home", args=(visit.organization_id,))}
    link = (
        PortalLink.objects.filter(pk=visit.record_id, status=PortalLink.Status.ACTIVE)
        .exclude(recipient=PortalLink.Recipient.COMPANION)
        .first()
    )
    asked = visit.form if visit.method == "POST" else visit.query
    appointment = _appointment(link, asked.get("consulta", "")) if link is not None else None
    if appointment is None:
        return _page({**base, "closed": GONE, "clinics": clinics_of(None)}, status=404)
    notice = SchedulingService().appointment_notice(actor=None, appointment_id=appointment.sysid)
    zone = ZoneInfo(notice.timezone)
    context = {
        **base,
        "appointment_id": appointment.sysid,
        "starts_at": appointment.starts_at.isoformat(),
        "moment": timetable.with_whom(timetable.when(appointment.starts_at, zone), notice.professional_name),
        "clinics": clinics_of(notice),
        "can_move": _published(appointment),
    }
    # The time the page showed: an answer to another time is never taken.
    seen = timetable.parse_moment(asked.get("inicio"))
    if visit.method == "POST" and seen is None:
        return _page({**context, "closed": REFUSALS["stale"]}, status=409)
    if asked.get("acao") == MOVE:
        return _move(visit, asked, context, appointment, seen, notice, zone)
    context["move_query"] = urlencode({"consulta": appointment.sysid, "acao": MOVE})
    if visit.method != "POST":
        return _page({**context, "cancelling": True})
    refused = _refused(
        lambda: SchedulingService().cancel_by_patient(
            actor=None,
            appointment_id=appointment.sysid,
            expected_starts_at=seen,
        )
    )
    if refused:
        return _page({**context, "closed": refused}, status=409)
    return _page({**context, "done": "cancelled"})


def _refused(answer: Any) -> str:
    """Run the agenda's answer: "" when it went through, or why it did not, in plain words."""
    from django.db import transaction

    try:
        with transaction.atomic():
            answer()
    except Conflict as error:
        return str(REFUSALS.get(error.code, GONE))
    except (NotFound, Forbidden, InvalidInput):
        return str(GONE)
    return ""


def _move(
    visit: PublicLinkVisit,
    asked: dict[str, str],
    context: dict[str, Any],
    appointment: Any,
    seen: Any,
    notice: Any,
    zone: ZoneInfo,
) -> PublicLinkPage:
    from datetime import timedelta

    from applications.med_scheduling.service_api import SchedulingService

    if not context["can_move"]:
        return _page({**context, "closed": gettext("Para mudar o horário desta consulta, fale com a clínica.")}, 409)
    chosen = timetable.parse_moment(asked.get("quando"))
    error, status = "", 200
    if visit.method == "POST":
        if chosen is None:
            error, status = gettext("Escolha um horário."), 400
        else:
            error = _refused(
                lambda: SchedulingService().reschedule_by_patient(
                    actor=None,
                    appointment_id=appointment.sysid,
                    patient_id=appointment.patient_id,
                    starts_at=chosen,
                    expected_starts_at=seen,
                )
            )
            status = 409
        if not error:
            moment = timetable.with_whom(timetable.when(chosen, zone), notice.professional_name)
            return _page({**context, "moment": moment, "done": "moved"})
        chosen = None
    today = timezone.now().astimezone(zone).date()
    first = timetable.first_day(asked.get("de"), today)
    found = SchedulingService().public_slots(
        actor=None,
        schedule_id=appointment.schedule_id,
        appointment_type_id=appointment.appointment_type_id,
        start_date=first,
        end_date=first + timedelta(days=timetable.DAYS - 1),
    )
    return _page(
        {
            **context,
            **timetable.week(found, first=first, today=today, zone=zone, chosen=chosen),
            "moving": True,
            "error": error,
            "base_query": urlencode({"consulta": appointment.sysid, "acao": MOVE}),
        },
        status=status,
    )
