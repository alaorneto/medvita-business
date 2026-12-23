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
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_POST

from applications.med_patients.service_api import PatientService, clinic_page, clinic_timezone, clinic_today
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import forms
from .service_api import TelehealthService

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
        "already_replaced": gettext("Esta receita já foi substituída: envie a que vale agora."),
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


def _state(room: Any, now: datetime) -> dict[str, str]:
    """Where the room is at ``now``, for the badge: closed, early (when it opens), open or ended."""
    if not room.is_open:
        return {"code": "closed", "tone": "withdrawn", "label": gettext("Encerrada")}
    if now < room.opens_at:
        opens = timezone.localtime(room.opens_at).strftime("%H:%M")
        return {"code": "early", "tone": "pending", "label": gettext("Abre às %(hour)s") % {"hour": opens}}
    if now > room.closes_at:
        return {"code": "ended", "tone": "withdrawn", "label": gettext("Encerrada")}
    return {"code": "open", "tone": "active", "label": gettext("Aberta")}


def _setup_url(request: HttpRequest, organization_id: UUID) -> str:
    """The setup step, for who may take it: whoever administers the clinic."""
    from skeleton.service_api.access import AccessService

    if "access.manage" not in AccessService().capabilities(actor=request.user):
        return ""
    return reverse("med_telehealth:setup", args=(organization_id,))


@require_GET
@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Teleconsultas, a tab of the Agenda (#230): the rooms of a day, of the schedules the person reads."""
    from applications.med_scheduling.service_api import SchedulingService

    service = _service()
    try:
        telehealth = service.telehealth(actor=request.user)
    except NotFound:
        is_set_up = service.is_set_up(actor=request.user)
        return render(
            request,
            "med_telehealth/empty.html",
            {
                "organization_id": organization_id,
                "is_set_up": is_set_up,
                "setup_url": "" if is_set_up else _setup_url(request, organization_id),
            },
        )
    day, today = _day(request), clinic_today(actor=request.user)
    zone = ZoneInfo(clinic_timezone(actor=request.user).name)
    start = datetime.combine(day, time.min, tzinfo=zone)
    rows = service.rooms(actor=request.user, start=start, end=start + timedelta(days=1))
    patients: dict[UUID, Any] = {}
    ids = tuple(dict.fromkeys(row.patient_id for row in rows))
    for first in range(0, len(ids), 200):
        for item in PatientService().summaries(actor=request.user, patient_ids=ids[first : first + 200]):
            patients[item.sysid] = item
    schedules = {item.sysid: item.name for item in SchedulingService().schedules(actor=request.user)} if rows else {}
    now, step = timezone.now(), timedelta(days=1)
    return render(
        request,
        "med_telehealth/home.html",
        {
            "organization_id": organization_id,
            "telehealth": telehealth,
            "rooms": [
                {
                    "room": row,
                    "patient": patients.get(row.patient_id),
                    "schedule": schedules.get(row.schedule_id, ""),
                    "state": _state(row, now),
                }
                for row in rows
            ],
            "day": day,
            "previous_url": f"?dia={(day - step).isoformat()}",
            "following_url": f"?dia={(day + step).isoformat()}",
            "today_url": request.path,
            "is_today": day == today,
            "tomorrow_url": f"?dia={(today + step).isoformat()}",
            "is_tomorrow": day == today + step,
        },
    )


def _encounter_url(request: HttpRequest, organization_id: UUID, room: Any) -> str:
    """The signed encounter of the teleconsultation; "" while it is a draft, which "Continuar atendimento" opens."""
    from applications.med_records.service_api import RecordsService

    if room.encounter_id is None:
        return ""
    records = RecordsService()
    try:
        if records.appointment_drafts(actor=request.user, appointment_id=room.appointment_id).own_id is not None:
            return ""
        header = records.encounter(actor=request.user, encounter_id=room.encounter_id).header
    except (NotFound, Forbidden):
        return ""
    return reverse("med_records:encounter", args=(organization_id, header.sysid)) if header.signed else ""


def _room_context(request: HttpRequest, organization_id: UUID, appointment_id: UUID) -> dict[str, Any]:
    from applications.med_records.service_api import RecordsService

    service = _service()
    try:
        telehealth = service.telehealth(actor=request.user)
        room = service.room(actor=request.user, appointment_id=appointment_id)
        header = PatientService().header(actor=request.user, patient_id=room.patient_id)
    except (NotFound, Forbidden):
        raise Http404 from None
    state = _state(room, timezone.now())
    # Allergies, documents and the encounter only for who reads the chart (#230); the reception sees the room alone.
    chart_id, allergies, documents = None, (), ()
    records = RecordsService()
    try:
        charts = records.charts_for_patient(actor=request.user, patient_id=room.patient_id)
        if charts:
            chart_id = charts[0].sysid
            allergies = tuple(
                item for item in records.allergies(actor=request.user, chart_id=chart_id) if item.status == "active"
            )
            documents = service.documents(actor=request.user, appointment_id=appointment_id)
    except (NotFound, Forbidden):
        chart_id, allergies, documents = None, (), ()
    attends = service.attends(actor=request.user, appointment_id=appointment_id)
    return {
        "organization_id": organization_id,
        "telehealth": telehealth,
        "room": room,
        "state": state,
        "patient": header,
        "patient_name": header.display_name or header.full_name,
        "chart_id": chart_id,
        "strip_allergies": allergies,
        "attends": attends,
        "can_enter": attends and state["code"] == "open",
        # The professional was in the call: what comes next is the encounter.
        "called": room.professional_joined_at is not None,
        "can_link": telehealth.writable and state["code"] in ("early", "open"),
        "encounter_url": _encounter_url(request, organization_id, room) if attends and chart_id else "",
        "documents": documents,
    }


@require_GET
@clinic_page()
def room(request: HttpRequest, organization_id: UUID, appointment_id: UUID) -> HttpResponse:
    """The room of a teleconsultation: when it opens, the link, the term, the entries, the record and the documents."""
    return render(request, "med_telehealth/room.html", _room_context(request, organization_id, appointment_id))


@require_POST
@clinic_page()
def enter(request: HttpRequest, organization_id: UUID, appointment_id: UUID) -> HttpResponse:
    """ "Entrar na teleconsulta": the record in the draft (when the chart is there), then the room.

    With ``follow``, the room's page, which stays in the other window, writes the record itself on its
    way to the draft (#230): written here too, it would change the draft under who is typing in it.
    """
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
    if request.POST.get("follow") != "1":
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
    """ "Abrir atendimento": the teleconsultation's section in the professional's draft, with the facts of now, then the draft."""
    try:
        with transaction.atomic():
            recorded = _service().record(actor=request.user, appointment_id=appointment_id)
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
        return redirect("med_records:encounter_edit", organization_id, recorded.encounter_id)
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
    """Configuração › Mensagens e portal › Teleconsultas: whether the room's link goes to the patient before the appointment."""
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
