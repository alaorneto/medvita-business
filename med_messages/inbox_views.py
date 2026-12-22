"""Pages of the inbox (#120): the conversations, one conversation with its answers, the ready answers.

Every read and write goes through ``InboxService``. The patient's name comes from Medvita Core
(``PatientService.header``), never from the conversation: the number is only tied to a patient.
"""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_GET, require_POST

from applications.med_patients.service_api import PatientService, clinic_page
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import forms, services
from .integration import ANSWER_DOMAIN, CONVERSATION_DOMAIN, MEDIA_DOMAIN
from .models import Conversation, ConversationMessage
from .service_api import InboxService

FILTERS = (
    ("open", gettext_lazy("Abertas")),
    ("mine", gettext_lazy("Minhas")),
    ("resolved", gettext_lazy("Resolvidas")),
)
CONFLICTS = {
    "stale_revision": gettext_lazy("A conversa mudou desde que a página abriu. Atualize a página e tente de novo."),
    "already_set_up": gettext_lazy("A caixa de conversas já foi configurada nesta organização."),
    "outside_window": gettext_lazy("Passaram 24 horas da última mensagem do paciente: envie o modelo para retomar."),
    "window_open": gettext_lazy("O paciente escreveu nas últimas 24 horas: responda com texto."),
    "no_template": gettext_lazy("Escolha antes o modelo aprovado que retoma a conversa."),
    "quota_exceeded": gettext_lazy("O limite de mensagens do plano foi atingido."),
    "duplicate_title": gettext_lazy("Já existe uma resposta pronta com este título."),
}


def _service() -> InboxService:
    return InboxService()


def _conflict(error: Conflict) -> str:
    return str(CONFLICTS.get(error.code, gettext("A operação conflita com o estado atual.")))


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("expected_revision", ""))
    except ValueError:
        return 0


def _patient_name(request: HttpRequest, patient_id: UUID | None) -> str:
    if patient_id is None:
        return ""
    try:
        return PatientService().header(actor=request.user, patient_id=patient_id).display_name
    except (NotFound, Forbidden):
        return gettext("Paciente")


def _assignee(request: HttpRequest, item: Any) -> str:
    if item.assignee_id is None:
        return ""
    return gettext("Você") if item.assignee_id == request.user.pk else gettext("Outro atendente")


def _status_label(code: str) -> str:
    return dict(Conversation.Status.choices).get(code, code)


@require_GET
@clinic_page()
def inbox(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The conversations of the inbox: the open ones, the actor's, or the resolved ones."""
    service = _service()
    try:
        box = service.inbox(actor=request.user)
    except NotFound:
        raise Http404 from None
    current = request.GET.get("filter", "open")
    if current not in dict(FILTERS):
        current = "open"
    found = service.conversations(
        actor=request.user, status="resolved" if current == "resolved" else "open", mine=current == "mine"
    )
    rows = [
        {
            "item": item,
            "name": _patient_name(request, item.patient_id) or item.contact_name or item.phone,
            "known": item.patient_id is not None,
            "assignee": _assignee(request, item),
            "status_label": _status_label(item.status),
        }
        for item in found
    ]
    return render(
        request,
        "med_messages/inbox.html",
        {
            "organization_id": organization_id,
            "box": box,
            "rows": rows,
            "filters": FILTERS,
            "current": current,
            "domain": CONVERSATION_DOMAIN,
        },
    )


def _media_url(request: HttpRequest, item: Any) -> str:
    """The download of the file the patient sent (#211); the core's route checks the reader again."""
    from skeleton.service_api.files import FileService

    if item.attachment_id is None:
        return ""
    try:
        return FileService().download_url(actor=request.user, attachment_id=item.attachment_id)
    except NotFound:
        return ""  # Not available yet (the antivirus), or removed.


def _bubble(request: HttpRequest, item: Any) -> dict[str, Any]:
    labels = dict(ConversationMessage.Status.choices)
    media = {
        "image": gettext("Imagem"),
        "audio": gettext("Áudio"),
        "video": gettext("Vídeo"),
        "document": gettext("Documento"),
        "sticker": gettext("Figurinha"),
        "location": gettext("Localização"),
        "contacts": gettext("Contato"),
    }
    return {
        "item": item,
        "outbound": item.direction == ConversationMessage.Direction.OUTBOUND,
        "assistant": item.kind == ConversationMessage.Kind.ASSISTANT,
        "template": item.kind == ConversationMessage.Kind.TEMPLATE,
        "media": media.get(item.media_type, gettext("Arquivo")) if item.media_type else "",
        "media_url": _media_url(request, item),
        "media_lost": item.media_status in ("too_large", "unsupported", "quota_exceeded", "failed"),
        "status_label": labels.get(item.status, item.status),
        "error": services.REASONS.get(item.error, ""),
    }


@clinic_page()
def conversation(request: HttpRequest, organization_id: UUID, conversation_id: UUID) -> HttpResponse:
    """One conversation: the messages, the answer and its ready answers, and who answers it."""
    service = _service()
    try:
        box = service.inbox(actor=request.user)
        item = service.conversation(actor=request.user, conversation_id=conversation_id)
        if box.writable and item.unread:
            with transaction.atomic():
                item = service.mark_read(actor=request.user, conversation_id=conversation_id)
        thread = service.thread(actor=request.user, conversation_id=conversation_id)
        replies = service.quick_replies(actor=request.user)
    except NotFound:
        raise Http404 from None
    chosen = next((reply for reply in replies if str(reply.sysid) == request.GET.get("quick", "")), None)
    form = forms.ReplyForm(
        initial={"text": chosen.text if chosen else "", "idempotency_key": f"reply-{uuid.uuid4().hex}"}
    )
    return render(
        request,
        "med_messages/conversation.html",
        {
            "organization_id": organization_id,
            "box": box,
            "item": item,
            "name": _patient_name(request, item.patient_id) or item.contact_name or item.phone,
            "patient_name": _patient_name(request, item.patient_id),
            "assignee": _assignee(request, item),
            "mine": item.assignee_id == request.user.pk,
            "status_label": _status_label(item.status),
            "domain": CONVERSATION_DOMAIN,
            "answer_domain": ANSWER_DOMAIN,
            "media_domain": MEDIA_DOMAIN,
            "bubbles": [_bubble(request, row) for row in thread],
            "replies": replies,
            "form": form,
            "reopen_key": f"reopen-{uuid.uuid4().hex}",
        },
    )


def _back(organization_id: UUID, conversation_id: UUID) -> HttpResponse:
    return redirect("med_messages:conversation", organization_id, conversation_id)


@require_POST
@clinic_page()
def reply(request: HttpRequest, organization_id: UUID, conversation_id: UUID) -> HttpResponse:
    form = forms.ReplyForm(request.POST)
    if not form.is_valid():
        messages.error(request, gettext("Escreva a resposta."))
        return _back(organization_id, conversation_id)
    try:
        with transaction.atomic():
            _service().reply(
                actor=request.user,
                conversation_id=conversation_id,
                text=form.cleaned_data["text"],
                idempotency_key=form.cleaned_data["idempotency_key"],
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, _conflict(error))
    else:
        messages.success(request, gettext("Resposta na fila de envio."))
    return _back(organization_id, conversation_id)


@require_POST
@clinic_page()
def reopen(request: HttpRequest, organization_id: UUID, conversation_id: UUID) -> HttpResponse:
    try:
        with transaction.atomic():
            _service().reopen(
                actor=request.user,
                conversation_id=conversation_id,
                idempotency_key=request.POST.get("idempotency_key", "")[:200] or "reopen",
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, _conflict(error))
    else:
        messages.success(request, gettext("Modelo na fila de envio. A conversa continua quando o paciente responder."))
    return _back(organization_id, conversation_id)


@require_POST
@clinic_page()
def assignment(request: HttpRequest, organization_id: UUID, conversation_id: UUID) -> HttpResponse:
    """Take the conversation, or leave it for another attendant."""
    service = _service()
    method = service.take if request.POST.get("take") == "1" else service.release
    try:
        with transaction.atomic():
            method(actor=request.user, conversation_id=conversation_id, expected_revision=_revision(request))
    except (NotFound, Forbidden):
        raise Http404 from None
    except Conflict as error:
        messages.error(request, _conflict(error))
    return _back(organization_id, conversation_id)


@require_POST
@clinic_page()
def status(request: HttpRequest, organization_id: UUID, conversation_id: UUID) -> HttpResponse:
    try:
        with transaction.atomic():
            _service().set_status(
                actor=request.user,
                conversation_id=conversation_id,
                status=request.POST.get("status", ""),
                expected_revision=_revision(request),
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, _conflict(error))
    else:
        if request.POST.get("status") == Conversation.Status.RESOLVED:
            messages.success(request, gettext("Conversa resolvida."))
            return redirect("med_messages:inbox", organization_id)
    return _back(organization_id, conversation_id)


@clinic_page()
def quick_replies(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The ready answers of the inbox: the list, a new one, turning one off."""
    service = _service()
    try:
        box = service.inbox(actor=request.user)
    except NotFound:
        raise Http404 from None
    form = forms.QuickReplyForm(
        request.POST if request.method == "POST" else None,
        initial={"idempotency_key": f"quick-{uuid.uuid4().hex}"},
    )
    status_code = 200
    if request.method == "POST":
        if request.POST.get("reply_id"):
            try:
                with transaction.atomic():
                    service.set_quick_reply(
                        actor=request.user,
                        reply_id=UUID(request.POST["reply_id"]),
                        is_active=request.POST.get("is_active") == "1",
                        expected_revision=_revision(request),
                    )
            except (NotFound, Forbidden, ValueError):
                raise Http404 from None
            except Conflict as error:
                messages.error(request, _conflict(error))
            return redirect("med_messages:quick_replies", organization_id)
        status_code = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.add_quick_reply(
                        actor=request.user,
                        title=form.cleaned_data["title"],
                        text=form.cleaned_data["text"],
                        idempotency_key=form.cleaned_data["idempotency_key"],
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict as error:
                form.add_error(None, _conflict(error))
            else:
                messages.success(request, gettext("Resposta pronta criada."))
                return redirect("med_messages:quick_replies", organization_id)
    return render(
        request,
        "med_messages/quick_replies.html",
        {
            "organization_id": organization_id,
            "box": box,
            "rows": service.quick_replies(actor=request.user, active_only=False),
            "form": form,
        },
        status=status_code,
    )


@clinic_page()
def inbox_settings(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The assistant and the reopening template, for who manages the organization's access."""
    service = _service()
    try:
        box = service.inbox(actor=request.user)
    except NotFound:
        raise Http404 from None
    if not box.manages:
        raise Http404
    form = forms.InboxSettingsForm(
        request.POST if request.method == "POST" else None,
        initial={
            "booking_assistant": box.booking_assistant,
            "reopen_template": box.reopen_template,
            "expected_revision": box.revision,
        },
    )
    status_code = 200
    if request.method == "POST":
        status_code = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.configure(
                        actor=request.user,
                        booking_assistant=form.cleaned_data["booking_assistant"],
                        reopen_template=form.cleaned_data["reopen_template"].strip(),
                        expected_revision=form.cleaned_data["expected_revision"],
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict as error:
                form.add_error(None, _conflict(error))
            else:
                messages.success(request, gettext("Conversas configuradas."))
                return redirect("med_messages:inbox", organization_id)
    return render(
        request,
        "med_messages/inbox_settings.html",
        {"organization_id": organization_id, "box": box, "form": form},
        status=status_code,
    )


@clinic_page()
def inbox_setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "Conversas" of the clinic setup assistant: the inbox, given to the reception and the administration."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = PatientService().setup_flow(actor=request.user, current="med_messages.inbox")
    service = _service()
    if service.is_set_up(actor=request.user):
        return render(
            request,
            "med_messages/inbox_setup.html",
            {"organization_id": organization_id, "setup_flow": flow, "done": True},
        )
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    access = AccessService()
    initial: dict[str, list[str]] = {"writer_groups": []}
    for profile in ("med_patients.reception", "med_patients.clinic_admin"):
        group = access.profile_group(actor=request.user, profile_id=profile)
        if group is not None:
            initial["writer_groups"].append(str(group.sysid))
    form = forms.InboxSetupForm(request.POST if request.method == "POST" else None, groups=groups, initial=initial)
    status_code = 200
    if request.method == "POST":
        status_code = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.setup(
                        actor=request.user,
                        writer_group_ids=tuple(UUID(value) for value in form.cleaned_data["writer_groups"]),
                        idempotency_key=f"page-inbox-{organization_id}",
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict as error:
                form.add_error(None, _conflict(error))
            else:
                messages.success(request, gettext("Caixa de conversas configurada."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(
        request,
        "med_messages/inbox_setup.html",
        {"organization_id": organization_id, "setup_flow": flow, "form": form, "done": False},
        status=status_code,
    )
