"""Pages of the NFS-e app: every read and write goes through NfseService and the other apps' services.

The payer's name and document show only on the pages of who reads the invoices; filters go by GET
with codes only, a search by POST, and the month's file is named after the clinic's CNPJ and the
month, never a person. No page calls the issuer: a send only puts the invoice in the queue.
"""

from __future__ import annotations

import base64
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateformat import format as date_format
from django.utils.translation import gettext, gettext_lazy, ngettext
from django.views.decorators.http import require_GET, require_POST

from applications.med_patients.service_api import PatientService, clinic_page
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.web.confirm import Confirmation, confirmation_step
from skeleton.web.fragments import operation_status_response

from . import forms
from .models import Emitter
from .pages import conflict_text, error_text, fixed_on_emitter, pager, pending_text, problem_text
from .service_api import PAGE_SIZE, NfseService
from .templatetags.med_nfse_format import reais

STATUS_DOMAIN = "med_nfse.invoice"
OPEN_STATUSES = ("in_review", "queued", "rejected", "cancel_pending", "cancel_refused")
TABS = (
    ("open", gettext_lazy("A emitir")),
    ("issued", gettext_lazy("Emitidas")),
    ("closed", gettext_lazy("Canceladas e outras")),
)
TAB_STATUSES = {
    "open": OPEN_STATUSES,
    "issued": ("issued",),
    "closed": ("cancelled", "replaced", "discarded"),
}
# How long the page follows a batch; an issuer out of the air is tried again by the core for hours.
FOLLOW_FOR = timedelta(minutes=2)


def _service() -> NfseService:
    return NfseService()


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    return _number(request.POST.get("expected_revision", ""), default=0)


def _number(value: str, *, default: int) -> int:
    try:
        return int(value)
    except ValueError:
        return default


def _month(text: str) -> tuple[int, int] | None:
    """ "2026-12" as (2026, 12), or ``None`` for anything else."""
    year, _dash, month = text.partition("-")
    if not (year.isdigit() and month.isdigit() and len(year) == 4 and 1 <= int(month) <= 12 and int(year) >= 2020):
        return None
    return int(year), int(month)


def _settings_url(request: HttpRequest, organization_id: UUID) -> str:
    """The emitter's registration, for who administers the organization's apps (the page asks for ``apps.manage``)."""
    from skeleton.service_api.access import AccessService

    if "apps.manage" not in AccessService().capabilities(actor=request.user):
        return ""
    return reverse("med_nfse:settings", args=(organization_id,))


def _link(row: Any, numbers: dict[UUID, str]) -> str:
    """How an invoice is tied to its replacement (#204), by the NFS-e numbers: never a person."""
    if row.replaced_by_id:
        number = numbers.get(row.replaced_by_id, "")
        return gettext("Substituída pela NFS-e %(number)s") % {"number": number} if number else gettext("Substituída")
    if row.replaces_id:
        number = numbers.get(row.replaces_id, "")
        return gettext("Substitui a NFS-e %(number)s") % {"number": number} if number else gettext("Nota substituta")
    return ""


# ------------------------------------------------------------------------------------ routine


def _summary(tab: str, pending: Any, found: Any, month: tuple[int, int] | None) -> str:
    """The line under the title: what waits, or how much was issued in the month."""
    if tab == "issued" and month is not None:
        text = ngettext(
            "%(count)d nota emitida em %(month)s, %(total)s.",
            "%(count)d notas emitidas em %(month)s, %(total)s.",
            found.total,
        )
        name = date_format(date(month[0], month[1], 1), "F \\d\\e Y").lower()
        return text % {"count": found.total, "month": name, "total": reais(found.amount)}
    if tab != "open":
        return gettext("As notas canceladas, substituídas e descartadas.")
    return pending_text(pending)


def _can_set_up(request: HttpRequest) -> bool:
    """Whether the empty page offers the setup: nothing set up yet, and the person manages the access."""
    from skeleton.service_api.access import AccessService

    managing = "access.manage" in AccessService().capabilities(actor=request.user)
    return managing and not _service().is_set_up(actor=request.user)


@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """NFS-e: what to send and the refused ones first; the issued by month, and the ones out of the books."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        context = {"organization_id": organization_id, "section": "home", "can_set_up": _can_set_up(request)}
        return render(request, "med_nfse/empty.html", context)
    tab = request.GET.get("tab", "open")
    if tab not in TAB_STATUSES:
        tab = "open"
    today = timezone.localdate()
    month = (_month(request.GET.get("month", "")) or (today.year, today.month)) if tab == "issued" else None
    # The search goes by POST: a name never lands in the address.
    term = request.POST.get("q", "").strip()[:100] if request.method == "POST" else ""
    page = _number(request.POST.get("page", "") or request.GET.get("page", ""), default=1)
    arguments = {"actor": request.user, "statuses": TAB_STATUSES[tab], "month": month, "page": max(page, 1)}
    search_error = ""
    try:
        found = service.invoice_page(**arguments, query=term)
    except InvalidInput as error:
        search_error = _errors(error)
        found = service.invoice_page(**arguments)
    pending = service.pending(actor=request.user)
    numbers = dict(found.numbers)
    query = f"tab={tab}" + (f"&month={month[0]:04d}-{month[1]:02d}" if month else "")
    return render(
        request,
        "med_nfse/home.html",
        {
            "organization_id": organization_id,
            "section": "home",
            "book": book,
            "emitter": service.emitter(actor=request.user),
            "settings_url": _settings_url(request, organization_id),
            "tab": tab,
            "views": [{"label": label, "url": f"?tab={key}", "current": key == tab} for key, label in TABS],
            "rows": [
                {
                    "invoice": row,
                    "error": error_text(row.last_error) if row.last_error else "",
                    "link": _link(row, numbers),
                }
                for row in found.items
            ],
            "summary": _summary(tab, pending, found, month),
            "pending": pending,
            "pager": pager(found, size=PAGE_SIZE, query=query),
            "query": query,
            "search_term": term,
            "search_error": search_error,
            "month": f"{month[0]:04d}-{month[1]:02d}" if month else "",
            # When the page began to follow what was just sent; 0 when it does not.
            "following": int(timezone.now().timestamp()) if tab == "open" and "sending" in request.GET else 0,
            "status_domain": STATUS_DOMAIN,
        },
    )


@require_GET
@clinic_page()
def sending_status(request: HttpRequest, organization_id: UUID, since: int) -> HttpResponse:
    """The state of what was just sent, for the box of the page: counts only."""
    try:
        invoices = _service().invoices(actor=request.user, status="queued")
    except NotFound:
        raise Http404 from None
    home_url = reverse("med_nfse:home", args=(organization_id,))
    if invoices and 0 <= timezone.now().timestamp() - since < FOLLOW_FOR.total_seconds():
        text = ngettext("Enviando %(count)d nota…", "Enviando %(count)d notas…", len(invoices))
        return operation_status_response("running", text % {"count": len(invoices)})
    return operation_status_response("done", gettext("Envio terminado."), home_url)


@require_POST
@clinic_page()
def review(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """ "Conferir pagamentos": turn the new payments into invoices, as the person reads them."""
    try:
        with transaction.atomic():
            result = _service().review_payments(actor=request.user)
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Você só lê a NFS-e."))
    else:
        messages.success(
            request,
            gettext("%(created)s, %(skipped)s sem nota.")
            % {
                "created": ngettext("%(count)d nota criada", "%(count)d notas criadas", result.created)
                % {"count": result.created},
                "skipped": ngettext("%(count)d pagamento", "%(count)d pagamentos", result.skipped)
                % {"count": result.skipped},
            },
        )
        if result.unreadable:
            messages.info(
                request,
                ngettext(
                    "%(count)d pagamento de um caixa que você não vê ficou para quem o vê.",
                    "%(count)d pagamentos de caixas que você não vê ficaram para quem os vê.",
                    result.unreadable,
                )
                % {"count": result.unreadable},
            )
    return redirect("med_nfse:home", organization_id)


def _describe_action(request: HttpRequest, organization_id: UUID, invoice_id: UUID, action: str) -> Confirmation | None:
    """The confirmation of "Descartar", which nothing takes back; the other actions have a page of their own."""
    if action != "discard":
        raise Http404
    try:
        invoice = _service().invoice(actor=request.user, invoice_id=invoice_id)
    except NotFound:
        raise Http404 from None
    return Confirmation(
        title=gettext("Descartar a nota de %(payer)s") % {"payer": invoice.payer_name or gettext("tomador sem CPF")},
        subject=gettext("Pagamento %(code)s · %(amount)s")
        % {"code": invoice.charge_code, "amount": reais(invoice.amount)},
        message=gettext("A nota sai de A emitir e nada é enviado ao emissor nacional."),
        consequences=(
            gettext("Este pagamento fica sem NFS-e."),
            gettext("Uma nota descartada não volta para o envio."),
        ),
        submit_label=gettext("Descartar nota"),
        cancel_url=reverse("med_nfse:home", args=(organization_id,)),
        hidden={"expected_revision": invoice.revision},
    )


@clinic_page()
@confirmation_step(_describe_action)
@require_POST
def invoice_action(request: HttpRequest, organization_id: UUID, invoice_id: UUID, action: str) -> HttpResponse:
    """Send, discard or try again the cancellation of one invoice, with CAS."""
    service = _service()
    calls = {
        "emit": (service.emit, gettext("Nota enviada para o emissor nacional.")),
        "discard": (service.discard, gettext("Nota descartada.")),
        "cancel": (service.retry_cancellation, gettext("Cancelamento pedido de novo.")),
    }
    if action not in calls:
        raise Http404
    call, text = calls[action]
    try:
        with transaction.atomic():
            call(actor=request.user, invoice_id=invoice_id, expected_revision=_revision(request))
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Só quem altera a NFS-e e o caixa da nota faz esta ação."))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    except InvalidInput as error:
        messages.error(request, _errors(error))
    else:
        messages.success(request, text)
        if action == "emit":
            return redirect(_following(organization_id))
    return redirect("med_nfse:home", organization_id)


def _following(organization_id: UUID) -> str:
    """The list of what is to issue, following what was just sent."""
    return reverse("med_nfse:home", args=(organization_id,)) + "?sending=1"


def _writable_book(request: HttpRequest) -> bool:
    try:
        return _service().book(actor=request.user).writable
    except NotFound:
        raise Http404 from None


@require_GET
@clinic_page()
def send(request: HttpRequest, organization_id: UUID, invoice_id: UUID) -> HttpResponse:
    """ "Enviar" of one invoice: what goes in it, what cannot be taken back and how it is corrected later."""
    service = _service()
    try:
        invoice = service.invoice(actor=request.user, invoice_id=invoice_id)
    except NotFound:
        raise Http404 from None
    if not _writable_book(request) or invoice.status not in ("in_review", "rejected"):
        messages.error(request, gettext("A situação da nota não permite esta ação."))
        return redirect("med_nfse:home", organization_id)
    check = service.sending_check(actor=request.user)
    held = {item.invoice.sysid: item.problems for item in check.held}.get(invoice.sysid, ())
    consequences = [
        gettext("A nota é emitida no emissor nacional e não pode ser alterada."),
        gettext("Para corrigir, use Substituir na nota emitida."),
        gettext("Estornar o pagamento cancela a nota."),
    ]
    if not invoice.payer_document:
        consequences.insert(0, gettext("Sem CPF ou CNPJ, a nota sai sem o tomador."))
    blocking = [code for code in held if code not in ("payer_document_missing", "payer_name_missing")]
    return render(
        request,
        "med_nfse/send.html",
        {
            "organization_id": organization_id,
            "invoice": invoice,
            "emitter": service.emitter(actor=request.user),
            "consequences": consequences,
            "emitter_problems": [problem_text(code) for code in check.emitter_problems],
            "problems": [problem_text(code) for code in blocking],
            "settings_url": _settings_url(request, organization_id),
        },
    )


@clinic_page()
def send_batch(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """ "Enviar todas": one confirmation with the quantity, the total and what does not go, and why (#231).

    The form carries each invoice of the page with its revision, so what goes is what was read;
    a refresh or a second click finds them in the queue and sends nothing.
    """
    service = _service()
    if not _writable_book(request):
        messages.error(request, gettext("Você só lê a NFS-e."))
        return redirect("med_nfse:home", organization_id)
    if request.method == "POST":
        try:
            items = tuple(
                (UUID(invoice_id), int(revision))
                for invoice_id, _colon, revision in (value.partition(":") for value in request.POST.getlist("invoice"))
            )
        except ValueError:
            raise Http404 from None
        try:
            with transaction.atomic():
                result = service.send_batch(actor=request.user, items=items)
        except NotFound:
            raise Http404 from None
        except Forbidden:
            messages.error(request, gettext("Você só lê a NFS-e."))
        except Conflict as error:
            messages.error(request, conflict_text(error))
        except InvalidInput as error:
            messages.error(request, _errors(error))
        else:
            if result.sent:
                text = ngettext(
                    "%(count)d nota enviada para o emissor nacional, %(total)s. A recusada aparece aqui com o motivo.",
                    "%(count)d notas enviadas para o emissor nacional, %(total)s. "
                    "As recusadas aparecem aqui com o motivo.",
                    result.sent,
                )
                messages.success(request, text % {"count": result.sent, "total": reais(result.total)})
            reasons: dict[str, int] = {}
            for _invoice_id, code in result.not_sent:
                reasons[code] = reasons.get(code, 0) + 1
            for code, count in reasons.items():
                text = ngettext("%(count)d nota não foi: %(why)s", "%(count)d notas não foram: %(why)s", count)
                messages.warning(request, text % {"count": count, "why": problem_text(code)})
            if result.sent:
                return redirect(_following(organization_id))
        return redirect("med_nfse:home", organization_id)
    check = service.sending_check(actor=request.user)
    if not check.ready and not check.held:
        messages.info(request, gettext("Nenhuma nota por enviar."))
        return redirect("med_nfse:home", organization_id)
    consequences = [
        gettext("As notas são enviadas ao emissor nacional e não podem ser alteradas depois."),
        gettext("Para corrigir uma nota emitida, use Substituir."),
    ]
    if check.rejected:
        text = ngettext(
            "A nota recusada de %(names)s não vai neste envio.",
            "As notas recusadas de %(names)s não vão neste envio.",
            len(check.rejected),
        )
        names = [item.payer_name or gettext("tomador sem CPF") for item in check.rejected[:3]]
        if len(check.rejected) > 3:
            names.append(gettext("mais %(count)d") % {"count": len(check.rejected) - 3})
        consequences.append(text % {"names": ", ".join(names)})
    if check.remaining:
        text = ngettext(
            "Vão as 100 mais antigas; %(count)d fica para o próximo envio.",
            "Vão as 100 mais antigas; %(count)d ficam para o próximo envio.",
            check.remaining,
        )
        consequences.append(text % {"count": check.remaining})
    return render(
        request,
        "med_nfse/send_batch.html",
        {
            "organization_id": organization_id,
            "check": check,
            "held": [
                {"invoice": item.invoice, "why": " ".join(problem_text(code) for code in item.problems)}
                for item in check.held
            ],
            "count": len(check.ready),
            "emitter_problems": [problem_text(code) for code in check.emitter_problems],
            "settings_url": _settings_url(request, organization_id),
            "consequences": consequences,
        },
    )


@clinic_page()
def correct(request: HttpRequest, organization_id: UUID, invoice_id: UUID) -> HttpResponse:
    """ "Corrigir": the reason of the refusal on top, the payer and the description to fix, and send again (#231)."""
    service = _service()
    try:
        invoice = service.invoice(actor=request.user, invoice_id=invoice_id)
    except NotFound:
        raise Http404 from None
    if not _writable_book(request) or invoice.status not in ("in_review", "rejected"):
        messages.error(request, gettext("A situação da nota não permite esta ação."))
        return redirect("med_nfse:home", organization_id)
    initial = {
        "payer_document": invoice.payer_document,
        "payer_name": invoice.payer_name,
        "description": invoice.description,
    }
    form = forms.CorrectForm(request.POST or None, initial=initial)
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.correct(
                        actor=request.user,
                        invoice_id=invoice_id,
                        expected_revision=_revision(request),
                        **form.cleaned_data,
                    )
            except NotFound:
                raise Http404 from None
            except Forbidden:
                form.add_error(None, gettext("Só quem altera a NFS-e e o caixa da nota faz esta ação."))
            except InvalidInput as error:
                for field, texts in error.errors.items():
                    form.add_error(field if field in form.fields else None, " ".join(str(text) for text in texts))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Nota corrigida e enviada para o emissor nacional."))
                return redirect(_following(organization_id))
    return render(
        request,
        "med_nfse/correct.html",
        {
            "organization_id": organization_id,
            "invoice": invoice,
            "reason": error_text(invoice.last_error) if invoice.last_error else "",
            "on_emitter": fixed_on_emitter(invoice.last_error),
            "settings_url": _settings_url(request, organization_id),
            "form": form,
            "status_domain": STATUS_DOMAIN,
        },
        status=status,
    )


@require_GET
@clinic_page()
def danfse(request: HttpRequest, organization_id: UUID, invoice_id: UUID) -> HttpResponse:
    """The DANFSe of an issued invoice (NT 008), to print or save as PDF."""
    try:
        found = _service().danfse(actor=request.user, invoice_id=invoice_id)
    except (NotFound, Conflict):
        raise Http404 from None
    return render(request, "med_nfse/danfse.html", {"organization_id": organization_id, "danfse": found})


def _token(request: HttpRequest) -> str:
    """The key of the replacement page: the one it was drawn with, so a second submit makes one note."""
    try:
        return str(UUID(request.POST.get("token", "")))
    except ValueError:
        return str(uuid.uuid4())


@clinic_page()
def replace(request: HttpRequest, organization_id: UUID, invoice_id: UUID) -> HttpResponse:
    """ "Substituir": a new NFS-e with the payer and the description corrected, and the layout's motive (#204)."""
    service = _service()
    try:
        book = service.book(actor=request.user)
        invoice = service.invoice(actor=request.user, invoice_id=invoice_id)
    except NotFound:
        raise Http404 from None
    if not book.writable:
        messages.error(request, gettext("Você só lê a NFS-e."))
        return redirect("med_nfse:home", organization_id)
    if invoice.status != "issued":
        messages.error(request, gettext("Só a nota emitida pode ser substituída."))
        return redirect("med_nfse:home", organization_id)
    initial = {
        "payer_document": invoice.payer_document,
        "payer_name": invoice.payer_name,
        "description": invoice.description,
    }
    form = forms.ReplaceForm(request.POST or None, initial=initial)
    token = _token(request)
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            values = form.cleaned_data
            try:
                with transaction.atomic():
                    service.replace(
                        actor=request.user,
                        invoice_id=invoice_id,
                        expected_revision=_revision(request),
                        reason=values["reason"],
                        reason_text=values["reason_text"],
                        payer_document=values["payer_document"],
                        payer_name=values["payer_name"],
                        description=values["description"],
                        idempotency_key=f"page-replace-{token}",
                    )
            except NotFound:
                raise Http404 from None
            except Forbidden:
                form.add_error(None, gettext("Só quem altera a NFS-e e o caixa da nota faz esta ação."))
            except InvalidInput as error:
                for field, texts in error.errors.items():
                    form.add_error(field if field in form.fields else None, " ".join(str(text) for text in texts))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(
                    request,
                    gettext("Nota substituta enviada para o emissor nacional. A antiga fica emitida até ela sair."),
                )
                return redirect(_following(organization_id))
    return render(
        request,
        "med_nfse/replace.html",
        {
            "organization_id": organization_id,
            "invoice": invoice,
            "form": form,
            "token": token,
            "status_domain": STATUS_DOMAIN,
        },
        status=status,
    )


@require_GET
@clinic_page()
def report(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The month's report for the accountant (#16): the totals, and the ZIP with the XMLs and the CSV."""
    today = timezone.localdate()
    month = _month(request.GET.get("month", "") or f"{today:%Y-%m}")
    download = request.GET.get("download") == "zip"
    if month is None:
        messages.error(request, gettext("Escolha um mês válido."))
        return redirect("med_nfse:report", organization_id)
    service = _service()
    try:
        found = service.month_report(actor=request.user, year=month[0], month=month[1], with_file=download)
    except NotFound:
        raise Http404 from None
    if download:
        response = HttpResponse(base64.b64decode(found.zip_base64), content_type="application/zip")
        response["Content-Disposition"] = f'attachment; filename="{found.filename}"'
        response["Cache-Control"] = "no-store"
        return response
    return render(
        request,
        "med_nfse/report.html",
        {
            "organization_id": organization_id,
            "section": "report",
            "report": found,
            "month": f"{month[0]:04d}-{month[1]:02d}",
            "missing": _missing_rows(found, organization_id),
        },
    )


def _missing_rows(found: Any, organization_id: UUID) -> list[dict[str, Any]]:
    """ "Falta conferir" of the month: what does not enter the file yet, with where to solve it."""
    if not found.pending:
        return []
    waiting = found.pending - found.rejected
    parts = []
    if waiting:
        parts.append(ngettext("%(count)d nota por emitir", "%(count)d notas por emitir", waiting) % {"count": waiting})
    if found.rejected:
        parts.append(ngettext("%(count)d recusada", "%(count)d recusadas", found.rejected) % {"count": found.rejected})
    return [
        {
            "title": gettext(" e ").join(parts),
            "detail": gettext("%(total)s não entram no arquivo do mês.") % {"total": reais(found.pending_total)},
            "icon": "billing",
            "tone": "warning",
            "action": {
                "label": gettext("Abrir as notas"),
                "url": reverse("med_nfse:home", args=(organization_id,)),
            },
        }
    ]


# ------------------------------------------------------------------------------------ setup


def _setup_flow(request: HttpRequest) -> Any:
    return PatientService().setup_flow(actor=request.user, current="med_nfse.book")


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "NFS-e" of the clinic setup assistant: the book, shared with the groups chosen."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = _setup_flow(request)
    service = _service()
    if service.is_set_up(actor=request.user):
        return render(
            request, "med_nfse/setup.html", {"organization_id": organization_id, "setup_flow": flow, "done": True}
        )
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    group = AccessService().profile_group(actor=request.user, profile_id="med_finance.finance")
    initial = [str(group.sysid)] if group is not None else []
    form = forms.SetupForm(request.POST or None, groups=groups, initial={"writer_groups": initial})
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.setup(
                        actor=request.user,
                        writer_group_ids=tuple(UUID(value) for value in form.cleaned_data["writer_groups"]),
                        idempotency_key=f"page-setup-{organization_id}",
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("NFS-e configurada."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(
        request,
        "med_nfse/setup.html",
        {"organization_id": organization_id, "setup_flow": flow, "form": form, "done": False},
        status=status,
    )


def _certificates(request: HttpRequest) -> list[Any]:
    """The clinic's active A1 certificates in the vault, as the person reads them."""
    from applications.med_signature.service_api import SignatureService

    try:
        rows = SignatureService().certificates(actor=request.user)
    except (NotFound, Forbidden):
        return []
    return [item for item in rows if item.kind == "company" and item.status == "active"]


def _percent(value: int | None) -> Decimal | None:
    return Decimal(value) / 100 if value is not None else None


@clinic_page()
def settings(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Configurações › NFS-e: the practice's registration as the emitter (#11)."""
    service = _service()
    try:
        current = service.emitter(actor=request.user)
    except NotFound:
        raise Http404 from None
    if current is not None:
        initial = {
            "enabled": current.enabled,
            "mode": current.mode,
            "environment": current.environment,
            "cnpj": current.cnpj,
            "municipal_registration": current.municipal_registration,
            "municipality": current.municipality,
            "simples": current.simples,
            "simples_regime": current.simples_regime,
            "simples_rate": _percent(current.simples_rate),
            "special_regime": current.special_regime,
            "service_code": current.service_code,
            "municipal_service_code": current.municipal_service_code,
            "nbs": current.nbs,
            "iss_rate": _percent(current.iss_rate),
            "ibs_cst": current.ibs_cst,
            "ibs_class": current.ibs_class,
            "operation_code": current.operation_code,
            "series": current.series,
            "certificate": str(current.certificate_id or ""),
            "default_description": current.default_description,
            "starts_on": current.starts_on,
        }
    else:
        initial = {
            "mode": Emitter.Mode.REVIEW,
            "environment": Emitter.Environment.RESTRICTED,
            "simples": Emitter.Simples.NONE,
            "special_regime": "0",
            "service_code": "040101",
            "nbs": "123012200",
            "ibs_cst": "200",
            "ibs_class": "200029",
            "operation_code": "030101",
            "series": "1",
            "starts_on": timezone.localdate(),
        }
    form = forms.EmitterForm(request.POST or None, initial=initial, certificates=_certificates(request))
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            values = form.cleaned_data
            try:
                with transaction.atomic():
                    service.configure_emitter(
                        actor=request.user,
                        enabled=values["enabled"],
                        mode=values["mode"],
                        environment=values["environment"],
                        cnpj=values["cnpj"],
                        municipality=values["municipality"],
                        starts_on=values["starts_on"],
                        simples=values["simples"],
                        simples_regime=values["simples_regime"],
                        special_regime=values["special_regime"],
                        municipal_registration=values["municipal_registration"],
                        service_code=values["service_code"],
                        municipal_service_code=values["municipal_service_code"],
                        nbs=values["nbs"],
                        iss_rate=forms.hundredths(values["iss_rate"]),
                        simples_rate=forms.hundredths(values["simples_rate"]),
                        ibs_cst=values["ibs_cst"],
                        ibs_class=values["ibs_class"],
                        operation_code=values["operation_code"],
                        series=values["series"],
                        certificate_id=UUID(values["certificate"]) if values["certificate"] else None,
                        default_description=values["default_description"],
                        expected_revision=current.revision if current else None,
                    )
            except NotFound:
                raise Http404 from None
            except Forbidden:
                form.add_error(None, gettext("Você só lê a NFS-e."))
            except InvalidInput as error:
                for field, texts in error.errors.items():
                    name = "certificate" if field == "certificate_id" else field
                    form.add_error(name if name in form.fields else None, " ".join(str(text) for text in texts))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Cadastro do emitente salvo."))
                return redirect("med_nfse:settings", organization_id)
    return render(
        request,
        "med_nfse/settings.html",
        {"organization_id": organization_id, "form": form, "emitter": current, "settings_section": "nfse"},
        status=status,
    )
