"""Pages of the portal: only services marked ``allow_external``, authorized by the app's link with the person."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from applications.med_finance.service_api import FinanceService
from applications.med_patients.service_api import clinic_timezone
from applications.med_records.service_api import RecordsService
from applications.med_scheduling.service_api import SchedulingService
from skeleton.service_api import Conflict
from skeleton.web.views import portal_page

from . import home as home_page
from . import timetable
from .integration import LINK_STATUS
from .service_api import PortalService

# What the agenda refuses at booking time, said to the person in plain words.
BOOKING_REFUSALS = {
    "slot_unavailable": gettext_lazy("Este horário acabou de ser ocupado. Escolha outro."),
    "rate_limited": gettext_lazy("Muitas marcações em pouco tempo. Tente de novo mais tarde ou ligue para a clínica."),
    "patient_inactive": gettext_lazy("O cadastro deste paciente não está ativo. Fale com a clínica."),
    "processing_restricted": gettext_lazy("O cadastro deste paciente está restrito. Fale com a clínica."),
}


def _zone(request: HttpRequest) -> ZoneInfo:
    """The clinic's clock: the hours of the agenda are the clinic's, whatever the person's zone."""
    return ZoneInfo(clinic_timezone(actor=request.user).name)


def _clinics(request: HttpRequest) -> tuple[Any, ...]:
    """The foot of every page of the portal, "Falar com a clínica": the practices, as the agenda has them.

    All of them: the portal is of the organization, and the agenda does not say here which practice an
    appointment or a schedule is of.
    """
    return SchedulingService().clinic_contacts(actor=request.user)


def _panel(organization_id: UUID, appointment: Any, eyebrow: str, **known: Any) -> dict[str, Any]:
    patients = known["patients"]
    return home_page.panel(
        appointment,
        rows=known["rows"],
        acting=frozenset(item.sysid for item in patients if "act" in item.scopes),
        movable=frozenset(item.sysid for item in known["schedules"]),
        names=home_page.names_to_show(patients),
        zone=known["zone"],
        organization_id=organization_id,
        eyebrow=eyebrow,
    )


def _known(request: HttpRequest, organization_id: UUID) -> dict[str, Any]:
    """The patients, the appointments to come, the schedules open to them and what is left to do."""
    patients = PortalService().my_patients(actor=request.user)
    acting = any("act" in patient.scopes for patient in patients)
    follows = any("appointments" in patient.scopes for patient in patients)
    terms = PortalService().terms_to_accept(actor=request.user) if acting else ()
    return {
        "patients": patients,
        "acting": acting,
        "follows": follows,
        "schedules": SchedulingService().public_schedules(actor=request.user) if acting else (),
        "appointments": home_page.coming(SchedulingService().portal_appointments(actor=request.user))
        if follows
        else [],
        "rows": home_page.tasks(request, organization_id, patients, terms) if patients else [],
        "zone": _zone(request) if patients else None,
    }


@portal_page
@require_safe
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The next appointment, what is left to do and the way to the rest (#227)."""
    known = _known(request, organization_id)
    patients, rows, appointments = known["patients"], known["rows"], known["appointments"]
    top = home_page.pick(appointments, rows)
    panel = _panel(organization_id, top, _("Sua próxima consulta"), **known) if top else None
    lead = panel["lead"] if panel else None
    names = home_page.names_to_show(patients)
    documents = any("documents" in patient.scopes for patient in patients)
    found = RecordsService().portal_documents(actor=request.user) if documents else ()
    receipts = any("receipts" in patient.scopes for patient in patients)
    booked = next((row for row in appointments if str(row.sysid) == request.GET.get("marcada")), None)
    return render(
        request,
        "med_portal/portal_home.html",
        {
            "organization_id": organization_id,
            "clinics": _clinics(request),
            "greeting": home_page.greeting(request.user, patients),
            "patients": patients,
            "followed": [patient for patient in patients if not patient.is_self],
            "follows": known["follows"],
            "panel": panel,
            "booked": home_page.booked_notice(booked, rows, known["zone"]) if booked else "",
            # What leads the panel is not said twice; a row without an action is only information.
            "tasks": [row for row in rows if row is not lead and row.get("action")],
            "others": [
                {
                    **home_page.describe(row, names, known["zone"]),
                    "action": {
                        "label": _("Abrir"),
                        "url": reverse("med_portal_portal:appointment", args=(organization_id, row.sysid)),
                        "subject": _("consulta de %(day)s") % {"day": timetable.short(row.starts_at, known["zone"])},
                    },
                }
                for row in appointments
                if row is not top
            ],
            "documents": home_page.recent(found),
            "names": names,
            "zone": known["zone"],
            "can_book": bool(known["schedules"]),
            "has_receipts": receipts and bool(FinanceService().portal_receipts(actor=request.user)),
            "has_documents": bool(found),
            "has_companions": known["acting"] and bool(PortalService().portal_companions(actor=request.user)),
            "links": home_page.links(request, organization_id) if patients else [],
        },
    )


@portal_page
@require_safe
def appointment(request: HttpRequest, organization_id: UUID, appointment_id: UUID) -> HttpResponse:
    """One appointment to come: when, with whom, and what the person can do about it (#227)."""
    known = _known(request, organization_id)
    found = next((row for row in known["appointments"] if row.sysid == appointment_id), None)
    if found is None:
        raise Http404
    panel = _panel(organization_id, found, _("Sua consulta"), **known)
    rows = [row for row in known["rows"] if row.get("appointment_id") == appointment_id and row is not panel["lead"]]
    return render(
        request,
        "med_portal/portal_appointment.html",
        {
            "organization_id": organization_id,
            "clinics": _clinics(request),
            "panel": panel,
            "code": found.code,
            "tasks": [row for row in rows if row.get("action")],
        },
    )


@portal_page
@require_POST
def change_appointment(request: HttpRequest, organization_id: UUID, appointment_id: UUID) -> HttpResponse:
    """ "Remarcar" and "Cancelar" (#227): a short link of the person to the page that does it, only in the redirect."""
    from .change import CANCEL, MOVE

    action = MOVE if request.POST.get("acao") == MOVE else CANCEL
    try:
        with transaction.atomic():
            issued = PortalService().change_link(actor=request.user, appointment_id=appointment_id)
    except Conflict:
        messages.error(request, _("Esta consulta não pode mais ser mudada por aqui."))
        return redirect("med_portal_portal:home", organization_id=organization_id)
    query = urlencode({"consulta": appointment_id, "acao": action})
    response = HttpResponseRedirect(f"{issued.url}?{query}", status=303)
    response["Cache-Control"] = "no-store"
    return response


@portal_page
@require_http_methods(["GET", "HEAD", "POST"])
def companions(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The companions the patient authorized (#193): what each sees, and "Retirar o acesso"."""
    service = PortalService()
    if request.method == "POST":
        try:
            with transaction.atomic():
                service.revoke_companion(actor=request.user, link_id=request.POST.get("link_id", ""))
        except Conflict:
            messages.error(request, _("Este acompanhante já não tinha acesso."))
        else:
            messages.success(request, _("O acompanhante não vê mais o paciente no portal."))
        return redirect("med_portal_portal:companions", organization_id=organization_id)
    return render(
        request,
        "med_portal/portal_companions.html",
        {
            "organization_id": organization_id,
            "clinics": _clinics(request),
            "companions": service.portal_companions(actor=request.user),
            "scope_labels": SCOPE_LABELS,
            "status_domain": LINK_STATUS,
        },
    )


SCOPE_LABELS = {
    "appointments": gettext_lazy("agenda"),
    "documents": gettext_lazy("documentos"),
    "receipts": gettext_lazy("recibos"),
}


METHODS = {
    "cash": gettext_lazy("dinheiro"),
    "pix": gettext_lazy("Pix"),
    "debit_card": gettext_lazy("cartão de débito"),
    "credit_card": gettext_lazy("cartão de crédito"),
    "bank_transfer": gettext_lazy("transferência"),
    "other": gettext_lazy("outro meio"),
}


@portal_page
@require_safe
def receipts(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The receipts of the person's patients, newest first: the second copy the patient asks for."""
    rows = FinanceService().portal_receipts(actor=request.user)
    context = {
        "organization_id": organization_id,
        "clinics": _clinics(request),
        "receipts": rows,
        "zone": _zone(request),
    }
    return render(request, "med_portal/portal_receipts.html", context)


@portal_page
@require_safe
def receipt(request: HttpRequest, organization_id: UUID, receipt_id: UUID) -> HttpResponse:
    """One receipt as it was issued, read again at each request, ready to print or save as PDF by the browser."""
    row = FinanceService().portal_receipt(actor=request.user, receipt_id=receipt_id)
    return render(
        request,
        "med_portal/portal_receipt.html",
        {
            "organization_id": organization_id,
            "clinics": _clinics(request),
            "receipt": row,
            "method": METHODS.get(row.method, row.method),
            "zone": _zone(request),
        },
    )


@portal_page
@require_safe
def documents(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The issued documents of the person's patients (#198), newest first, each with its PDF when generated."""
    names = {patient.sysid: patient.display_name for patient in PortalService().my_patients(actor=request.user)}
    rows = RecordsService().portal_documents(actor=request.user)
    return render(
        request,
        "med_portal/portal_documents.html",
        {
            "organization_id": organization_id,
            "clinics": _clinics(request),
            "documents": [(row, names.get(row.patient_id, "")) for row in rows],
            "zone": _zone(request),
        },
    )


@portal_page
@require_safe
def document_download(request: HttpRequest, organization_id: UUID, document_id: UUID, pdf_id: UUID) -> HttpResponse:
    """The PDF of an issued document (#198): the core's portal download, asked again on every request.

    The Medvita Core records the download in the chart's trail; the address carries only identifiers.
    """
    url = RecordsService().portal_document_url(actor=request.user, document_id=document_id, pdf_id=pdf_id)
    return redirect(url)


def booking_steps(organization_id: UUID, current: int) -> list[dict[str, Any]]:
    """The two steps of a booking, for the core's ``flow-steps.html``."""
    return [
        {
            "number": 1,
            "label": _("Com quem"),
            "current": current == 1,
            "done": current > 1,
            "url": reverse("med_portal_portal:booking", args=(organization_id,)),
        },
        {"number": 2, "label": _("Dia e hora"), "current": current == 2, "done": False, "url": ""},
    ]


@portal_page
@require_safe
def booking(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The schedules the clinic published for online booking, each with the kinds it offers."""
    schedules = SchedulingService().public_schedules(actor=request.user)
    return render(
        request,
        "med_portal/portal_booking.html",
        {
            "organization_id": organization_id,
            "clinics": _clinics(request),
            "schedules": schedules,
            "steps": booking_steps(organization_id, 1),
        },
    )


def _published(request: HttpRequest, schedule_id: UUID, type_id: UUID) -> tuple[Any, Any]:
    """The published schedule and kind, or 404 (a schedule or kind not published does not exist here)."""
    schedules = SchedulingService().public_schedules(actor=request.user)
    schedule = next((row for row in schedules if row.sysid == schedule_id), None)
    kind = next((row for row in schedule.types if row.sysid == type_id), None) if schedule else None
    if schedule is None or kind is None:
        raise Http404
    return schedule, kind


def _book(request: HttpRequest, schedule: Any, kind: Any, patients: tuple[Any, ...]) -> tuple[Any, str]:
    """Book the slot of the form: the appointment, or the message that says why not."""
    try:
        patient_id = UUID(request.POST.get("patient", ""))
        key = str(UUID(request.POST.get("key", "")))
    except ValueError:
        return None, _("Escolha o paciente e um horário.")
    starts_at = timetable.parse_moment(request.POST.get("starts_at"))
    if starts_at is None or patient_id not in {patient.sysid for patient in patients}:
        return None, _("Escolha o paciente e um horário.")
    try:
        booked = SchedulingService().book_external(
            actor=request.user,
            schedule_id=schedule.sysid,
            appointment_type_id=kind.sysid,
            patient_id=patient_id,
            starts_at=starts_at,
            idempotency_key=f"portal:{key}",
        )
    except Conflict as refused:
        return None, str(BOOKING_REFUSALS.get(refused.code, _("Não foi possível marcar este horário.")))
    return booked, ""


# What the legal representative is to the patient, as the registry says it.
RELATIONSHIPS = {
    "mother": gettext_lazy("Você é a mãe"),
    "father": gettext_lazy("Você é o pai"),
    "legal_guardian": gettext_lazy("Você é responsável legal"),
    "spouse": gettext_lazy("Você é o cônjuge"),
    "child": gettext_lazy("Você é filho ou filha"),
    "caregiver": gettext_lazy("Você é responsável por cuidar"),
}


def _relation(patient: Any, today: Any) -> str:
    """Under the patient's name, when the person books for more than one: "Você", or what they are and the age."""
    if patient.is_self:
        return _("Você")
    parts = [str(RELATIONSHIPS.get(patient.relationship, _("Você responde por este paciente")))]
    born = patient.birth_date
    if born is not None:
        age = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
        parts.append(ngettext("%(age)s ano", "%(age)s anos", age) % {"age": age})
    return " · ".join(parts)


@portal_page
@require_http_methods(["GET", "HEAD", "POST"])
def slots(request: HttpRequest, organization_id: UUID, schedule_id: UUID, type_id: UUID) -> HttpResponse:
    """The free slots of a published kind, a week at a time, and the booking of one of them.

    The hour and the patient chosen are in the address (an instant and an identifier), so the button
    can say for whom and when without a script; only the POST books.
    """
    zone = _zone(request)
    schedule, kind = _published(request, schedule_id, type_id)
    patients = tuple(
        item for item in PortalService().my_patients(actor=request.user, with_relationship=True) if "act" in item.scopes
    )
    today = timezone.now().astimezone(zone).date()
    error = ""
    if request.method == "POST":
        booked, error = _book(request, schedule, kind, patients)
        if booked is not None:
            home_url = reverse("med_portal_portal:home", args=(organization_id,))
            return redirect(f"{home_url}?{urlencode({'marcada': booked.sysid})}")
    asked = request.POST if request.method == "POST" else request.GET
    first = timetable.first_day(asked.get("de"), today)
    found = SchedulingService().public_slots(
        actor=request.user,
        schedule_id=schedule.sysid,
        appointment_type_id=kind.sysid,
        start_date=first,
        end_date=first + timedelta(days=timetable.DAYS - 1),
    )
    wanted = asked.get("patient") if request.method == "POST" else asked.get("para")
    chosen = next((item for item in patients if str(item.sysid) == wanted), None)
    if chosen is None and len(patients) == 1:
        chosen = patients[0]
    moment = timetable.parse_moment(asked.get("starts_at") if request.method == "POST" else asked.get("quando"))
    shown = timetable.week(found, first=first, today=today, zone=zone, chosen=moment)
    keep = {"de": first.isoformat()} | ({"quando": shown["picked"].isoformat()} if shown["picked"] else {})
    return render(
        request,
        "med_portal/portal_slots.html",
        {
            "organization_id": organization_id,
            "clinics": _clinics(request),
            "schedule": schedule,
            "kind": kind,
            "steps": booking_steps(organization_id, 2),
            **shown,
            "base_query": urlencode({"para": chosen.sysid if chosen else ""}),
            "people": [
                {
                    "name": item.display_name,
                    "relation": _relation(item, today),
                    "chosen": item is chosen,
                    "query": urlencode({"para": item.sysid, **keep}),
                }
                for item in patients
            ],
            "patient": chosen,
            "first_name": chosen.display_name.split()[0] if chosen and chosen.display_name.split() else "",
            "key": uuid4(),
            "error": error,
        },
        status=409 if error else 200,
    )


TERM_REFUSALS = {
    "term_changed": gettext_lazy("O termo mudou enquanto você lia. Leia a versão nova antes de aceitar."),
    "anonymized": gettext_lazy("O cadastro deste paciente não aceita mudanças. Fale com a clínica."),
    "processing_restricted": gettext_lazy("O cadastro deste paciente está restrito. Fale com a clínica."),
}


@portal_page
@require_http_methods(["GET", "HEAD", "POST"])
def term(request: HttpRequest, organization_id: UUID, term_id: UUID, patient_id: UUID) -> HttpResponse:
    """A term to accept for a patient of the person: the text of the current version and "Li e aceito"."""
    service = PortalService()
    rows = service.terms_to_accept(actor=request.user)
    pending = next((row for row in rows if (row.term_id, row.patient_id) == (term_id, patient_id)), None)
    if pending is None:
        raise Http404
    error, status = "", 200
    if request.method == "POST":
        try:
            version = int(request.POST.get("version", ""))
        except ValueError:
            version = 0
        if request.POST.get("agree") != "yes":
            error, status = _("Marque que leu o termo para aceitar."), 400
        else:
            try:
                service.accept_term(actor=request.user, term_id=term_id, patient_id=patient_id, version=version)
            except Conflict as refusal:
                error, status = str(TERM_REFUSALS.get(refusal.code, _("Não foi possível registrar o aceite."))), 409
            else:
                messages.success(request, _("Aceite registrado. A clínica recebe o consentimento no cadastro."))
                return redirect("med_portal_portal:home", organization_id)
    context = {
        "organization_id": organization_id,
        "clinics": _clinics(request),
        "term": pending,
        "error": error,
    }
    return render(request, "med_portal/portal_term.html", context, status=status)
