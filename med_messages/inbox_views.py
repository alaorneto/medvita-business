"""Pages of the inbox (#120): the conversations, one conversation with its answers, the ready answers.

A professional has a list of their own, with the conversations forwarded to them (#228); the page of
a conversation is the same for both, and ``InboxService`` decides who opens it.

Every read and write goes through ``InboxService``. The patient's name comes from Medvita Core
(``PatientService.header``), never from the conversation: the number is only tied to a patient.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.text import Truncator
from django.utils.translation import gettext, gettext_lazy, ngettext
from django.views.decorators.http import require_GET, require_POST

from applications.med_patients.service_api import PatientService, clinic_page
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import forms, services
from .integration import ANSWER_DOMAIN, MEDIA_DOMAIN
from .models import Conversation, ConversationMessage
from .service_api import InboxService

FILTERS = (
    ("open", gettext_lazy("Abertas")),
    ("mine", gettext_lazy("Minhas")),
    ("unassigned", gettext_lazy("Sem responsável")),
    ("resolved", gettext_lazy("Resolvidas")),
)
# Of a professional, who only has the conversations forwarded to them (#228).
FORWARDED_FILTERS = (
    ("waiting", gettext_lazy("Esperando resposta")),
    ("answered", gettext_lazy("Respondidas")),
    ("resolved", gettext_lazy("Resolvidas")),
)
# From here on the wait is shown as a failure, not as something that asks for attention.
LONG_WAIT = timedelta(minutes=30)
PREVIEW = 80
MEDIA = {
    "image": gettext_lazy("Imagem"),
    "audio": gettext_lazy("Áudio"),
    "video": gettext_lazy("Vídeo"),
    "document": gettext_lazy("Documento"),
    "sticker": gettext_lazy("Figurinha"),
    "location": gettext_lazy("Localização"),
    "contacts": gettext_lazy("Contato"),
}
CONFLICTS = {
    "stale_revision": gettext_lazy("A conversa mudou desde que a página abriu. Atualize a página e tente de novo."),
    "already_set_up": gettext_lazy("A caixa de conversas já foi configurada nesta organização."),
    "outside_window": gettext_lazy("Passaram 24 horas da última mensagem do paciente: envie o modelo para retomar."),
    "window_open": gettext_lazy("O paciente escreveu nas últimas 24 horas: responda com texto."),
    "no_template": gettext_lazy("Escolha antes o modelo aprovado que retoma a conversa."),
    "quota_exceeded": gettext_lazy("O limite de mensagens do plano foi atingido."),
    "conversation_resolved": gettext_lazy("Esta conversa já foi resolvida. Reabra antes de encaminhar."),
    "not_forwarded": gettext_lazy("Esta conversa já está com a recepção."),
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


def _wait_text(since: datetime, now: datetime) -> str:
    """ "Espera há 18 min", in the largest whole unit."""
    minutes = max(int((now - since).total_seconds() // 60), 0)
    if minutes < 1:
        return gettext("Acabou de escrever")
    if minutes < 60:
        return gettext("Espera há %(count)s min") % {"count": minutes}
    if minutes < 48 * 60:
        return gettext("Espera há %(count)s h") % {"count": minutes // 60}
    days = minutes // (24 * 60)
    return ngettext("Espera há %(count)s dia", "Espera há %(count)s dias", days) % {"count": days}


def _situation(item: Any, last: Any, now: datetime) -> tuple[str, str]:
    """The code (the tone of ``status_badge``) and the words of how the conversation stands."""
    if item.status == Conversation.Status.RESOLVED:
        return "withdrawn", gettext("Resolvida")
    if item.waiting_since is not None:
        late = now - item.waiting_since >= LONG_WAIT
        return "failed" if late else "pending", _wait_text(item.waiting_since, now)
    if last is not None and last.direction == ConversationMessage.Direction.OUTBOUND:
        if last.status == ConversationMessage.Status.FAILED:
            return "failed", gettext("A resposta não saiu")
        return "completed", gettext("Respondida")
    return "running", gettext("Aberta")


def _words(last: Any) -> str:
    """What the last message says, in one line: its text, or what it is."""
    if last is None:
        return ""
    if last.redacted:
        return gettext("Texto apagado")
    if last.kind == ConversationMessage.Kind.TEMPLATE:
        return gettext("Modelo para retomar a conversa")
    if last.text:
        return Truncator(" ".join(last.text.split())).chars(PREVIEW)
    return str(MEDIA.get(last.media_type, gettext("Arquivo"))) if last.media_type else ""


def _preview(request: HttpRequest, last: Any) -> str:
    """The start of the last message, with who wrote it when it was not the patient."""
    words = _words(last)
    if not words or last.direction != ConversationMessage.Direction.OUTBOUND:
        return words
    if last.kind == ConversationMessage.Kind.ASSISTANT:
        who = gettext("Assistente")
    else:
        who = gettext("Você") if last.author_id == request.user.pk else gettext("Clínica")
    return gettext("%(who)s: %(text)s") % {"who": who, "text": words}


def _people(request: HttpRequest, ids: Any) -> dict[Any, str]:
    """Names of the people of the clinic by id, in one read; who left the organization is not there."""
    from skeleton.service_api.identity import IdentityService

    wanted = tuple(dict.fromkeys(pk for pk in ids if pk is not None))
    if not wanted:
        return {}
    return {row.sysid: row.display_name for row in IdentityService().people(actor=request.user, user_ids=wanted)}


def _responsible(request: HttpRequest, item: Any, people: dict[Any, str]) -> str:
    if item.assignee_id is None:
        return ""
    if item.assignee_id == request.user.pk:
        return gettext("Você")
    return people.get(item.assignee_id, gettext("Outra pessoa da clínica"))


def _rows(request: HttpRequest, found: Any) -> list[dict[str, Any]]:
    """The conversations as the lists show them: names and people in one read each."""
    ids = tuple(dict.fromkeys(item.patient_id for item in found if item.patient_id is not None))
    try:
        names = {row.sysid: row.display_name for row in PatientService().summaries(actor=request.user, patient_ids=ids)}
    except (NotFound, Forbidden):
        names = {}
    people = _people(request, (item.assignee_id for item in found))
    now = timezone.now()
    rows = []
    for item in found:
        code, label = _situation(item, item.last, now)
        rows.append(
            {
                "item": item,
                "phone": _phone(item),
                "name": names.get(item.patient_id) or item.contact_name or _phone(item),
                "known": item.patient_id is not None,
                "preview": _preview(request, item.last),
                "code": code,
                "label": label,
                "assignee": _responsible(request, item, people),
            }
        )
    return rows


def _chips(filters: Any, current: str) -> list[dict[str, Any]]:
    return [{"label": label, "url": f"?filter={code}", "current": code == current} for code, label in filters]


@require_GET
@clinic_page()
def inbox(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The conversations of the inbox, who waits longest first: open, the actor's, nobody's or resolved."""
    from skeleton.service_api.access import AccessService

    service = _service()
    context: dict[str, Any] = {"organization_id": organization_id, "own": False}
    try:
        box = service.inbox(actor=request.user)
    except NotFound:
        manages = "access.manage" in AccessService().capabilities(actor=request.user)
        if manages and not service.is_set_up(actor=request.user):
            return render(request, "med_messages/inbox_off.html", {**context, "campaigns": _campaigns(request)})
        raise Http404 from None
    current = request.GET.get("filter", "open")
    if current not in dict(FILTERS):
        current = "open"
    found = service.conversations(
        actor=request.user,
        status="resolved" if current == "resolved" else "open",
        mine=current == "mine",
        unassigned=current == "unassigned",
    )
    return render(
        request,
        "med_messages/inbox.html",
        {
            **context,
            "box": box,
            "rows": _rows(request, found),
            "chips": _chips(FILTERS, current),
            "current": current,
            "campaigns": _campaigns(request),
            "replies": True,
        },
    )


def _phone(item: Any) -> str:
    """The number as the registry writes it: WhatsApp sends "55" and the area code, without a plus."""
    phone = item.phone
    if phone.startswith("55") and len(phone) in (12, 13):
        return phone[2:]
    return f"+{phone}" if phone else ""


def _campaigns(request: HttpRequest) -> bool:
    """Whether the campaigns (#129) are of who opened the page: who changes the center."""
    from .service_api import MessagesService

    try:
        return MessagesService().center(actor=request.user).writable
    except NotFound:
        return False


@require_GET
@clinic_page()
def forwarded(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The conversations forwarded to the professional (#228): the same screen, with their own filters."""
    service = _service()
    if not service.can_receive(actor=request.user):
        raise Http404
    current = request.GET.get("filter", "waiting")
    if current not in dict(FORWARDED_FILTERS):
        current = "waiting"
    found = service.forwarded(actor=request.user, status=current)
    return render(
        request,
        "med_messages/inbox.html",
        {
            "organization_id": organization_id,
            "own": True,
            "rows": _rows(request, found),
            "chips": _chips(FORWARDED_FILTERS, current),
            "current": current,
            "replies": _quick(request) is not None,
        },
    )


def _quick(request: HttpRequest) -> Any:
    """The ready answers on, or ``None`` for who does not read them (nothing was ever forwarded to them)."""
    try:
        return _service().quick_replies(actor=request.user)
    except NotFound:
        return None


def _media_url(request: HttpRequest, item: Any) -> str:
    """The download of the file the patient sent (#211); the core's route checks the reader again."""
    from skeleton.service_api.files import FileService

    if item.attachment_id is None:
        return ""
    try:
        return FileService().download_url(actor=request.user, attachment_id=item.attachment_id)
    except NotFound:
        return ""  # Not available yet (the antivirus), or removed.


def _bubble(request: HttpRequest, item: Any, reader: bool) -> dict[str, Any]:
    labels = dict(ConversationMessage.Status.choices)
    url = _media_url(request, item) if reader else ""
    return {
        "item": item,
        "at": item.at,
        "outbound": item.direction == ConversationMessage.Direction.OUTBOUND,
        "assistant": item.kind == ConversationMessage.Kind.ASSISTANT,
        "template": item.kind == ConversationMessage.Kind.TEMPLATE,
        "media": MEDIA.get(item.media_type, gettext("Arquivo")) if item.media_type else "",
        "media_url": url,
        # The file is the inbox's: who only received the conversation asks the reception for it.
        "media_closed": item.attachment_id is not None and not reader,
        "media_lost": item.media_status in ("too_large", "unsupported", "quota_exceeded", "failed"),
        "status_label": labels.get(item.status, item.status),
        "error": services.REASONS.get(item.error, ""),
    }


def _handovers(request: HttpRequest, forwards: Any) -> list[dict[str, Any]]:
    """The lines of who the conversation went to, for the clinic only, each with its note."""
    people = _people(request, (pk for row in forwards for pk in (row.to_user_id, row.by_user_id)))
    unknown = gettext("Outra pessoa da clínica")
    lines = []
    for row in forwards:
        to, by = people.get(row.to_user_id, unknown), people.get(row.by_user_id, unknown)
        text = gettext("%(by)s encaminhou para %(to)s.") % {"by": by, "to": to}
        lines.append({"system": text, "note": row.note, "at": row.forwarded_at})
        if row.returned and row.ended_at is not None:
            text = gettext("%(to)s devolveu para a recepção.") % {"to": to}
            lines.append({"system": text, "note": row.return_note, "at": row.ended_at})
    return lines


def _next_appointment(request: HttpRequest, patient_id: UUID | None) -> dict[str, Any] | None:
    """The patient's next appointment among the schedules the person reads, and whether they may move it."""
    from applications.med_scheduling.service_api import SchedulingService

    if patient_id is None:
        return None
    scheduling = SchedulingService()
    try:
        found = scheduling.appointments(actor=request.user, patient_id=patient_id, start=timezone.now(), page_size=20)
        item = next((row for row in found.items if row.status in ("scheduled", "confirmed")), None)
        if item is None:
            return {"none": True}
        names = {row.sysid: row.display_name for row in scheduling.professionals(actor=request.user)}
        writable = {row.sysid for row in scheduling.schedules(actor=request.user) if row.writable}
    except (NotFound, Forbidden):
        return None
    return {
        "item": item,
        "professional": names.get(item.professional_id, ""),
        "can_move": item.schedule_id in writable,
    }


def _can_register(request: HttpRequest) -> bool:
    try:
        return any(row.writable for row in PatientService().registries(actor=request.user))
    except (NotFound, Forbidden):
        return False


@clinic_page()
def conversation(request: HttpRequest, organization_id: UUID, conversation_id: UUID) -> HttpResponse:
    """One conversation: the messages, the answer, who answers it, and beside it who the patient is."""
    service = _service()
    try:
        item = service.conversation(actor=request.user, conversation_id=conversation_id)
    except NotFound:
        raise Http404 from None
    try:
        box = service.inbox(actor=request.user)
    except NotFound:
        box = None  # A professional with the conversation forwarded to them (#228).
    writable = box is None or box.writable
    if writable and item.unread:
        with transaction.atomic():
            service.mark_read(actor=request.user, conversation_id=conversation_id)
        item = service.conversation(actor=request.user, conversation_id=conversation_id)
    thread = service.thread(actor=request.user, conversation_id=conversation_id)
    forwards = service.forwards(actor=request.user, conversation_id=conversation_id)
    replies = (_quick(request) or ()) if writable else ()
    chosen = next((reply for reply in replies if str(reply.sysid) == request.GET.get("quick", "")), None)
    form = forms.ReplyForm(
        initial={"text": chosen.text if chosen else "", "idempotency_key": f"reply-{uuid.uuid4().hex}"}
    )
    patient = None
    if item.patient_id is not None:
        try:
            patient = PatientService().header(actor=request.user, patient_id=item.patient_id)
        except (NotFound, Forbidden):
            patient = None
    code, label = _situation(item, thread[-1] if thread else None, timezone.now())
    people = _people(request, (item.assignee_id,))
    bubbles = [_bubble(request, row, box is not None) for row in thread]
    for line in _handovers(request, forwards):
        # After the last message before it: the messages keep the order they were recorded in.
        place = max((index for index, row in enumerate(bubbles, start=1) if row["at"] <= line["at"]), default=0)
        bubbles.insert(place, line)
    return render(
        request,
        "med_messages/conversation.html",
        {
            "organization_id": organization_id,
            "box": box,
            "writable": writable,
            "item": item,
            "phone": _phone(item),
            "name": patient.display_name if patient else item.contact_name or _phone(item),
            "patient": patient,
            "assignee": _responsible(request, item, people),
            "mine": item.assignee_id == request.user.pk,
            "situation": code,
            "situation_label": label,
            "appointment": _next_appointment(request, item.patient_id),
            "can_register": item.patient_id is None and _can_register(request),
            "answer_domain": ANSWER_DOMAIN,
            "media_domain": MEDIA_DOMAIN,
            "bubbles": bubbles,
            "replies": replies,
            "form": form,
            "reopen_key": f"reopen-{uuid.uuid4().hex}",
        },
    )


def _list_url(request: HttpRequest) -> str:
    """The list the person came from: the inbox, or the conversations forwarded to them."""
    try:
        _service().inbox(actor=request.user)
    except NotFound:
        return "med_messages:forwarded"
    return "med_messages:inbox"


def _target_hint(name: str, target: Any) -> str:
    """Why this professional: they attended the patient, or are about to."""
    if target.attended_at is None and target.next_at is None:
        return ""
    today = timezone.localdate()

    def day(moment: datetime) -> str:
        local = timezone.localtime(moment)
        if local.date() == today:
            return gettext("hoje, às %(hour)s") % {"hour": local.strftime("%H:%M")}
        return gettext("em %(day)s, às %(hour)s") % {
            "day": local.strftime("%d/%m"),
            "hour": local.strftime("%H:%M"),
        }

    if target.attended_at is not None:
        return gettext("Atendeu %(name)s %(when)s") % {"name": name, "when": day(target.attended_at)}
    return gettext("Tem consulta com %(name)s %(when)s") % {"name": name, "when": day(target.next_at)}


@clinic_page()
def forward(request: HttpRequest, organization_id: UUID, conversation_id: UUID) -> HttpResponse:
    """Hand the conversation to a professional, or back to the reception (#228), with a note for who receives it."""
    if request.method not in ("GET", "POST"):
        return HttpResponse(status=405)
    service = _service()
    try:
        item = service.conversation(actor=request.user, conversation_id=conversation_id)
        targets = service.forward_targets(actor=request.user, conversation_id=conversation_id)
        forwards = service.forwards(actor=request.user, conversation_id=conversation_id)
        last = service.thread(actor=request.user, conversation_id=conversation_id)[-1:]
    except (NotFound, Forbidden):
        raise Http404 from None
    list_url = _list_url(request)
    name = _name(request, item)
    options = [(str(row.user_id), row.name, _target_hint(name, row)) for row in targets]
    if any(row.live for row in forwards):
        options.append((forms.ForwardForm.RECEPTION, gettext("Recepção"), gettext("Volta para a fila de todos")))
    form = forms.ForwardForm(
        request.POST if request.method == "POST" else None,
        choices=[(value, label) for value, label, _hint in options],
        initial={"expected_revision": item.revision},
    )
    status_code = 200
    if request.method == "POST":
        status_code = 400
        if form.is_valid():
            chosen = form.cleaned_data["to"]
            back = chosen == forms.ForwardForm.RECEPTION
            try:
                with transaction.atomic():
                    service.forward(
                        actor=request.user,
                        conversation_id=conversation_id,
                        to_user_id=None if back else UUID(chosen),
                        note=form.cleaned_data["note"],
                        expected_revision=form.cleaned_data["expected_revision"],
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                form.add_error("note" if "note" in error.errors else "to", _errors(error))
            except Conflict as error:
                form.add_error(None, _conflict(error))
            else:
                if back:
                    messages.success(request, gettext("Conversa devolvida para a recepção."))
                else:
                    to = next(label for value, label, _hint in options if value == chosen)
                    messages.success(request, gettext("Conversa encaminhada para %(name)s.") % {"name": to})
                return redirect(list_url, organization_id)
    picked = form["to"].value()
    return render(
        request,
        "med_messages/conversation_forward.html",
        {
            "organization_id": organization_id,
            "item": item,
            "name": name,
            "list_url": list_url,
            "last": _words(last[0]) if last else "",
            "options": [
                {"value": value, "label": label, "hint": hint, "checked": value == picked}
                for value, label, hint in options
            ],
            "form": form,
        },
        status=status_code,
    )


def _name(request: HttpRequest, item: Any) -> str:
    if item.patient_id is not None:
        try:
            return PatientService().header(actor=request.user, patient_id=item.patient_id).display_name
        except (NotFound, Forbidden):
            pass
    return item.contact_name or _phone(item)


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
    taking = request.POST.get("take") == "1"
    method = service.take if taking else service.release
    try:
        with transaction.atomic():
            method(actor=request.user, conversation_id=conversation_id, expected_revision=_revision(request))
    except (NotFound, Forbidden):
        raise Http404 from None
    except Conflict as error:
        messages.error(request, _conflict(error))
    else:
        text = gettext("A conversa é sua.") if taking else gettext("A conversa ficou sem responsável.")
        messages.success(request, text)
    if not taking and _list_url(request) == "med_messages:forwarded":
        return redirect("med_messages:forwarded", organization_id)  # Given back: no longer theirs to open.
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
            messages.success(request, gettext("Conversa resolvida. Ela volta à lista se o paciente escrever de novo."))
            return redirect(_list_url(request), organization_id)
    return _back(organization_id, conversation_id)


@clinic_page()
def quick_replies(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The ready answers of the inbox, each turned on or off by the button of its row."""
    service = _service()
    try:
        rows = service.quick_replies(actor=request.user, active_only=False)
    except NotFound:
        raise Http404 from None
    if request.method == "POST":
        try:
            with transaction.atomic():
                service.set_quick_reply(
                    actor=request.user,
                    reply_id=UUID(request.POST.get("reply_id", "")),
                    is_active=request.POST.get("is_active") == "1",
                    expected_revision=_revision(request),
                )
        except (NotFound, Forbidden, ValueError):
            raise Http404 from None
        except Conflict as error:
            messages.error(request, _conflict(error))
        else:
            messages.success(request, gettext("Resposta pronta atualizada."))
        return redirect("med_messages:quick_replies", organization_id)
    return render(
        request,
        "med_messages/quick_replies.html",
        {
            "organization_id": organization_id,
            "writable": _writes_inbox(request),
            "list_url": _list_url(request),
            "rows": rows,
        },
    )


def _writes_inbox(request: HttpRequest) -> bool:
    try:
        return _service().inbox(actor=request.user).writable
    except NotFound:
        return False


@clinic_page()
def quick_reply_new(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """A new ready answer, on a page of its own."""
    if not _writes_inbox(request):
        raise Http404
    form = forms.QuickReplyForm(
        request.POST if request.method == "POST" else None,
        initial={"idempotency_key": f"quick-{uuid.uuid4().hex}"},
    )
    status_code = 200
    if request.method == "POST":
        status_code = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    _service().add_quick_reply(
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
        "med_messages/quick_reply_new.html",
        {"organization_id": organization_id, "form": form},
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


@require_GET
@clinic_page()
def inbox_setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The old address of the setup step (before #228): the inbox is turned on in the settings now."""
    return redirect("med_messages:settings_inbox", organization_id)


@clinic_page()
def settings_inbox(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Configurações › Mensagens e portal › Conversas: turn the inbox on, given to the reception and the administration."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    service = _service()
    access = AccessService()
    if "access.manage" not in access.capabilities(actor=request.user):
        raise Http404
    if service.is_set_up(actor=request.user):
        return redirect("med_messages:inbox", organization_id)
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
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
                messages.success(request, gettext("Caixa criada. As mensagens dos pacientes aparecem aqui."))
                return redirect("med_messages:inbox", organization_id)
    return render(
        request,
        "med_messages/settings_inbox.html",
        {"organization_id": organization_id, "settings_section": "whatsapp", "form": form},
        status=status_code,
    )
