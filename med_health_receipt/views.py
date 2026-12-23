"""Pages of the Receita Saúde app: every read and write goes through HealthReceiptService and the other apps' services.

Names and CPFs show only on the pages of who reads the receipts; filters go by GET with codes and
``sysid``s only, a search by POST, and the batch and report files are named after their key and month, never a person.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.core import signing
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy, ngettext
from django.views.decorators.http import require_GET, require_POST

from applications.med_patients.service_api import PatientService, clinic_page
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.web.confirm import Confirmation, confirmation_step

from . import forms
from .exports import receipts_csv
from .integration import ISSUER_DOMAIN, RECEIPT_DOMAIN
from .models import IssuerSettings
from .returns import MAX_BYTES
from .service_api import PAGE_SIZE, HealthReceiptService, ReturnEntry
from .templatetags.med_health_receipt_format import reais

OPEN_STATUSES = ("in_review", "pending", "sent", "rejected", "cancel_pending")
TABS = (
    ("open", gettext_lazy("A emitir"), OPEN_STATUSES),
    ("issued", gettext_lazy("Emitidos"), ("issued",)),
    ("closed", gettext_lazy("Cancelados e descartados"), ("cancelled", "discarded")),
)


def _service() -> HealthReceiptService:
    return HealthReceiptService()


def conflict_text(error: Conflict) -> str:
    texts = {
        "stale_revision": gettext("O recibo mudou desde que a página abriu. Atualize a página e tente de novo."),
        "invalid_transition": gettext("A situação do recibo não permite esta ação."),
        "nothing_to_send": gettext("Não há recibo pendente deste profissional no ano escolhido."),
        "settings_exist": gettext("Este profissional já tem configuração. Atualize a página e tente de novo."),
        "already_set_up": gettext("O Receita Saúde já foi configurado nesta organização."),
        "number_used": gettext("Um dos números já está em outro recibo. Nada foi gravado."),
    }
    return texts.get(error.code, gettext("A operação conflita com o estado atual."))


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    return _number(request.POST.get("expected_revision", ""), default=0)


def _number(value: str, *, default: int) -> int:
    try:
        return int(value)
    except ValueError:
        return default


def _pager(found: Any, query: str) -> Any:
    """The page of ``ReceiptPage`` in the shape the core's pagination components read; ``query`` never has a term."""
    return SimpleNamespace(
        paginator=SimpleNamespace(count=found.total, num_pages=found.pages),
        number=found.page,
        start_index=(found.page - 1) * PAGE_SIZE + 1 if found.total else 0,
        end_index=(found.page - 1) * PAGE_SIZE + len(found.items),
        has_previous=found.page > 1,
        has_next=found.page < found.pages,
        previous_page_number=found.page - 1,
        next_page_number=found.page + 1,
        previous_url=f"?{query}&page={found.page - 1}",
        next_url=f"?{query}&page={found.page + 1}",
    )


def _professionals(request: HttpRequest) -> list[Any]:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        return list(SchedulingService().professionals(actor=request.user, active_only=False))
    except (NotFound, Forbidden):
        return []


def _mine(request: HttpRequest) -> Any:
    from applications.med_scheduling.service_api import SchedulingService

    return SchedulingService().my_professional(actor=request.user)


# ------------------------------------------------------------------------------------ routine


def _summary(pending: Any) -> str:
    """ "3 recibos por emitir e 1 para cancelar, …": what waits, before the list."""
    waiting = pending.to_approve + pending.to_issue
    parts = []
    if waiting:
        text = ngettext("%(count)d recibo por emitir, %(total)s", "%(count)d recibos por emitir, %(total)s", waiting)
        parts.append(text % {"count": waiting, "total": reais(pending.amount)})
    if pending.to_cancel:
        parts.append(gettext("%(count)d para cancelar no app oficial") % {"count": pending.to_cancel})
    if not parts:
        return gettext("Recibos dos pagamentos de pessoas físicas, por profissional. Nenhum por emitir.")
    return gettext(" e ").join(parts) + "."


def _can_set_up(request: HttpRequest) -> bool:
    """Whether the empty page offers the setup: nothing set up yet, and the person manages the access."""
    from skeleton.service_api.access import AccessService

    managing = "access.manage" in AccessService().capabilities(actor=request.user)
    return managing and not _service().is_set_up(actor=request.user)


@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Receita Saúde: the receipts of every professional the person reads, each with its next step (#231)."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        context = {"organization_id": organization_id, "section": "home", "can_set_up": _can_set_up(request)}
        return render(request, "med_health_receipt/empty.html", context)
    tab = request.GET.get("tab", "open")
    statuses = {key: found for key, _label, found in TABS}
    if tab not in statuses:
        tab = "open"
    professionals = _professionals(request)
    chosen = request.GET.get("professional", "")
    professional_id = next((item.sysid for item in professionals if str(item.sysid) == chosen), None)
    # The search goes by POST: a name never lands in the address.
    term = request.POST.get("q", "").strip()[:100] if request.method == "POST" else ""
    page = _number(request.POST.get("page", "") or request.GET.get("page", ""), default=1)
    arguments = {
        "actor": request.user,
        "statuses": statuses[tab],
        "professional_id": professional_id,
        "page": max(page, 1),
    }
    search_error = ""
    try:
        found = service.receipt_page(**arguments, query=term)
    except InvalidInput as error:
        search_error = _errors(error)
        found = service.receipt_page(**arguments)
    pending = service.pending(actor=request.user)
    names = {item.sysid: item.display_name for item in professionals}
    kept = f"&professional={professional_id}" if professional_id else ""
    mine = _mine(request)
    batch_for = professional_id or (mine.sysid if mine is not None else None)
    return render(
        request,
        "med_health_receipt/home.html",
        {
            "organization_id": organization_id,
            "section": "home",
            "book": book,
            "tab": tab,
            "views": [{"label": label, "url": f"?tab={key}{kept}", "current": key == tab} for key, label, _all in TABS],
            "rows": [(row, names.get(row.professional_id, "")) for row in found.items],
            "pending": pending,
            "has_batches": tab == "open" and book.writable and bool(service.open_batches(actor=request.user)),
            "summary": _summary(pending),
            "professionals": professionals,
            "professional_id": professional_id,
            "pager": _pager(found, f"tab={tab}{kept}"),
            "query": f"tab={tab}{kept}",
            "search_term": term,
            "search_error": search_error,
            "status_domain": RECEIPT_DOMAIN,
            "batch_form": forms.BatchForm(
                professionals=professionals,
                initial={"professional": batch_for, "year": timezone.localdate().year},
            )
            if book.writable and professionals and tab == "open"
            else None,
        },
    )


@require_POST
@clinic_page()
def review(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """ "Conferir pagamentos": turn the new payments into receipts, as the person reads them."""
    try:
        with transaction.atomic():
            result = _service().review_payments(actor=request.user)
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Você só lê o Receita Saúde."))
    else:
        messages.success(
            request,
            gettext("%(created)s, %(skipped)s sem recibo.")
            % {
                "created": ngettext("%(count)d recibo criado", "%(count)d recibos criados", result.created)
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
    return redirect("med_health_receipt:home", organization_id)


def _describe_action(request: HttpRequest, organization_id: UUID, receipt_id: UUID, action: str) -> Confirmation | None:
    """The confirmation of "Registrar cancelamento"; the number of an issuance has a page of its own."""
    if action != "cancel":
        raise Http404
    try:
        receipt = _service().receipt(actor=request.user, receipt_id=receipt_id)
    except NotFound:
        raise Http404 from None
    return Confirmation(
        title=gettext("Registrar o cancelamento do recibo de %(payer)s") % {"payer": receipt.payer_name},
        subject=gettext("Pagamento %(code)s · %(amount)s")
        % {"code": receipt.charge_code, "amount": reais(receipt.amount)},
        message=gettext("O pagamento foi estornado. Cancele antes o recibo no app oficial: aqui fica só o registro."),
        consequences=(
            gettext("O recibo passa para Cancelados."),
            gettext("Este registro não cancela o recibo na Receita."),
        ),
        submit_label=gettext("Já cancelei no app oficial"),
        cancel_url=reverse("med_health_receipt:home", args=(organization_id,)),
        hidden={"expected_revision": receipt.revision},
    )


@clinic_page()
def issue(request: HttpRequest, organization_id: UUID, receipt_id: UUID) -> HttpResponse:
    """ "Registrar emissão": the number the official app gave, beside the data to check it against (#231)."""
    service = _service()
    try:
        receipt = service.receipt(actor=request.user, receipt_id=receipt_id)
        book = service.book(actor=request.user)
    except NotFound:
        raise Http404 from None
    if not book.writable or receipt.status not in ("pending", "sent", "cancel_pending"):
        messages.error(request, gettext("A situação do recibo não permite esta ação."))
        return redirect("med_health_receipt:home", organization_id)
    form = forms.IssuanceForm(request.POST or None, initial={"protocol": receipt.protocol})
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.register_issuance(
                        actor=request.user,
                        receipt_id=receipt_id,
                        protocol=form.cleaned_data["protocol"],
                        expected_revision=_revision(request),
                    )
            except NotFound:
                raise Http404 from None
            except Forbidden:
                form.add_error(None, gettext("Só o profissional do recibo ou quem altera um caixa faz esta ação."))
            except InvalidInput as error:
                form.add_error("protocol", _errors(error))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Emissão registrada."))
                return redirect("med_health_receipt:home", organization_id)
    return render(
        request,
        "med_health_receipt/issue.html",
        {"organization_id": organization_id, "receipt": receipt, "form": form, "status_domain": RECEIPT_DOMAIN},
        status=status,
    )


@clinic_page()
@confirmation_step(_describe_action)
@require_POST
def receipt_action(request: HttpRequest, organization_id: UUID, receipt_id: UUID, action: str) -> HttpResponse:
    """Approve, register the issuance (with the number) or register the cancellation of one receipt, with CAS."""
    service = _service()
    try:
        with transaction.atomic():
            if action == "approve":
                service.approve(actor=request.user, receipt_id=receipt_id, expected_revision=_revision(request))
                messages.success(request, gettext("Recibo aprovado para a emissão."))
            elif action == "issue":
                service.register_issuance(
                    actor=request.user,
                    receipt_id=receipt_id,
                    protocol=request.POST.get("protocol", ""),
                    expected_revision=_revision(request),
                )
                messages.success(request, gettext("Emissão registrada."))
            elif action == "cancel":
                service.register_cancellation(
                    actor=request.user, receipt_id=receipt_id, expected_revision=_revision(request)
                )
                messages.success(request, gettext("Cancelamento registrado."))
            else:
                raise Http404
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Só o profissional do recibo ou quem altera um caixa faz esta ação."))
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    return redirect("med_health_receipt:home", organization_id)


@require_POST
@clinic_page()
def batch(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The Carnê-Leão Web batch file of the chosen professional and year (ADR 2), downloaded at once."""
    try:
        professional_id = UUID(request.POST.get("professional", ""))
        year = int(request.POST.get("year", ""))
    except ValueError:
        messages.error(request, gettext("Escolha o profissional e o ano."))
        return redirect("med_health_receipt:home", organization_id)
    try:
        with transaction.atomic():
            made = _service().export_batch(actor=request.user, professional_id=professional_id, year=year)
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Só o profissional ou quem altera um caixa gera o lote."))
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    else:
        response = HttpResponse(made.content.encode("utf-8"), content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{made.filename}"'
        response["Cache-Control"] = "no-store"
        return response
    return redirect("med_health_receipt:home", organization_id)


@clinic_page()
def batch_undo(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """ "Desfazer lote": the batches still without numbers; one not imported goes back to pending."""
    if request.method != "POST":
        service = _service()
        try:
            book = service.book(actor=request.user)
        except NotFound:
            raise Http404 from None
        names = {item.sysid: item.display_name for item in _professionals(request)}
        rows = [(row, names.get(row.professional_id, "")) for row in service.open_batches(actor=request.user)]
        context = {"organization_id": organization_id, "book": book, "rows": rows}
        return render(request, "med_health_receipt/batches.html", context)
    try:
        professional_id = UUID(request.POST.get("professional", ""))
    except ValueError:
        raise Http404 from None
    try:
        with transaction.atomic():
            count = _service().undo_batch(
                actor=request.user, professional_id=professional_id, batch_key=request.POST.get("batch_key", "")
            )
    except NotFound:
        raise Http404 from None
    except (Forbidden, InvalidInput):
        messages.error(request, gettext("Não foi possível desfazer o lote."))
    else:
        text = ngettext("%(count)d recibo voltou para a emissão.", "%(count)d recibos voltaram para a emissão.", count)
        messages.success(request, text % {"count": count})
    return redirect("med_health_receipt:home", organization_id)


# How long the check of a list stays open; after that the file is sent again.
RETURN_MAX_AGE = 60 * 60


def _return_salt(request: HttpRequest, organization_id: UUID) -> str:
    return f"med_health_receipt.return:{organization_id}:{request.user.pk}"


def _return_reasons() -> dict[str, str]:
    return {
        "no_receipt": gettext("Nenhum recibo à espera do número com estes dados."),
        "ambiguous": gettext("Mais de um recibo com estes dados. Registre o número no próprio recibo."),
        "no_number": gettext("A linha não tem o número do recibo, ou tem mais de um."),
        "repeated_number": gettext("O mesmo número aparece em mais de uma linha."),
    }


@clinic_page()
def batch_return(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """ "Importar resposta" (#266): read the list the Carnê-Leão Web gave back, show it, and register it at once.

    Between the check and the confirmation only the receipts' ids, revisions and numbers travel, signed.
    """
    if request.method not in ("GET", "POST"):
        return HttpResponse(status=405)
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        raise Http404 from None
    if not book.writable:
        raise Http404
    salt = _return_salt(request, organization_id)
    if request.method == "POST" and "entries" in request.POST:
        return _register_return(request, organization_id, salt)
    form = forms.ReturnForm(*((request.POST, request.FILES) if request.method == "POST" else ()))
    reading, entries = None, ""
    if request.method == "POST" and form.is_valid():
        try:
            reading = service.read_return(actor=request.user, data=form.cleaned_data["file"].read(MAX_BYTES + 1))
        except (NotFound, Forbidden):
            raise Http404 from None
        except InvalidInput as error:
            form.add_error("file", _errors(error))
        else:
            values = [(str(item.receipt.sysid), item.receipt.revision, item.protocol) for item in reading.matches]
            entries = signing.dumps(values, salt=salt, compress=True) if values else ""
    names = {item.sysid: item.display_name for item in _professionals(request)} if reading is not None else {}
    reasons = _return_reasons()
    return render(
        request,
        "med_health_receipt/batch_return.html",
        {
            "organization_id": organization_id,
            "form": form,
            "reading": reading,
            "rows": [(item, names.get(item.receipt.professional_id, "")) for item in reading.matches]
            if reading is not None
            else [],
            "problems": [(item.line, reasons[item.reason]) for item in reading.problems] if reading is not None else [],
            "entries": entries,
            "status_domain": RECEIPT_DOMAIN,
        },
        status=400 if form.errors else 200,
    )


def _register_return(request: HttpRequest, organization_id: UUID, salt: str) -> HttpResponse:
    """The confirmation of the check: every receipt of it gets its number, or none does."""
    try:
        values = signing.loads(request.POST["entries"], salt=salt, max_age=RETURN_MAX_AGE)
        with transaction.atomic():
            count = _service().register_return(
                actor=request.user,
                entries=tuple(ReturnEntry(UUID(key), number, revision) for key, revision, number in values),
            )
    except signing.BadSignature:
        messages.error(request, gettext("A conferência expirou. Envie o arquivo de novo."))
    except (NotFound, Forbidden):
        raise Http404 from None
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        text = gettext("Um dos recibos mudou depois da conferência. Envie o arquivo de novo.")
        messages.error(request, conflict_text(error) if error.code == "number_used" else text)
    else:
        text = ngettext(
            "%(count)d recibo com o número registrado.", "%(count)d recibos com o número registrado.", count
        )
        messages.success(request, text % {"count": count})
        return redirect(f"{reverse('med_health_receipt:home', args=(organization_id,))}?tab=issued")
    return redirect("med_health_receipt:batch_return", organization_id)


def _report_request(request: HttpRequest) -> tuple[UUID | None, int, int, list[Any]]:
    """The professional (``None`` for all of them) and the month of the report, today's when it is not a month."""
    today = timezone.localdate()
    professionals = _professionals(request)
    chosen = request.GET.get("professional", "")
    professional_id = next((item.sysid for item in professionals if str(item.sysid) == chosen), None)
    year_text, _dash, month_text = request.GET.get("month", "").partition("-")
    year, month = _number(year_text, default=0), _number(month_text, default=0)
    if not (2024 <= year <= 2100 and 1 <= month <= 12):
        year, month = today.year, today.month
    return professional_id, year, month, professionals


@require_GET
@clinic_page()
def report(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The month of every professional, or of one (#83, #231): issued, still to issue and still to cancel."""
    professional_id, year, month, professionals = _report_request(request)
    try:
        found = _service().month_summary(actor=request.user, year=year, month=month, professional_id=professional_id)
    except NotFound:
        raise Http404 from None
    names = {item.sysid: item.display_name for item in professionals}
    lines = [
        (names.get(line.professional_id, gettext("Profissional sem acesso")), line) for line in found.professionals
    ]
    lines.sort(key=lambda pair: pair[0].casefold())
    return render(
        request,
        "med_health_receipt/report.html",
        {
            "organization_id": organization_id,
            "section": "report",
            "report": found,
            "lines": lines,
            "professionals": professionals,
            "professional_id": professional_id,
            "month": f"{year:04d}-{month:02d}",
        },
    )


@require_GET
@clinic_page()
def report_csv(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The month as CSV, for the check against the Carnê-Leão; named after the month only."""
    professional_id, year, month, professionals = _report_request(request)
    service = _service()
    names = {item.sysid: item.display_name for item in professionals}
    try:
        summary = service.month_summary(actor=request.user, year=year, month=month, professional_id=professional_id)
        chosen = [professional_id] if professional_id else [line.professional_id for line in summary.professionals]
        rows = [
            row
            for item in chosen
            for row in service.monthly_report(actor=request.user, professional_id=item, year=year, month=month).receipts
        ]
    except NotFound:
        raise Http404 from None
    response = HttpResponse(receipts_csv(rows, names), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="receita-saude-{year:04d}-{month:02d}.csv"'
    response["Cache-Control"] = "no-store"
    return response


# ------------------------------------------------------------------------------------ setup and settings


def _setup_flow(request: HttpRequest) -> Any:
    return PatientService().setup_flow(actor=request.user, current="med_health_receipt.book")


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "Receita Saúde" of the clinic setup assistant: the book, shared with the groups chosen."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = _setup_flow(request)
    service = _service()
    if service.is_set_up(actor=request.user):
        return render(
            request,
            "med_health_receipt/setup.html",
            {"organization_id": organization_id, "setup_flow": flow, "done": True},
        )
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    access = AccessService()
    initial = []
    for profile in ("med_finance.finance", "med_patients.physician", "med_patients.health_professional"):
        group = access.profile_group(actor=request.user, profile_id=profile)
        if group is not None:
            initial.append(str(group.sysid))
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
                messages.success(request, gettext("Receita Saúde configurado."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(
        request,
        "med_health_receipt/setup.html",
        {"organization_id": organization_id, "setup_flow": flow, "form": form, "done": False},
        status=status,
    )


@require_GET
@clinic_page()
def settings(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Configuração › Financeiro e notas › Recibos de saúde: leads to the professionals' settings."""
    return redirect("med_health_receipt:settings_professionals", organization_id)


@require_GET
@clinic_page()
def settings_professionals(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The professionals and how each one's receipts are issued; "Configurar" opens each one's page."""
    try:
        configured = {row.professional_id: row for row in _service().issuer_settings(actor=request.user)}
    except NotFound:
        raise Http404 from None
    rows = []
    for item in _professionals(request):
        setting = configured.get(item.sysid)
        rows.append((item, setting, setting.mode if setting is not None and setting.enabled else "off"))
    return render(
        request,
        "med_health_receipt/settings_professionals.html",
        {"organization_id": organization_id, "rows": rows, "issuer_domain": ISSUER_DOMAIN},
    )


@clinic_page()
def settings_professional(request: HttpRequest, organization_id: UUID, professional_id: UUID) -> HttpResponse:
    """The issuance settings of one professional (#78): on, mode, start, description and occupation."""
    from applications.med_scheduling.service_api import SchedulingService

    service = _service()
    try:
        professional = SchedulingService().professional(actor=request.user, professional_id=professional_id)
        current = next(
            (row for row in service.issuer_settings(actor=request.user) if row.professional_id == professional_id), None
        )
    except NotFound:
        raise Http404 from None
    initial = (
        {
            "enabled": current.enabled,
            "mode": current.mode,
            "starts_on": current.starts_on,
            "default_description": current.default_description,
            "occupation": current.occupation,
            "registration": current.registration,
        }
        if current
        else {"starts_on": timezone.localdate(), "mode": IssuerSettings.Mode.REVIEW}
    )
    form = forms.IssuerForm(request.POST or None, initial=initial)
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            values = form.cleaned_data
            try:
                with transaction.atomic():
                    service.configure(
                        actor=request.user,
                        professional_id=professional_id,
                        enabled=values["enabled"],
                        mode=values["mode"],
                        starts_on=values["starts_on"],
                        default_description=values["default_description"],
                        occupation=values["occupation"],
                        registration=values["registration"],
                        expected_revision=current.revision if current else None,
                    )
            except NotFound:
                raise Http404 from None
            except Forbidden:
                form.add_error(
                    None, gettext("Só o próprio profissional ou quem altera um caixa muda esta configuração.")
                )
            except InvalidInput as error:
                for field, texts in error.errors.items():
                    form.add_error(field if field in form.fields else None, " ".join(str(text) for text in texts))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Configuração salva."))
                return redirect("med_health_receipt:settings_professionals", organization_id)
    return render(
        request,
        "med_health_receipt/settings_professional.html",
        {
            "organization_id": organization_id,
            "professional": professional,
            "form": form,
            "state": current.mode if current is not None and current.enabled else "off",
            "issuer_domain": ISSUER_DOMAIN,
        },
        status=status,
    )
