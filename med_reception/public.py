"""The public pages of the reception's devices and of the check-in link, without an account.

The core checks the link (``/l/<org>/<token>/``: unknown, revoked or of another organization is
its neutral page), throttles it and calls these handlers in ``system_context`` of the
organization. A handler never sees the request, a session or a member.

- ``panel``: the panel of the waiting room (permanent link, GET only), refreshed by the page
  itself; it shows the arrival number or the initials and the room, never a name.
- ``kiosk`` and ``desk_qr``: the kiosk and the reception's QR code (permanent links that take a
  form, alaorneto/skeleton#1453). The patient types the CPF and the birth date; the answer is
  "chegada registrada" or "procure a recepção", the same for a CPF unknown, of nobody with an
  appointment today or of an appointment that cannot take the arrival. Each refusal (401) counts
  against the link's ``failure_limit``: past it the core answers 429 without calling here.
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

from skeleton.service_api import Conflict, NotFound
from skeleton.service_api.public_links import PublicLinkPage, PublicLinkVisit

from .models import CheckIn, Device
from .service_api import panel_calls

PANEL = "med_reception/public_panel.html"
KIOSK = "med_reception/public_kiosk.html"
CHECK_IN = "med_reception/public_check_in.html"
# Seconds between two refreshes of the panel.
REFRESH = 10
TYPED_DATE = re.compile(r"\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*\Z")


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
        {"current": calls[0] if calls else None, "previous": calls[1:], "refresh": REFRESH, "name": device.name},
    )


def _birth_date(text: str) -> date | None:
    found = TYPED_DATE.fullmatch(text or "")
    if found is None:
        return None
    day, month, year = (int(part) for part in found.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _identified(visit: PublicLinkVisit, kind: str) -> HttpResponse | PublicLinkPage:
    """The kiosk's form (GET) and the arrival of the patient who typed the CPF and the birth date (POST)."""
    from applications.med_patients.service_api import PatientService
    from applications.med_scheduling.service_api import SchedulingService

    device = _device(visit, kind)
    if device is None:
        return HttpResponse(status=404)
    context: dict[str, Any] = {"kiosk": kind == Device.Kind.KIOSK}
    if visit.method != "POST":
        return PublicLinkPage(KIOSK, context)
    cpf = visit.form.get("cpf", "")[:20]
    birth_date = _birth_date(visit.form.get("birth_date", "")[:20])
    notice = None
    if birth_date is not None:
        patient_id = PatientService().recognize_patient(actor=None, cpf=cpf, birth_date=birth_date)
        if patient_id is not None:
            try:
                notice = SchedulingService().check_in_by_patient(actor=None, patient_id=patient_id)
            except (Conflict, NotFound):
                notice = None
    if notice is None:
        # The same answer for every refusal; the core counts it (``failure_limit``).
        return PublicLinkPage(KIOSK, {**context, "refused": True, "last": visit.failures_left <= 1}, status=401)
    _record_arrival(notice, CheckIn.Via(kind))
    return PublicLinkPage(KIOSK, {**context, "arrived": True, "time": _local_time(notice)})


def kiosk(visit: PublicLinkVisit) -> HttpResponse | PublicLinkPage:
    return _identified(visit, Device.Kind.KIOSK)


def desk_qr(visit: PublicLinkVisit) -> HttpResponse | PublicLinkPage:
    return _identified(visit, Device.Kind.DESK_QR)


def _local_time(notice: Any) -> str:
    """The appointment's hour on its practice's clock."""
    return notice.starts_at.astimezone(ZoneInfo(notice.timezone)).strftime("%H:%M")


def _record_arrival(notice: Any, via: str) -> None:
    """Note on the appointment's check-in how the arrival came (the counts of the reception's page)."""
    row = CheckIn.objects.select_for_update().filter(appointment_id=notice.appointment_id).first()
    if row is None:
        from .integration import check_in_row

        row = check_in_row(notice.appointment_id, notice.patient_id, notice.starts_at)
        if row is None:
            return
    if row.arrived_at is None:
        row.arrived_at = timezone.now()
        row.via = via
        row.save()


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
    context: dict[str, Any] = {"clinic": notice.clinic_name, "time": _local_time(notice)}
    if visit.method != "POST":
        return PublicLinkPage(CHECK_IN, {**context, "arrived": notice.status == "arrived"})
    try:
        answered = SchedulingService().check_in_by_patient(
            actor=None, appointment_id=row.appointment_id, patient_id=row.patient_id
        )
    except Conflict as error:
        # A refused arrival (another day, cancelled) spends nothing: the link stays for its day.
        return PublicLinkPage(CHECK_IN, {**context, "refused": error.code}, status=409)
    _record_arrival(answered, CheckIn.Via.LINK)
    return PublicLinkPage(CHECK_IN, {**context, "arrived": True, "done": True})
