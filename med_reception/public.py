"""The public pages of the reception's devices and of the check-in link, without an account.

The core checks the link (``/l/<org>/<token>/``: unknown, revoked or of another organization is
its neutral page), throttles it and calls these handlers in ``system_context`` of the
organization. A handler never sees the request, a session or a member.

- ``panel``: the panel of the waiting room (permanent link, GET only), refreshed by the page
  itself; it shows the arrival number or the initials and the room, never a name.
- ``kiosk`` and ``desk_qr``: the kiosk and the reception's QR code (permanent links that take a
  form, alaorneto/skeleton#1453). The patient types the CPF and the birth date: one step at a time
  on the kiosk (#229), both on one page on the phone. The answer is "chegada registrada" or "não
  encontramos", the same for a CPF unknown, of nobody with an appointment today or of an
  appointment that cannot take the arrival. Each refusal (401) counts against the link's
  ``failure_limit``: past it the core answers 429 without calling here. The first step of the kiosk
  only checks that eleven digits came and never asks the registry, so it tells nothing of a CPF; the
  CPF goes to the second step in the body of the form, never in an address.
- ``check_in``: the single-use link of an appointment (#123), sent by the Mensagens app; a POST that
  registers the arrival spends it.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any
from zoneinfo import ZoneInfo

from django.http import HttpResponse
from django.utils import timezone
from django.utils.translation import gettext

from skeleton.service_api import Conflict, NotFound
from skeleton.service_api.public_links import PublicLinkPage, PublicLinkVisit

from .models import CheckIn, Device
from .service_api import panel_calls, panel_label

PANEL = "med_reception/public_panel.html"
KIOSK = "med_reception/public_kiosk.html"
DESK_QR = "med_reception/public_desk_qr.html"
CHECK_IN = "med_reception/public_check_in.html"
# Seconds between two refreshes of the panel.
REFRESH = 10
# Seconds the kiosk keeps an answer, and an unfinished step, on the screen before it goes back to the start.
KIOSK_ANSWER = 12
KIOSK_IDLE = 60
# With or without the slashes: the numeric keyboard of a phone has none.
TYPED_DATE = re.compile(r"\s*(?:(\d{1,2})/(\d{1,2})/(\d{4})|(\d{2})(\d{2})(\d{4}))\s*\Z")
CPF_DIGITS = 11
OPEN = frozenset({"scheduled", "confirmed"})


def _device(visit: PublicLinkVisit, kind: str) -> Device | None:
    return Device.objects.filter(pk=visit.record_id, kind=kind, is_active=True).first()


def panel(visit: PublicLinkVisit) -> HttpResponse | PublicLinkPage:
    """The calls of today of the panel's room (or of every room), the latest one in large type."""
    device = _device(visit, Device.Kind.PANEL)
    if device is None:
        return HttpResponse(status=404)
    calls = panel_calls(device)
    return PublicLinkPage(
        PANEL,
        {
            "current": calls[0] if calls else None,
            "previous": calls[1:],
            "refresh": REFRESH,
            "name": device.name,
            "now": timezone.now(),
            "zone": _panel_zone(calls),
        },
    )


def _panel_zone(calls: tuple[Any, ...]) -> str:
    """The clock of the practice that called last; the clinic's while nobody was called."""
    from applications.med_patients.service_api import clinic_timezone
    from applications.med_scheduling.service_api import SchedulingService

    if calls:
        try:
            return SchedulingService().appointment_notice(actor=None, appointment_id=calls[0].appointment_id).timezone
        except NotFound:
            pass
    return clinic_timezone(actor=None).name


def _birth_date(text: str) -> date | None:
    found = TYPED_DATE.fullmatch(text or "")
    if found is None:
        return None
    day, month, year = (int(part) for part in found.groups() if part is not None)
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _arrival(cpf: str, typed_date: str) -> Any:
    """The notice of the appointment of today that took the arrival, or ``None`` for any refusal."""
    from applications.med_patients.service_api import PatientService
    from applications.med_scheduling.service_api import SchedulingService

    birth_date = _birth_date(typed_date[:20])
    if birth_date is None:
        return None
    patient_id = PatientService().recognize_patient(actor=None, cpf=cpf[:20], birth_date=birth_date)
    if patient_id is None:
        return None
    try:
        return SchedulingService().check_in_by_patient(actor=None, patient_id=patient_id)
    except (Conflict, NotFound):
        return None


def kiosk(visit: PublicLinkVisit) -> HttpResponse | PublicLinkPage:
    """The kiosk, one step at a time: the CPF, the birth date and the answer; it goes back to the start by itself."""
    if _device(visit, Device.Kind.KIOSK) is None:
        return HttpResponse(status=404)
    if visit.method != "POST":
        return PublicLinkPage(KIOSK, _step(1))
    cpf = visit.form.get("cpf", "")[:20]
    if "back" in visit.form:
        return PublicLinkPage(KIOSK, _step(1, cpf=cpf))
    if len(re.sub(r"\D", "", cpf)) != CPF_DIGITS:
        # Only the length: whether the number is of someone is never told here.
        return PublicLinkPage(KIOSK, _step(1, cpf=cpf, incomplete=True))
    if "birth_date" not in visit.form:
        return PublicLinkPage(KIOSK, _step(2, cpf=cpf))
    notice = _arrival(cpf, visit.form.get("birth_date", ""))
    if notice is None:
        # The same answer for every refusal; the core counts it (``failure_limit``).
        return PublicLinkPage(
            KIOSK, {"refused": True, "last": visit.failures_left <= 1, "back_after": KIOSK_ANSWER}, status=401
        )
    _record_arrival(notice, CheckIn.Via.KIOSK)
    return PublicLinkPage(KIOSK, {"arrived": True, **_call(notice), "back_after": KIOSK_ANSWER})


def _step(number: int, *, cpf: str = "", incomplete: bool = False) -> dict[str, Any]:
    labels = ((1, gettext("CPF")), (2, gettext("Nascimento")))
    return {
        "step": number,
        "steps": [
            {"number": position, "label": label, "current": position == number, "done": position < number}
            for position, label in labels
        ],
        "cpf": cpf,
        "incomplete": incomplete,
        "idle": KIOSK_IDLE,
    }


def desk_qr(visit: PublicLinkVisit) -> HttpResponse | PublicLinkPage:
    """The reception's QR code, on the patient's phone: the CPF and the birth date on one page."""
    if _device(visit, Device.Kind.DESK_QR) is None:
        return HttpResponse(status=404)
    if visit.method != "POST":
        return PublicLinkPage(DESK_QR, {"clinics": clinics_of(None)})
    notice = _arrival(visit.form.get("cpf", ""), visit.form.get("birth_date", ""))
    if notice is None:
        return PublicLinkPage(
            DESK_QR, {"refused": True, "last": visit.failures_left <= 1, "clinics": clinics_of(None)}, status=401
        )
    _record_arrival(notice, CheckIn.Via.DESK_QR)
    return PublicLinkPage(DESK_QR, {"arrived": True, **_call(notice), "clinics": clinics_of(notice)})


def clinics_of(notice: Any) -> tuple[Any, ...]:
    """The clinic at the foot of the page: the practice of the appointment when there are several, or all of them."""
    from applications.med_scheduling.service_api import SchedulingService

    found = SchedulingService().clinic_contacts(actor=None)
    if notice is None or len(found) < 2:
        return found
    wanted = tuple(" ".join(text.split()) for text in (notice.clinic_name, notice.clinic_address, notice.clinic_phone))
    return tuple(item for item in found if (item.name, item.address, item.phone) == wanted)[:1] or found


def _call(notice: Any) -> dict[str, Any]:
    """How the panel will call the person: the number of the arrival in an arrival-order session, or the initials."""
    return {"arrival_number": notice.arrival_number, "label": panel_label(notice)}


def _local_time(notice: Any) -> str:
    """The appointment's hour on its practice's clock."""
    return notice.starts_at.astimezone(ZoneInfo(notice.timezone)).strftime("%H:%M")


def _record_arrival(notice: Any, via: str) -> CheckIn | None:
    """Note on the appointment's check-in how the arrival came (the counts of the reception's page)."""
    row = CheckIn.objects.select_for_update().filter(appointment_id=notice.appointment_id).first()
    if row is None:
        from .integration import check_in_row

        row = check_in_row(notice.appointment_id, notice.patient_id, notice.starts_at)
        if row is None:
            return None
    if row.arrived_at is None:
        row.arrived_at = timezone.now()
        row.via = via
        row.save()
    return row


def check_in(visit: PublicLinkVisit) -> HttpResponse | PublicLinkPage:
    """The patient's link of one appointment: the time (GET) and the arrival (POST, which spends the link)."""
    from applications.med_scheduling.service_api import SchedulingService

    row = CheckIn.objects.filter(pk=visit.record_id).first()
    if row is None:
        return HttpResponse(status=404)
    try:
        notice = SchedulingService().appointment_notice(actor=None, appointment_id=row.appointment_id)
    except NotFound:
        return HttpResponse(status=404)
    zone = ZoneInfo(notice.timezone)
    today = notice.starts_at.astimezone(zone).date() == timezone.now().astimezone(zone).date()
    already = notice.status == "arrived"
    context: dict[str, Any] = {
        "clinics": clinics_of(notice),
        "time": _local_time(notice),
        "day": notice.starts_at.astimezone(zone).date(),
        "today": today,
        "can_tell": today and notice.status in OPEN,
    }
    if visit.method != "POST":
        return PublicLinkPage(CHECK_IN, {**context, "arrived": already, **(_call(notice) if already else {})})
    try:
        answered = SchedulingService().check_in_by_patient(
            actor=None, appointment_id=row.appointment_id, patient_id=row.patient_id
        )
    except Conflict:
        # A refused arrival (another day, cancelled) spends nothing: the link stays for its day.
        return PublicLinkPage(CHECK_IN, {**context, "refused": True, "can_tell": False}, status=409)
    noted = _record_arrival(answered, CheckIn.Via.LINK)
    # The hour only when it is the one of this answer: the reception may have registered the arrival before.
    told_at = noted.arrived_at.astimezone(zone).strftime("%H:%M") if noted and not already else ""
    return PublicLinkPage(CHECK_IN, {**context, "arrived": True, **_call(answered), "arrived_time": told_at})
