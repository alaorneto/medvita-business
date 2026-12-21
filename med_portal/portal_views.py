"""Pages of the portal: only services marked ``allow_external``, authorized by the app's link with the person."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_http_methods, require_safe

from applications.med_finance.service_api import FinanceService
from applications.med_patients.service_api import clinic_timezone
from applications.med_records.service_api import RecordsService
from applications.med_scheduling.service_api import SchedulingService
from skeleton.service_api import Conflict
from skeleton.web.views import portal_page

from .integration import LINK_STATUS
from .service_api import PortalService

# The slots page shows one week at a time; the agenda answers at most 62 days per question.
DAYS = 7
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


@portal_page
@require_safe
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The patients the person acts for, with what the portal shows of each."""
    patients = PortalService().my_patients(actor=request.user)
    acting = any("act" in patient.scopes for patient in patients)
    schedules = SchedulingService().public_schedules(actor=request.user) if acting else ()
    receipts = any("receipts" in patient.scopes for patient in patients)
    documents = any("documents" in patient.scopes for patient in patients)
    return render(
        request,
        "med_portal/portal_home.html",
        {
            "organization_id": organization_id,
            "patients": patients,
            "can_book": bool(schedules),
            "has_receipts": receipts and bool(FinanceService().portal_receipts(actor=request.user)),
            "has_documents": documents and bool(RecordsService().portal_documents(actor=request.user)),
            "has_companions": acting and bool(PortalService().portal_companions(actor=request.user)),
        },
    )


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
    return render(request, "med_portal/portal_receipts.html", {"organization_id": organization_id, "receipts": rows})


@portal_page
@require_safe
def receipt(request: HttpRequest, organization_id: UUID, receipt_id: UUID) -> HttpResponse:
    """One receipt as it was issued, read again at each request, ready to print or save as PDF by the browser."""
    row = FinanceService().portal_receipt(actor=request.user, receipt_id=receipt_id)
    return render(
        request,
        "med_portal/portal_receipt.html",
        {"organization_id": organization_id, "receipt": row, "method": METHODS.get(row.method, row.method)},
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


@portal_page
@require_safe
def booking(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The schedules the clinic published for online booking, each with the kinds it offers."""
    schedules = SchedulingService().public_schedules(actor=request.user)
    return render(
        request, "med_portal/portal_booking.html", {"organization_id": organization_id, "schedules": schedules}
    )


def _published(request: HttpRequest, schedule_id: UUID, type_id: UUID) -> tuple[Any, Any]:
    """The published schedule and kind, or 404 (a schedule or kind not published does not exist here)."""
    schedules = SchedulingService().public_schedules(actor=request.user)
    schedule = next((row for row in schedules if row.sysid == schedule_id), None)
    kind = next((row for row in schedule.types if row.sysid == type_id), None) if schedule else None
    if schedule is None or kind is None:
        raise Http404
    return schedule, kind


def _first_day(value: str | None, today: date) -> date:
    """The first day of the week shown: the one asked for, never before today."""
    try:
        asked = date.fromisoformat(value) if value else today
    except ValueError:
        asked = today
    return max(asked, today)


def _book(request: HttpRequest, schedule: Any, kind: Any, patients: tuple[Any, ...]) -> tuple[Any, str]:
    """Book the slot of the form: the appointment, or the message that says why not."""
    try:
        patient_id = UUID(request.POST.get("patient", ""))
        starts_at = datetime.fromisoformat(request.POST.get("starts_at", ""))
        key = str(UUID(request.POST.get("key", "")))
    except ValueError:
        return None, _("Escolha o paciente e um horário.")
    if timezone.is_naive(starts_at) or patient_id not in {patient.sysid for patient in patients}:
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


@portal_page
@require_http_methods(["GET", "HEAD", "POST"])
def slots(request: HttpRequest, organization_id: UUID, schedule_id: UUID, type_id: UUID) -> HttpResponse:
    """The free slots of a published kind, a week at a time, and the booking of one of them."""
    zone = _zone(request)
    schedule, kind = _published(request, schedule_id, type_id)
    patients = tuple(item for item in PortalService().my_patients(actor=request.user) if "act" in item.scopes)
    today = timezone.now().astimezone(zone).date()
    error = ""
    if request.method == "POST":
        booked, error = _book(request, schedule, kind, patients)
        if booked is not None:
            local = booked.starts_at.astimezone(zone)
            messages.success(
                request,
                _("Consulta marcada para %(day)s às %(hour)s com %(professional)s. Código %(code)s.")
                % {
                    "day": date_format(local.date(), "l, d/m/Y"),
                    "hour": local.strftime("%H:%M"),
                    "professional": schedule.professional_name or schedule.name,
                    "code": booked.code,
                },
            )
            return redirect("med_portal_portal:home", organization_id=organization_id)
    first = _first_day(request.GET.get("de") or request.POST.get("de"), today)
    last = first + timedelta(days=DAYS - 1)
    found = SchedulingService().public_slots(
        actor=request.user, schedule_id=schedule.sysid, appointment_type_id=kind.sysid, start_date=first, end_date=last
    )
    days: dict[date, list[dict[str, str]]] = {}
    for slot in found:
        local = slot.starts_at.astimezone(zone)
        days.setdefault(local.date(), []).append({"value": local.isoformat(), "hour": local.strftime("%H:%M")})
    return render(
        request,
        "med_portal/portal_slots.html",
        {
            "organization_id": organization_id,
            "schedule": schedule,
            "kind": kind,
            "patients": patients,
            "days": sorted(days.items()),
            "first": first,
            "last": last,
            "previous": first - timedelta(days=DAYS) if first > today else None,
            "next": first + timedelta(days=DAYS),
            "key": uuid4(),
            "error": error,
            "chosen_patient": request.POST.get("patient", ""),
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
    context = {"organization_id": organization_id, "term": pending, "error": error}
    return render(request, "med_portal/portal_term.html", context, status=status)
