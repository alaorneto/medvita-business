"""Pages of the Telemedicina app: every read and write goes through TelehealthService and Medvita Core's services.

An address that carries a credential (the patient's link handed by the clinic) is shown once, in the
answer to the POST that issued it, never in a redirect, an address or a log. The professional's entry
is a redirect to a link of a few minutes, whose handler signs the provider's credential.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_POST

from applications.med_patients.service_api import PatientService, clinic_page, clinic_timezone, clinic_today
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import forms
from .integration import ROOM_DOMAIN
from .service_api import CLOSED_REASONS, TelehealthService

REASONS = {
    "no_contact": gettext("o paciente não tem contato para o canal preferido"),
    "no_consent": gettext("o paciente não consentiu com os avisos"),
}


def _service() -> TelehealthService:
    return TelehealthService()


def conflict_text(error: Conflict) -> str:
    texts = {
        "stale_revision": gettext("O registro mudou desde que a página abriu. Atualize a página e tente de novo."),
        "already_set_up": gettext("A teleconsulta já foi configurada nesta organização."),
        "closed": gettext("Esta teleconsulta foi cancelada ou passou a presencial."),
        "not_open_yet": gettext("A sala abre 15 minutos antes da consulta."),
        "ended": gettext("A janela desta teleconsulta já terminou."),
        "link_unavailable": gettext("A organização não tem endereço público para o link."),
        "pdf_pending": gettext("O PDF do documento está sendo gerado. Tente de novo em instantes."),
        "signed": gettext("O atendimento já foi assinado: registre a teleconsulta num adendo."),
        "not_issued": gettext("O documento ainda não foi emitido."),
    }
    return texts.get(error.code, gettext("A operação conflita com o estado atual."))


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("expected_revision", ""))
    except ValueError:
        return 0


def _day(request: HttpRequest) -> Any:
    today = clinic_today(actor=request.user)
    try:
        return date.fromisoformat(request.GET.get("dia", ""))
    except ValueError:
        return today


@require_GET
@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Teleconsultas: the rooms of a day, of the schedules the person reads."""
    service = _service()
    try:
        telehealth = service.telehealth(actor=request.user)
    except NotFound:
        return render(request, "med_telehealth/empty.html", {"organization_id": organization_id})
    day = _day(request)
    zone = ZoneInfo(clinic_timezone(actor=request.user).name)
    start = datetime.combine(day, time.min, tzinfo=zone)
    rows = service.rooms(actor=request.user, start=start, end=start + timedelta(days=1))
    patients = PatientService()
    names: dict[UUID, str] = {}
    for row in rows:
        if row.patient_id not in names:
            try:
                header = patients.header(actor=request.user, patient_id=row.patient_id)
                names[row.patient_id] = header.display_name or header.full_name
            except NotFound:
                names[row.patient_id] = "—"
    return render(
        request,
        "med_telehealth/home.html",
        {
            "organization_id": organization_id,
            "telehealth": telehealth,
            "rooms": [(row, names[row.patient_id]) for row in rows],
            "day": day,
            "previous": (day - timedelta(days=1)).isoformat(),
            "following": (day + timedelta(days=1)).isoformat(),
            "domain": ROOM_DOMAIN,
            "reasons": CLOSED_REASONS,
        },
    )


def _room_context(request: HttpRequest, organization_id: UUID, appointment_id: UUID) -> dict[str, Any]:
    from applications.med_scheduling.service_api import SchedulingService

    service = _service()
    try:
        telehealth = service.telehealth(actor=request.user)
        room = service.room(actor=request.user, appointment_id=appointment_id)
        appointment = SchedulingService().appointment(actor=request.user, appointment_id=appointment_id).appointment
        header = PatientService().header(actor=request.user, patient_id=room.patient_id)
    except (NotFound, Forbidden):
        raise Http404 from None
    try:
        documents = service.documents(actor=request.user, appointment_id=appointment_id)
    except (NotFound, Forbidden):
        documents = ()
    return {
        "organization_id": organization_id,
        "telehealth": telehealth,
        "room": room,
        "appointment": appointment,
        "patient_name": header.display_name or header.full_name,
        "can_enter": service.can_enter(actor=request.user, appointment_id=appointment_id),
        "documents": documents,
        "domain": ROOM_DOMAIN,
        "reasons": CLOSED_REASONS,
    }


@require_GET
@clinic_page()
def room(request: HttpRequest, organization_id: UUID, appointment_id: UUID) -> HttpResponse:
    """The room of a teleconsultation: when it opens, the link, the term, the entries, the record and the documents."""
    return render(request, "med_telehealth/room.html", _room_context(request, organization_id, appointment_id))


@require_POST
@clinic_page()
def enter(request: HttpRequest, organization_id: UUID, appointment_id: UUID) -> HttpResponse:
    """ "Entrar na teleconsulta": the record in the draft (when the chart is there), then the room."""
    service = _service()
    try:
        with transaction.atomic():
            issued = service.enter(actor=request.user, appointment_id=appointment_id)
    except NotFound:
        raise Http404 from None
    except Forbidden as error:
        messages.error(request, str(error))
        return redirect("med_telehealth:room", organization_id, appointment_id)
    except Conflict as error:
        messages.error(request, conflict_text(error))
        return redirect("med_telehealth:room", organization_id, appointment_id)
    try:
        with transaction.atomic():
            service.record(actor=request.user, appointment_id=appointment_id)
    except (NotFound, Forbidden, Conflict, InvalidInput):
        # Without a chart or a writable draft, the professional registers it from the room's page.
        pass
    response = HttpResponseRedirect(issued.url, status=303)
    response["Cache-Control"] = "no-store"
    return response


@require_POST
@clinic_page()
def patient_link(request: HttpRequest, organization_id: UUID, appointment_id: UUID) -> HttpResponse:
    """A new patient link, shown once on the room's page, for the clinic to deliver; the previous one stops."""
    try:
        with transaction.atomic():
            issued = _service().patient_link(actor=request.user, appointment_id=appointment_id)
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Você só acompanha as teleconsultas."))
        return redirect("med_telehealth:room", organization_id, appointment_id)
    except Conflict as error:
        messages.error(request, conflict_text(error))
        return redirect("med_telehealth:room", organization_id, appointment_id)
    context = _room_context(request, organization_id, appointment_id)
    response = render(request, "med_telehealth/room.html", {**context, "issued": issued})
    response["Cache-Control"] = "no-store"
    return response


@require_POST
@clinic_page()
def record(request: HttpRequest, organization_id: UUID, appointment_id: UUID) -> HttpResponse:
    """ "Registrar no prontuário": the teleconsultation's section in the professional's draft, with the facts of now."""
    try:
        with transaction.atomic():
            _service().record(actor=request.user, appointment_id=appointment_id)
    except NotFound:
        messages.error(request, gettext("O paciente não tem prontuário que você possa escrever."))
    except Forbidden as error:
        messages.error(request, str(error))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    except InvalidInput as error:
        messages.error(request, _errors(error))
    else:
        messages.success(request, gettext("Teleconsulta registrada no rascunho do atendimento."))
    return redirect("med_telehealth:room", organization_id, appointment_id)


@require_POST
@clinic_page()
def send_document(request: HttpRequest, organization_id: UUID, appointment_id: UUID, document_id: UUID) -> HttpResponse:
    """ "Enviar ao paciente": a document of the teleconsultation; without a send, its link is shown once."""
    try:
        with transaction.atomic():
            sent = _service().send_document(actor=request.user, appointment_id=appointment_id, document_id=document_id)
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Você só acompanha as teleconsultas."))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    else:
        if sent.sent:
            messages.success(request, gettext("Documento enviado ao paciente."))
        else:
            reason = REASONS.get(sent.reason, gettext("o envio não foi possível"))
            context = _room_context(request, organization_id, appointment_id)
            response = render(
                request,
                "med_telehealth/room.html",
                {**context, "document_link": sent, "document_reason": reason},
            )
            response["Cache-Control"] = "no-store"
            return response
    return redirect("med_telehealth:room", organization_id, appointment_id)


@clinic_page()
def settings(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Teleconsulta in the settings: whether the room's link goes to the patient before the appointment."""
    service = _service()
    try:
        telehealth = service.telehealth(actor=request.user)
    except NotFound:
        raise Http404 from None
    if request.method == "POST":
        try:
            with transaction.atomic():
                service.set_link_sending(
                    actor=request.user, enabled=request.POST.get("enabled") == "1", expected_revision=_revision(request)
                )
        except (NotFound, Forbidden):
            raise Http404 from None
        except InvalidInput as error:
            messages.error(request, _errors(error))
        except Conflict as error:
            messages.error(request, conflict_text(error))
        else:
            messages.success(request, gettext("Envio do link da sala atualizado."))
        return redirect("med_telehealth:settings", organization_id)
    return render(
        request, "med_telehealth/settings.html", {"organization_id": organization_id, "telehealth": telehealth}
    )


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "Telemedicina" of the clinic setup assistant: the teleconsultation, given to the reception and the professionals."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = PatientService().setup_flow(actor=request.user, current="med_telehealth.rooms")
    service = _service()
    if service.is_set_up(actor=request.user):
        return render(
            request, "med_telehealth/setup.html", {"organization_id": organization_id, "setup_flow": flow, "done": True}
        )
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    access = AccessService()
    initial: dict[str, list[str]] = {"writer_groups": [], "reader_groups": []}
    for profile in ("med_patients.reception", "med_patients.physician", "med_patients.health_professional"):
        group = access.profile_group(actor=request.user, profile_id=profile)
        if group is not None:
            initial["writer_groups"].append(str(group.sysid))
    form = forms.SetupForm(request.POST if request.method == "POST" else None, groups=groups, initial=initial)
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.setup(
                        actor=request.user,
                        writer_group_ids=tuple(UUID(value) for value in form.cleaned_data["writer_groups"]),
                        reader_group_ids=tuple(UUID(value) for value in form.cleaned_data["reader_groups"]),
                        idempotency_key=f"page-setup-{organization_id}",
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Telemedicina configurada."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(
        request,
        "med_telehealth/setup.html",
        {"organization_id": organization_id, "setup_flow": flow, "form": form, "done": False},
        status=status,
    )
