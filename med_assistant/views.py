"""Pages of the Assistente app: every read and write goes through AssistantService and Medvita Core's services.

No page calls the provider: the recording and the summary are queued for the app's jobs, and the
pages follow them with the core's ``operation_status``. The summary's text is shown once, in the
answer to the page that finds it ready, with ``Cache-Control: no-store``.
"""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_POST

from applications.med_patients.service_api import PatientService, clinic_page
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.web.fragments import operation_status_response

from . import forms
from .integration import DRAFT_DOMAIN, RECORDING_DOMAIN, SETUP_STEP, SUMMARY_DOMAIN
from .service_api import (
    AI_LINE,
    CONFLICTS,
    RISK_LABEL,
    RISK_REASON,
    SUMMARY_NOTICE,
    TERMS_PARAGRAPHS,
    TERMS_VERSION,
    TRANSFER_TEXT,
    AssistantService,
)

FAILURES = {
    "credential_refused": gettext("O provedor de IA recusou a credencial da plataforma."),
    "not_configured": gettext("O provedor de IA ainda não foi configurado na plataforma."),
    "transcription_failed": gettext("O provedor não conseguiu transcrever o áudio."),
    "transcription_timeout": gettext("A transcrição demorou demais."),
    "transcript_empty": gettext("Nada foi entendido no áudio."),
    "model_refused": gettext("O modelo de IA não respondeu a este pedido."),
    "answer_unreadable": gettext("A resposta do modelo de IA não pôde ser lida."),
    "answer_too_long": gettext("A resposta do modelo de IA ficou longa demais."),
    "timeout": gettext("O pedido não terminou a tempo."),
}


def _service() -> AssistantService:
    return AssistantService()


def conflict_text(error: Conflict) -> str:
    return str(CONFLICTS.get(error.code, gettext("A operação conflita com o estado atual.")))


def failure_text(code: str) -> str:
    return FAILURES.get(code, gettext("O provedor de IA recusou o pedido."))


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("expected_revision", ""))
    except ValueError:
        return 0


def _patient(request: HttpRequest, patient_id: UUID) -> Any:
    try:
        return PatientService().header(actor=request.user, patient_id=patient_id)
    except NotFound:
        raise Http404 from None


def _terms_context() -> dict[str, Any]:
    return {
        "terms_paragraphs": TERMS_PARAGRAPHS,
        "terms_version": TERMS_VERSION,
        "risk_label": RISK_LABEL,
        "risk_reason": RISK_REASON,
        "transfer_text": TRANSFER_TEXT,
    }


# ------------------------------------------------------------------------------------ home


@require_GET
@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Assistente: the physician's latest recordings and summaries, without any text."""
    service = _service()
    try:
        assistant = service.assistant(actor=request.user)
    except NotFound:
        return render(request, "med_assistant/empty.html", {"organization_id": organization_id})
    recordings = service.recordings(actor=request.user)
    summaries = service.summaries(actor=request.user)
    patients = PatientService()
    names: dict[UUID, str] = {}
    for patient_id in {row.patient_id for row in (*recordings, *summaries)}:
        try:
            header = patients.header(actor=request.user, patient_id=patient_id)
            names[patient_id] = header.display_name or header.full_name
        except NotFound:
            names[patient_id] = "—"
    return render(
        request,
        "med_assistant/home.html",
        {
            "organization_id": organization_id,
            "assistant": assistant,
            "recordings": [(row, names[row.patient_id]) for row in recordings],
            "summaries": [(row, names[row.patient_id]) for row in summaries],
            "recording_domain": RECORDING_DOMAIN,
            "summary_domain": SUMMARY_DOMAIN,
        },
    )


# ------------------------------------------------------------------------------------ setup and settings


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "Assistente de IA" of the clinic setup assistant: the terms of use, accepted by the administrator."""
    try:
        flow = PatientService().setup_flow(actor=request.user, current=SETUP_STEP)
    except Forbidden:
        raise Http404 from None
    service = _service()
    context: dict[str, Any] = {"organization_id": organization_id, "setup_flow": flow, **_terms_context()}
    if service.is_set_up(actor=request.user):
        return render(request, "med_assistant/setup.html", {**context, "done": True})
    form = forms.TermsForm(request.POST if request.method == "POST" else None)
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.setup(
                        actor=request.user,
                        technical_director_name=form.cleaned_data["technical_director_name"],
                        technical_director_council=form.cleaned_data["technical_director_council"],
                        accepted=form.cleaned_data["accepted"],
                        idempotency_key=f"page-setup-{organization_id}",
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Assistente configurado."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(request, "med_assistant/setup.html", {**context, "form": form, "done": False}, status=status)


@require_GET
@clinic_page()
def settings(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Configurações › Assistente: leads to the terms of use."""
    return redirect("med_assistant:settings_terms", organization_id)


@clinic_page()
def settings_terms(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The terms of use accepted for the clinic, and their acceptance again (a new version or another director)."""
    from skeleton.service_api.access import AccessService

    if "access.manage" not in AccessService().capabilities(actor=request.user):
        raise Http404  # The page of the administration, never of the physician who reads the assistant.
    service = _service()
    try:
        assistant = service.assistant(actor=request.user)
    except NotFound:
        return render(
            request,
            "med_assistant/settings_terms.html",
            {"organization_id": organization_id, "assistant": None, **_terms_context()},
        )
    initial = {
        "technical_director_name": assistant.technical_director_name,
        "technical_director_council": assistant.technical_director_council,
    }
    form = forms.TermsForm(request.POST if request.method == "POST" else None, initial=initial)
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.accept_terms(
                        actor=request.user,
                        technical_director_name=form.cleaned_data["technical_director_name"],
                        technical_director_council=form.cleaned_data["technical_director_council"],
                        accepted=form.cleaned_data["accepted"],
                        expected_revision=_revision(request),
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Termo de uso aceito."))
                return redirect("med_assistant:settings_terms", organization_id)
    return render(
        request,
        "med_assistant/settings_terms.html",
        {"organization_id": organization_id, "assistant": assistant, "form": form, **_terms_context()},
        status=status,
    )


# ------------------------------------------------------------------------------------ recording (#52)


def _encounter_args(organization_id: UUID, patient_id: UUID, chart_id: UUID, encounter_id: UUID) -> tuple:
    return (organization_id, patient_id, chart_id, encounter_id)


@require_GET
@clinic_page()
def encounter(
    request: HttpRequest, organization_id: UUID, patient_id: UUID, chart_id: UUID, encounter_id: UUID
) -> HttpResponse:
    """The assistant in the encounter draft: the consent, the recorder and the drafts to review."""
    try:
        panel = _service().encounter_panel(
            actor=request.user, patient_id=patient_id, chart_id=chart_id, encounter_id=encounter_id
        )
    except (NotFound, Forbidden):
        raise Http404 from None
    except Conflict as error:
        messages.error(request, conflict_text(error))
        return redirect("med_records:encounter", organization_id, encounter_id)
    return render(
        request,
        "med_assistant/encounter.html",
        {
            "organization_id": organization_id,
            "patient_header": _patient(request, patient_id),
            "panel": panel,
            "recordings": [(row, failure_text(row.failure) if row.failure else "") for row in panel.recordings],
            "chart_id": chart_id,
            "encounter_id": encounter_id,
            "key": uuid.uuid4().hex,
            "ai_line": AI_LINE,
            "recording_domain": RECORDING_DOMAIN,
            "draft_domain": DRAFT_DOMAIN,
        },
    )


@require_POST
@clinic_page()
def record(
    request: HttpRequest, organization_id: UUID, patient_id: UUID, chart_id: UUID, encounter_id: UUID
) -> HttpResponse:
    """The recorded audio, sent when the recording stops: kept and queued for the transcription."""
    audio = request.FILES.get("audio")
    back = redirect("med_assistant:encounter", *_encounter_args(organization_id, patient_id, chart_id, encounter_id))
    if audio is None:
        messages.error(request, gettext("Grave a consulta, ou escolha o arquivo do áudio, antes de enviar."))
        return back
    try:
        with transaction.atomic():
            _service().record(
                actor=request.user,
                patient_id=patient_id,
                chart_id=chart_id,
                encounter_id=encounter_id,
                filename=audio.name,
                stream=audio,
                idempotency_key=request.POST.get("key") or uuid.uuid4().hex,
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    else:
        messages.success(request, gettext("Gravação enviada. O rascunho aparece aqui quando estiver pronto."))
    back.status_code = 303
    return back


@require_GET
@clinic_page()
def recording_status(
    request: HttpRequest,
    organization_id: UUID,
    patient_id: UUID,
    chart_id: UUID,
    encounter_id: UUID,
    recording_id: UUID,
) -> HttpResponse:
    """The situation of a recording, for the page's ``operation_status``; never the text."""
    try:
        row = _service().recording(actor=request.user, recording_id=recording_id)
    except NotFound:
        raise Http404 from None
    if row.encounter_id != encounter_id:
        raise Http404
    page = reverse("med_assistant:encounter", args=_encounter_args(organization_id, patient_id, chart_id, encounter_id))
    if row.working:
        return operation_status_response("running", gettext("Transcrevendo e preparando os rascunhos."))
    if row.status == "failed":
        return operation_status_response("failed", failure_text(row.failure))
    return operation_status_response("done", gettext("Rascunhos prontos."), next_url=page)


def _decide(request: HttpRequest, args: tuple, draft_id: UUID, accept: bool) -> HttpResponse:
    service = _service()
    try:
        with transaction.atomic():
            if accept:
                service.accept_draft(
                    actor=request.user,
                    draft_id=draft_id,
                    text=request.POST.get("text", ""),
                    expected_revision=_revision(request),
                )
            else:
                service.discard_draft(actor=request.user, draft_id=draft_id, expected_revision=_revision(request))
    except (NotFound, Forbidden):
        raise Http404 from None
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    else:
        messages.success(
            request, gettext("Rascunho levado ao atendimento.") if accept else gettext("Rascunho descartado.")
        )
    response = redirect("med_assistant:encounter", *args)
    response.status_code = 303
    return response


@require_POST
@clinic_page()
def accept(
    request: HttpRequest, organization_id: UUID, patient_id: UUID, chart_id: UUID, encounter_id: UUID, draft_id: UUID
) -> HttpResponse:
    """ "Levar ao atendimento": the draft, as the physician edited it, into the encounter draft."""
    return _decide(request, _encounter_args(organization_id, patient_id, chart_id, encounter_id), draft_id, True)


@require_POST
@clinic_page()
def discard(
    request: HttpRequest, organization_id: UUID, patient_id: UUID, chart_id: UUID, encounter_id: UUID, draft_id: UUID
) -> HttpResponse:
    """ "Descartar": nothing of the draft goes to the encounter."""
    return _decide(request, _encounter_args(organization_id, patient_id, chart_id, encounter_id), draft_id, False)


# ------------------------------------------------------------------------------------ summary (#53)


@clinic_page()
def encounter_summary(
    request: HttpRequest, organization_id: UUID, patient_id: UUID, chart_id: UUID, encounter_id: UUID
) -> HttpResponse:
    """ "Resumir o histórico": the page that asks for the summary of the patient's record."""
    args = _encounter_args(organization_id, patient_id, chart_id, encounter_id)
    service = _service()
    try:
        service.assistant(actor=request.user)
    except NotFound:
        raise Http404 from None
    error_text = ""
    if request.method == "POST":
        try:
            with transaction.atomic():
                found = service.request_summary(
                    actor=request.user,
                    patient_id=patient_id,
                    idempotency_key=request.POST.get("key") or uuid.uuid4().hex,
                )
        except NotFound:
            raise Http404 from None
        except Forbidden as error:
            error_text = str(error) if error.code == "no_access" else gettext("Você não pode resumir este histórico.")
        except InvalidInput as error:
            error_text = _errors(error)
        except Conflict as error:
            error_text = conflict_text(error)
        else:
            response = redirect("med_assistant:summary", *args, found.sysid)
            response.status_code = 303
            return response
    return render(
        request,
        "med_assistant/summary_request.html",
        {
            "organization_id": organization_id,
            "patient_header": _patient(request, patient_id),
            "chart_id": chart_id,
            "encounter_id": encounter_id,
            "key": uuid.uuid4().hex,
            "error_text": error_text,
            "notice": SUMMARY_NOTICE,
        },
        status=400 if error_text else 200,
    )


@require_GET
@clinic_page()
def summary(
    request: HttpRequest,
    organization_id: UUID,
    patient_id: UUID,
    chart_id: UUID,
    encounter_id: UUID,
    summary_id: UUID,
) -> HttpResponse:
    """The summary: followed while the job works, then shown once and forgotten."""
    service = _service()
    try:
        found = service.summary(actor=request.user, summary_id=summary_id)
        if found.patient_id != patient_id:
            raise NotFound()
        if found.status == "ready":
            with transaction.atomic():
                found = service.show_summary(actor=request.user, summary_id=summary_id)
    except NotFound:
        raise Http404 from None
    response = render(
        request,
        "med_assistant/summary.html",
        {
            "organization_id": organization_id,
            "patient_header": _patient(request, patient_id),
            "chart_id": chart_id,
            "encounter_id": encounter_id,
            "summary": found,
            "failure": failure_text(found.failure) if found.failure else "",
            "notice": SUMMARY_NOTICE,
            "summary_domain": SUMMARY_DOMAIN,
        },
    )
    response["Cache-Control"] = "no-store"
    return response


@require_GET
@clinic_page()
def summary_status(
    request: HttpRequest,
    organization_id: UUID,
    patient_id: UUID,
    chart_id: UUID,
    encounter_id: UUID,
    summary_id: UUID,
) -> HttpResponse:
    """The situation of a summary, for the page's ``operation_status``; never the text."""
    try:
        found = _service().summary(actor=request.user, summary_id=summary_id)
    except NotFound:
        raise Http404 from None
    if found.patient_id != patient_id:
        raise Http404
    page = reverse(
        "med_assistant:summary",
        args=(*_encounter_args(organization_id, patient_id, chart_id, encounter_id), summary_id),
    )
    if found.status == "queued":
        return operation_status_response("running", gettext("Lendo o histórico e preparando o resumo."))
    if found.status == "failed":
        return operation_status_response("failed", failure_text(found.failure))
    return operation_status_response("done", gettext("Resumo pronto."), next_url=page)
