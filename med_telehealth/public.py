"""The public pages of the teleconsultation, without an account: the patient's room, the professional's entry, the PDF.

The core checks the link (``/l/<org>/<token>/``: unknown, revoked, expired or of another organization is
its neutral page), throttles it and calls these handlers in ``system_context`` of the organization;
a handler never sees the request, a session or a member. Here, and only here, the app's secret is
read (``AppSecretService``) to sign the provider's credential of one person for one room.

- ``patient``: the patient's link (sent before the appointment, handed by the clinic or opened from
  the portal). A GET shows when the room opens, with whom, and the term; a POST with the term
  accepted records the acceptance on the room and the consent at Medvita Core, tells the arrival to
  the schedule and redirects to the room. Each entry spends one of the link's uses.
- ``professional``: the professional's entry link of a few minutes, issued by ``TelehealthService.enter``
  for the professional of the schedule: a GET redirects to the room as the one who moderates it.
- ``document``: a document of the teleconsultation sent to the patient (#22): the PDF as sealed.
"""

from __future__ import annotations

from typing import Any
from zoneinfo import ZoneInfo

from django.http import HttpResponse, HttpResponseRedirect
from django.utils import timezone

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.service_api.public_links import PublicLinkDocument, PublicLinkPage, PublicLinkVisit

from .backends import PATIENT, PROFESSIONAL, Participant, ProviderSettings, backend
from .models import Room, SentDocument

PAGE = "med_telehealth/public_room.html"
UNAVAILABLE = "med_telehealth/public_unavailable.html"


def provider_settings() -> ProviderSettings:
    """The platform's video server: its address, app id and secret (instance secrets), read in ``system_context``."""
    from skeleton.service_api.app_secrets import AppSecretService

    from .service_api import SECRET_NAME

    secrets = AppSecretService()

    def value(name: str) -> str:
        found = secrets.get(actor=None, name=name)
        return found.reveal().strip() if found is not None else ""

    return ProviderSettings(
        domain=value("jitsi_domain").lower(), app_id=value("jitsi_app_id"), secret=value(SECRET_NAME)
    )


def _redirect(url: str) -> HttpResponse:
    """303 to the room: the address carries the person's credential and is never logged nor kept."""
    response = HttpResponseRedirect(url, status=303)
    response["Cache-Control"] = "no-store"
    return response


def clinics_of(notice: Any) -> tuple[Any, ...]:
    """The clinic at the foot of the page: the practice of the appointment when there are several, or all of them."""
    from applications.med_scheduling.service_api import SchedulingService

    found = SchedulingService().clinic_contacts(actor=None)
    if notice is None or len(found) < 2:
        return found
    wanted = tuple(" ".join(text.split()) for text in (notice.clinic_name, notice.clinic_address, notice.clinic_phone))
    return tuple(item for item in found if (item.name, item.address, item.phone) == wanted)[:1] or found


def _contact(notice: Any) -> dict[str, Any]:
    """The clinic on every page of a link (#230): its name, and the foot with how to reach it (#227)."""
    return {"clinic": getattr(notice, "clinic_name", "") or "", "clinics": clinics_of(notice)}


def _notice(row: Room | None) -> Any:
    """The appointment's notice of Medvita Core, or ``None`` without a room or an appointment."""
    from applications.med_scheduling.service_api import SchedulingService

    if row is None:
        return None
    try:
        return SchedulingService().appointment_notice(actor=None, appointment_id=row.appointment_id)
    except NotFound:
        return None


def _unavailable(reason: str, status: int, notice: Any = None, **context: Any) -> PublicLinkPage:
    """Why the link does not open, what to do and how to talk to the clinic."""
    return PublicLinkPage(UNAVAILABLE, {"reason": reason, **_contact(notice), **context}, status)


def _join(row: Room, participant: Participant, notice: Any, retry_url: str) -> HttpResponse | PublicLinkPage:
    from .service_api import window

    settings = provider_settings()
    if not settings.ready:
        return _unavailable("provider", 503, notice, retry_url=retry_url)
    opens, closes = window(row.starts_at, row.ends_at)
    url = backend().join_url(
        settings=settings, room=row.name, participant=participant, not_before=opens, expires_at=closes
    )
    return _redirect(url)


def _context(row: Room, notice: Any) -> dict[str, Any]:
    from .service_api import TERM_PARAGRAPHS, TERM_TITLE, TERM_VERSION, window

    zone = ZoneInfo(notice.timezone)
    opens, closes = window(row.starts_at, row.ends_at)
    now = timezone.now()
    return {
        **_contact(notice),
        "professional": notice.professional_name,
        "day": row.starts_at.astimezone(zone).strftime("%d/%m/%Y"),
        "time": row.starts_at.astimezone(zone).strftime("%H:%M"),
        "today": row.starts_at.astimezone(zone).date() == now.astimezone(zone).date(),
        "opens": opens.astimezone(zone).strftime("%H:%M"),
        "early": now < opens,
        "ended": now > closes,
        "term_title": TERM_TITLE,
        "term": TERM_PARAGRAPHS,
        "term_version": TERM_VERSION,
    }


def _accept(row: Room) -> None:
    """The patient's acceptance of the term for this teleconsultation, and the consent at Medvita Core."""
    from applications.med_patients.service_api import PatientService

    from .service_api import PURPOSE, TERM_VERSION

    now = timezone.now()
    try:
        consent = PatientService().grant_consent_by_patient(
            actor=None, patient_id=row.patient_id, purpose=PURPOSE, term_version=TERM_VERSION
        )
    except (Conflict, NotFound, InvalidInput, Forbidden):
        consent = None
    # The acceptance of this teleconsultation (CFM 2.314/2022, art. 15) is the room's: each call has its own.
    row.consent_id = consent.sysid if consent is not None else None
    row.consented_at = now
    row.term_version = TERM_VERSION


def _arrived(row: Room) -> None:
    """The patient in the room is the arrival of the appointment, for the schedule's queue."""
    from applications.med_scheduling.service_api import SchedulingService

    try:
        SchedulingService().check_in_by_patient(actor=None, appointment_id=row.appointment_id)
    except (Conflict, NotFound):
        pass


def patient(visit: PublicLinkVisit) -> HttpResponse | PublicLinkPage:
    """The patient's room: the term and the entry (POST), inside the room's window."""
    row = Room.objects.select_for_update().filter(pk=visit.record_id).first()
    notice = _notice(row)
    if row is None or notice is None or row.status != Room.Status.OPEN:
        return _unavailable("closed", 404, notice)
    context = _context(row, notice)
    if visit.method != "POST":
        return PublicLinkPage(PAGE, context)
    if context["early"] or context["ended"]:
        return PublicLinkPage(PAGE, context, 409)
    if visit.form.get("agree") != "1":
        return PublicLinkPage(PAGE, {**context, "missing": True}, 400)
    _accept(row)
    _arrived(row)
    now = timezone.now()
    if row.patient_joined_at is None:
        row.patient_joined_at = now
    row.patient_entries = min(row.patient_entries + 1, 32000)
    row.save()
    first = notice.code or "paciente"
    return _join(row, Participant(PATIENT, "Paciente", f"patient-{first}"), notice, visit.url)


def professional(visit: PublicLinkVisit) -> HttpResponse | PublicLinkPage:
    """The professional's entry: straight to the room, as the one who moderates it."""
    from .service_api import window

    row = Room.objects.filter(pk=visit.record_id).first()
    notice = _notice(row)
    if (
        row is None
        or notice is None
        or row.status != Room.Status.OPEN
        or timezone.now() > window(row.starts_at, row.ends_at)[1]
    ):
        return _unavailable("closed", 404, notice)
    person = Participant(PROFESSIONAL, notice.professional_name or "Profissional", f"professional-{row.schedule_id}")
    return _join(row, person, notice, visit.url)


def document(visit: PublicLinkVisit) -> Any:
    """The PDF of a document sent after the teleconsultation, when the link is the document's latest."""
    row = SentDocument.objects.filter(pk=visit.record_id).only("link_id", "room_id").first()
    if row is None or row.link_id != visit.link_id or not visit.has_document or visit.method != "GET":
        room = Room.objects.filter(pk=row.room_id).first() if row is not None else None
        return _unavailable("document", 404, _notice(room))
    return PublicLinkDocument()
