"""The public pages of the messages' links: answer about the appointment (#89, #228), take a freed time
(#90), answer a survey (#91), leave the campaigns (#129).

The core checks the link (``/l/<org>/<token>/``: unknown, expired, used or of another organization
is its neutral page), throttles it and audits it, and calls ``answer`` in ``system_context`` of the
organization. The page shows only when, where and with whom, never the patient, the kind of
appointment or a speciality.

The appointment's link works until the start (#228): the patient confirms, and may come back to move
or cancel. The page always shows the appointment as it is now, and every answer carries the time the
page showed (``inicio``): when the clinic moved it meanwhile, nothing is taken and the page shows the
new time. The other links take one answer.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.service_api.public_links import PublicLinkPage, PublicLinkVisit

from . import services, timetable
from .models import Message, ReminderRule

TEMPLATE = "med_messages/public_answer.html"
ACTIVE = {"scheduled", "confirmed"}
CONFIRM, MOVE, CANCEL = "confirmar", "remarcar", "cancelar"
# What the page takes from a GET, declared in ``runtime.public_links``: the action looked at and the slot.
QUERY = ("acao", "de", "quando")
MOVED = gettext_lazy("O horário desta consulta mudou. Confira o novo horário antes de responder.")
GONE = gettext_lazy("Esta consulta não pode mais ser respondida por aqui.")
UNUSABLE = gettext_lazy("Este link não pode ser usado.")
REFUSALS = {
    "slot_unavailable": gettext_lazy("Este horário acabou de ser ocupado. Escolha outro."),
    "stale": MOVED,
    "rescheduled": MOVED,
    "started": gettext_lazy("Esta consulta já começou e não pode mais ser respondida por aqui."),
}
MAPS = "https://www.google.com/maps/search/?"


def _page(context: dict[str, Any], status: int = 200) -> PublicLinkPage:
    return PublicLinkPage(TEMPLATE, context, status=status)


def _zone(notice: Any) -> ZoneInfo:
    return ZoneInfo(notice.timezone or "America/Sao_Paulo")


def _phone_url(phone: str) -> str:
    """The ``tel:`` address of the clinic's phone, or "" without one."""
    digits = "".join(character for character in phone if character.isdigit())
    if not digits:
        return ""
    return f"tel:+{digits}" if phone.strip().startswith("+") else f"tel:{digits}"


def clinics_of(notice: Any) -> tuple[Any, ...]:
    """The clinic at the foot of the page: the practice of the appointment when there are several, or all of them."""
    from applications.med_scheduling.service_api import SchedulingService

    found = SchedulingService().clinic_contacts(actor=None)
    if notice is None or len(found) < 2:
        return found
    wanted = tuple(" ".join(text.split()) for text in (notice.clinic_name, notice.clinic_address, notice.clinic_phone))
    return tuple(item for item in found if (item.name, item.address, item.phone) == wanted)[:1] or found


def contact_of(notice: Any) -> dict[str, Any]:
    """The clinic as a public page shows it, from the agenda: its phone, and the foot with how to reach it."""
    return {"clinic_phone_url": _phone_url(notice.clinic_phone), "clinics": clinics_of(notice)}


def _place(notice: Any) -> tuple[str, str]:
    """Where the appointment is and its map ("" for a teleconsultation or without an address)."""
    if notice.modality == "telehealth":
        return gettext("Teleconsulta"), ""
    city = "/".join(part for part in (notice.clinic_city, notice.clinic_state) if part)
    address = ", ".join(part for part in (notice.clinic_address, city) if part)
    if not notice.clinic_address:
        return address or notice.clinic_name, ""
    return address, MAPS + urlencode({"api": "1", "query": f"{notice.clinic_name}, {address}"})


def _appointment_context(notice: Any) -> dict[str, Any]:
    zone = _zone(notice)
    place, map_url = _place(notice)
    return {
        **contact_of(notice),
        "moment": timetable.when(notice.starts_at, zone),
        "day": notice.starts_at.astimezone(zone).strftime("%d/%m"),
        "professional": notice.professional_name,
        "place": place,
        "map_url": map_url,
        "starts_at": notice.starts_at.isoformat(),
        "confirmed": notice.status == "confirmed",
    }


def _movable(notice: Any) -> Any:
    """The appointment, when the clinic lets the patient choose another time; else ``None``.

    The same rule as the portal's page: the schedule and the kind still published for online booking.
    """
    from applications.med_scheduling.service_api import SchedulingService

    if notice.mode != "booked":
        return None
    scheduling = SchedulingService()
    rows = scheduling.patient_appointments(actor=None, patient_id=notice.patient_id)
    row = next((item for item in rows if item.sysid == notice.appointment_id), None)
    if row is None:
        return None
    published = any(
        schedule.sysid == row.schedule_id and any(kind.sysid == row.appointment_type_id for kind in schedule.types)
        for schedule in scheduling.public_schedules(actor=None)
    )
    return row if published else None


def _booking_url(organization_id: Any) -> str:
    """The portal's booking page, when the portal is active and a schedule is published; else ""."""
    from django.urls import NoReverseMatch, reverse

    from applications.med_scheduling.service_api import SchedulingService
    from skeleton.system.applications import application_state

    try:
        if not application_state("med_portal")["effective"]:
            return ""
        url = reverse("med_portal_portal:booking", args=(organization_id,))
    except (KeyError, NoReverseMatch):
        return ""
    return url if SchedulingService().public_schedules(actor=None) else ""


def _reminded(notice: Any) -> bool:
    """Whether a reminder still goes before the appointment: a rule on, with its time to come."""
    hours = ReminderRule.objects.filter(schedule_id=notice.schedule_id, is_active=True).values_list(
        "hours_before", flat=True
    )
    now = timezone.now()
    return any(services.send_time(notice.starts_at, value) > now for value in hours)


def _refused(run: Any) -> str:
    """Run the agenda's answer: "" when it went through, or the code of why it did not."""
    from django.db import transaction

    try:
        with transaction.atomic():
            run()
    except Conflict as error:
        return error.code or "gone"
    except (NotFound, Forbidden, InvalidInput):
        return "gone"
    return ""


def _record(row: Message, value: str) -> None:
    row.answer, row.answered_at = value, timezone.now()
    row.save(update_fields={"answer", "answered_at"})


def answer(visit: PublicLinkVisit) -> PublicLinkPage:
    """GET: the appointment and what can be done, or the page of ``acao``. POST ``acao``: the answer."""
    from applications.med_scheduling.service_api import SchedulingService

    row = Message.objects.filter(pk=visit.record_id, link_id=visit.link_id).first()
    if row is None or row.subject_id is None or row.subject_starts_at is None:
        return _page({"closed": UNUSABLE, "clinics": clinics_of(None)}, status=404)
    scheduling = SchedulingService()
    try:
        notice = scheduling.appointment_notice(actor=None, appointment_id=row.subject_id)
    except NotFound:
        return _page({"closed": UNUSABLE, "clinics": clinics_of(None)}, status=404)
    context = _appointment_context(notice)
    posted = visit.method == "POST"
    if notice.status == "cancelled":
        if posted:
            return _page({**context, "closed": GONE}, status=409)
        return _page({**context, "done": "cancelled", "booking_url": _booking_url(visit.organization_id)})
    if notice.status not in ACTIVE:
        return _page({**context, "closed": GONE}, status=409)
    if notice.starts_at <= timezone.now():
        return _page({**context, "closed": REFUSALS["started"]}, status=409)
    asked = visit.form if posted else visit.query
    action = asked.get("acao", "")
    movable = _movable(notice)
    context["can_move"] = movable is not None
    if not posted:
        if action == MOVE and movable is not None:
            return _slots(asked, context, notice, movable)
        return _page({**context, "cancelling": action == CANCEL})
    if action not in (CONFIRM, MOVE, CANCEL):
        return _page({**context, "error": gettext("Escolha confirmar, remarcar ou cancelar.")}, status=400)
    seen = timetable.parse_moment(asked.get("inicio"))
    if seen is None or seen != notice.starts_at:
        # The clinic moved it while the page was open: nothing is taken; the page shows the new time.
        return _page({**context, "error": MOVED}, status=409)
    if action == MOVE:
        return _move(row, asked, context, notice, movable, seen)
    method = scheduling.confirm_by_patient if action == CONFIRM else scheduling.cancel_by_patient
    code = _refused(lambda: method(actor=None, appointment_id=row.subject_id, expected_starts_at=seen))
    if code:
        return _not_taken(row, context, code)
    if action == CONFIRM:
        _record(row, "confirmed")
        return _page({**context, "done": "confirmed"})
    _record(row, "cancelled")
    return _page({**context, "done": "cancelled", "booking_url": _booking_url(visit.organization_id)})


def _not_taken(row: Message, context: dict[str, Any], code: str) -> PublicLinkPage:
    """The agenda refused the answer: the appointment as it is now when it moved, or why it is closed."""
    from applications.med_scheduling.service_api import SchedulingService

    if code in ("stale", "rescheduled"):
        notice = SchedulingService().appointment_notice(actor=None, appointment_id=row.subject_id)
        return _page({**context, **_appointment_context(notice), "error": MOVED}, status=409)
    return _page({**context, "closed": REFUSALS.get(code, GONE)}, status=409)


def _slots(
    asked: Any, context: dict[str, Any], notice: Any, movable: Any, *, error: Any = "", status: int = 200
) -> PublicLinkPage:
    """A week of free times, as the portal shows it; the one chosen comes back in ``quando``."""
    from applications.med_scheduling.service_api import SchedulingService

    zone = _zone(notice)
    today = timezone.now().astimezone(zone).date()
    first = timetable.first_day(asked.get("de"), today)
    found = SchedulingService().public_slots(
        actor=None,
        schedule_id=movable.schedule_id,
        appointment_type_id=movable.appointment_type_id,
        start_date=first,
        end_date=first + timedelta(days=timetable.DAYS - 1),
    )
    chosen = None if error else timetable.parse_moment(asked.get("quando"))
    week = timetable.week(found, first=first, today=today, zone=zone, chosen=chosen)
    if week["picked"]:
        context["picked_moment"] = timetable.when(week["picked"], zone)
    return _page(
        {**context, **week, "moving": True, "error": error, "base_query": urlencode({"acao": MOVE})}, status=status
    )


def _move(row: Message, asked: Any, context: dict[str, Any], notice: Any, movable: Any, seen: Any) -> PublicLinkPage:
    from applications.med_scheduling.service_api import SchedulingService

    if movable is None:
        return _page({**context, "error": gettext("Para remarcar esta consulta, fale com a clínica.")}, status=409)
    chosen = timetable.parse_moment(asked.get("quando"))
    if chosen is None:
        return _slots(asked, context, notice, movable, error=gettext("Escolha um horário."), status=400)
    scheduling = SchedulingService()
    code = _refused(
        lambda: scheduling.reschedule_by_patient(
            actor=None,
            appointment_id=row.subject_id,
            patient_id=notice.patient_id,
            starts_at=chosen,
            expected_starts_at=seen,
        )
    )
    if code == "slot_unavailable":
        return _slots(asked, context, notice, movable, error=REFUSALS[code], status=409)
    if code:
        return _not_taken(row, context, code)
    _record(row, "rescheduled")
    moved = scheduling.appointment_notice(actor=None, appointment_id=row.subject_id)
    return _page({**context, **_appointment_context(moved), "done": "moved", "reminded": _reminded(moved)})


OFFER_TEMPLATE = "med_messages/public_offer.html"
OFFER_GONE = gettext_lazy("Esta oferta não vale mais. Você continua na lista de espera.")


def offer(visit: PublicLinkVisit) -> PublicLinkPage:
    """GET: the freed time and the two buttons. POST ``action=accept|decline``: take it or pass it on."""
    from applications.med_scheduling.service_api import SchedulingService

    from .waitlist import offer_next

    row = Message.objects.filter(pk=visit.record_id, link_id=visit.link_id, kind="med_messages.waitlist_offer").first()
    scheduling = SchedulingService()
    notice = None
    if row is not None and row.subject_id and row.waitlist_entry_id and row.subject_starts_at:
        try:
            notice = scheduling.appointment_notice(actor=None, appointment_id=row.subject_id)
        except NotFound:
            notice = None
    if notice is None:
        return PublicLinkPage(OFFER_TEMPLATE, {"closed": UNUSABLE, "clinics": clinics_of(None)}, status=404)
    # The time offered, not the appointment's: the freed one may have been moved since.
    zone = _zone(notice)
    context: dict[str, Any] = {
        **contact_of(notice),
        "moment": timetable.when(row.subject_starts_at, zone),
        "professional": notice.professional_name,
        "place": _place(notice)[0],
    }
    if row.subject_starts_at <= timezone.now():
        return PublicLinkPage(OFFER_TEMPLATE, {**context, "closed": OFFER_GONE}, status=409)
    if visit.method != "POST":
        return PublicLinkPage(OFFER_TEMPLATE, context)
    action = visit.form.get("action", "")
    if action == "decline":
        row.answer, row.answered_at = "declined", timezone.now()
        row.save(update_fields={"answer", "answered_at"})
        offer_next(row.subject_id)
        return PublicLinkPage(OFFER_TEMPLATE, {**context, "done": "declined"})
    if action != "accept":
        error = gettext("Escolha aceitar ou recusar o horário.")
        return PublicLinkPage(OFFER_TEMPLATE, {**context, "error": error}, status=400)
    try:
        scheduling.book_from_waitlist_by_patient(
            actor=None,
            entry_id=row.waitlist_entry_id,
            schedule_id=notice.schedule_id,
            starts_at=row.subject_starts_at,
        )
    except Conflict as error:
        if error.code == "slot_taken":
            # A refused answer (4xx) changes nothing: the core rolls the visit back and keeps the link.
            taken = gettext("Este horário já foi ocupado por outro paciente. Você continua na lista de espera.")
            return PublicLinkPage(OFFER_TEMPLATE, {**context, "closed": taken}, status=409)
        return PublicLinkPage(OFFER_TEMPLATE, {**context, "closed": OFFER_GONE}, status=409)
    except (NotFound, Forbidden, InvalidInput):
        return PublicLinkPage(OFFER_TEMPLATE, {**context, "closed": OFFER_GONE}, status=409)
    row.answer, row.answered_at = "accepted", timezone.now()
    row.save(update_fields={"answer", "answered_at"})
    return PublicLinkPage(OFFER_TEMPLATE, {**context, "done": "accepted"})


SURVEY_TEMPLATE = "med_messages/public_survey.html"
SCORES = tuple(range(11))


def survey(visit: PublicLinkVisit) -> PublicLinkPage:
    """GET: the 0-10 score and the comment. POST: the answer, once (the link has one use)."""
    from django.db import IntegrityError, transaction

    from applications.med_scheduling.service_api import SchedulingService

    from .models import SurveyResponse

    row = Message.objects.filter(pk=visit.record_id, link_id=visit.link_id, kind="med_messages.survey").first()
    notice = None
    if row is not None and row.subject_id:
        try:
            notice = SchedulingService().appointment_notice(actor=None, appointment_id=row.subject_id)
        except NotFound:
            notice = None
    if notice is None:
        return PublicLinkPage(SURVEY_TEMPLATE, {"closed": UNUSABLE, "clinics": clinics_of(None)}, status=404)
    values = services.notice_values(notice)
    context: dict[str, Any] = {"data": values["data"], "profissional": values["profissional"], "scores": SCORES}
    context.update(contact_of(notice))
    if row.answer:
        return PublicLinkPage(SURVEY_TEMPLATE, {**context, "closed": gettext("Esta pesquisa já foi respondida.")}, 409)
    if visit.method != "POST":
        return PublicLinkPage(SURVEY_TEMPLATE, context)
    score_text = visit.form.get("score", "")
    comment = visit.form.get("comment", "").strip()
    errors = []
    if score_text not in {str(value) for value in SCORES}:
        errors.append(gettext("Escolha uma nota de 0 a 10."))
    if len(comment) > 1000:
        errors.append(gettext("Escreva um comentário de até 1000 caracteres."))
    if errors:
        return PublicLinkPage(SURVEY_TEMPLATE, {**context, "error": " ".join(errors), "comment": comment}, 400)
    try:
        with transaction.atomic():
            SurveyResponse(
                organization_id=row.organization_id,
                center_id=row.center_id,
                message=row,
                schedule_id=notice.schedule_id,
                professional_name=notice.professional_name[:200],
                score=int(score_text),
                comment=comment,
            ).save()
    except IntegrityError:
        return PublicLinkPage(SURVEY_TEMPLATE, {**context, "closed": gettext("Esta pesquisa já foi respondida.")}, 409)
    row.answer, row.answered_at = "answered", timezone.now()
    row.save(update_fields={"answer", "answered_at"})
    return PublicLinkPage(SURVEY_TEMPLATE, {**context, "done": True})


UNSUBSCRIBE_TEMPLATE = "med_messages/public_unsubscribe.html"


def unsubscribe(visit: PublicLinkVisit) -> PublicLinkPage:
    """GET: one button to stop the campaigns. POST: the marketing consent revoked, at once (#129).

    The GET changes nothing, since a message app may open the link to preview it; the patient's one
    tap is the button. The page names only the clinic, never the patient or the campaign.
    """
    from applications.med_patients.service_api import PatientService

    row = (
        Message.objects.select_related("campaign")
        .filter(pk=visit.record_id, link_id=visit.link_id, kind=services.CAMPAIGN_KIND)
        .first()
    )
    closed = {"closed": UNUSABLE, "clinics": clinics_of(None)}
    if row is None or row.campaign is None:
        return PublicLinkPage(UNSUBSCRIBE_TEMPLATE, closed, status=404)
    context: dict[str, Any] = {"clinic": row.campaign.clinic_name, "clinics": closed["clinics"]}
    if visit.method != "POST":
        return PublicLinkPage(UNSUBSCRIBE_TEMPLATE, context)
    try:
        PatientService().revoke_consent_by_patient(
            actor=None, patient_id=row.patient_id, purpose=services.MARKETING_PURPOSE
        )
    except Conflict as error:
        if error.code != "not_granted":
            return PublicLinkPage(UNSUBSCRIBE_TEMPLATE, closed, status=409)
        # Already without the consent (revoked at the clinic, or by another message): the answer is the same.
    except (NotFound, Forbidden, InvalidInput):
        return PublicLinkPage(UNSUBSCRIBE_TEMPLATE, closed, status=404)
    row.answer, row.answered_at = "unsubscribed", timezone.now()
    row.save(update_fields={"answer", "answered_at"})
    return PublicLinkPage(UNSUBSCRIBE_TEMPLATE, {**context, "done": True})
