"""Pages of the online payments app: every read and write goes through OnlinePaymentsService and the other apps' services.

The link's form posts from the panel of the charge page and comes back to it. No personal data goes
to a URL: the routes carry the ``sysid`` of the charge or of the link.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_POST

from applications.med_patients.service_api import PatientService, clinic_page
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import forms
from .service_api import OnlinePaymentsService

APP_LABEL = "med_online_payments"
WEBHOOK_CODE = "mercadopago"


def _service() -> OnlinePaymentsService:
    return OnlinePaymentsService()


def conflict_text(error: Conflict) -> str:
    texts = {
        "stale_revision": gettext("O registro mudou desde que a página abriu. Atualize a página e tente de novo."),
        "already_set_up": gettext("O Pagamento online já foi configurado nesta organização."),
        "not_open": gettext("Só uma conta em aberto recebe link de pagamento."),
        "link_exists": gettext("A conta já tem um link aberto. Cancele-o antes de gerar outro."),
        "not_live": gettext("Este link não está aberto."),
        "ledger_rejected": gettext("O livro contábil recusou a conta online do caixa."),
        "decided": gettext("Esta linha já foi decidida."),
        "not_decided": gettext("Esta linha ainda está a conciliar."),
        "taken": gettext("Este lançamento do livro já tem par."),
        "not_on_terminal": gettext("Esta cobrança não está na maquininha."),
        "terminal_charge_exists": gettext("A conta já está na maquininha. Cancele a cobrança antes de enviar outra."),
    }
    return texts.get(error.code, gettext("A operação conflita com o estado atual."))


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("expected_revision", ""))
    except ValueError:
        return 0


def webhook_url(request: HttpRequest, organization_id: UUID, provider: str = WEBHOOK_CODE) -> str:
    """The address the clinic saves at its provider: the core's route of the provider's webhook."""
    return request.build_absolute_uri(f"/hooks/{organization_id}/{APP_LABEL}/{provider}/")


# ------------------------------------------------------------------------------------ setup


def _setup_flow(request: HttpRequest) -> Any:
    return PatientService().setup_flow(actor=request.user, current="med_online_payments.account")


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "Pagamento online" of the clinic setup assistant: the account, shared with the groups chosen."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = _setup_flow(request)
    service = _service()
    context: dict[str, Any] = {
        "organization_id": organization_id,
        "setup_flow": flow,
        "webhook_url": webhook_url(request, organization_id),
    }
    if service.is_set_up(actor=request.user):
        try:
            provider = service.account(actor=request.user).provider
        except NotFound:
            provider = WEBHOOK_CODE
        context["webhook_url"], context["provider"] = webhook_url(request, organization_id, provider), provider
        return render(request, "med_online_payments/setup.html", {**context, "done": True})
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    access = AccessService()
    initial = []
    for profile in ("med_patients.reception", "med_finance.finance"):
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
                        provider=form.cleaned_data["provider"],
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Pagamento online configurado."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(request, "med_online_payments/setup.html", {**context, "form": form, "done": False}, status=status)


# ------------------------------------------------------------------------------------ settings


@clinic_page()
def settings(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Configurações › Pagamento online: validity and installments, and how to connect Mercado Pago."""
    from applications.med_scheduling.service_api import SchedulingService

    service = _service()
    try:
        account = service.account(actor=request.user)
    except NotFound:
        raise Http404 from None
    prepaying = request.method == "POST" and request.POST.get("form") == "prepayment"
    choosing_terminals = request.method == "POST" and request.POST.get("form") == "terminals"
    dunning_post = request.method == "POST" and request.POST.get("form") == "dunning"
    dunning = forms.DunningForm(
        request.POST if dunning_post else None,
        initial={"days": ", ".join(str(value) for value in account.dunning_days)},
    )
    terminals = forms.TerminalsForm(
        request.POST if choosing_terminals else None,
        initial={"terminals": "\n".join(f"{item.id} {item.name}".strip() for item in account.terminals)},
    )
    schedules = SchedulingService().schedules(actor=request.user)
    prepayment = forms.PrepaymentForm(
        request.POST if prepaying else None,
        schedules=schedules,
        initial={
            "schedules": [str(value) for value in account.prepaid_schedules],
            "prepay_hours": account.prepay_hours,
        },
    )
    form = forms.AccountForm(
        None if prepaying or choosing_terminals or dunning_post else request.POST or None,
        initial={"link_hours": account.link_hours, "max_installments": account.max_installments},
    )
    status = 200
    if dunning_post:
        status = 400
        if dunning.is_valid():
            try:
                with transaction.atomic():
                    service.configure_dunning(
                        actor=request.user, days=dunning.cleaned_data["days"], expected_revision=_revision(request)
                    )
            except Forbidden:
                raise Http404 from None
            except InvalidInput as error:
                dunning.add_error(None, _errors(error))
            except Conflict as error:
                dunning.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Régua de cobrança atualizada."))
                return redirect("med_online_payments:settings", organization_id)
    elif choosing_terminals:
        from .service_api import TerminalInfo

        status = 400
        if terminals.is_valid():
            try:
                with transaction.atomic():
                    service.configure_terminals(
                        actor=request.user,
                        terminals=tuple(TerminalInfo(ident, name) for ident, name in terminals.parsed()),
                        expected_revision=_revision(request),
                    )
            except Forbidden:
                raise Http404 from None
            except InvalidInput as error:
                terminals.add_error(None, _errors(error))
            except Conflict as error:
                terminals.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Maquininhas atualizadas."))
                return redirect("med_online_payments:settings", organization_id)
    elif prepaying:
        status = 400
        if prepayment.is_valid():
            try:
                with transaction.atomic():
                    service.configure_prepayment(
                        actor=request.user,
                        schedule_ids=tuple(UUID(value) for value in prepayment.cleaned_data["schedules"]),
                        prepay_hours=prepayment.cleaned_data["prepay_hours"],
                        expected_revision=_revision(request),
                    )
            except Forbidden:
                raise Http404 from None
            except InvalidInput as error:
                prepayment.add_error(None, _errors(error))
            except Conflict as error:
                prepayment.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Pagamento antecipado atualizado."))
                return redirect("med_online_payments:settings", organization_id)
    elif request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.configure(
                        actor=request.user,
                        link_hours=form.cleaned_data["link_hours"],
                        max_installments=form.cleaned_data["max_installments"],
                        expected_revision=_revision(request),
                    )
            except Forbidden:
                raise Http404 from None
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Pagamento online atualizado."))
                return redirect("med_online_payments:settings", organization_id)
    return render(
        request,
        "med_online_payments/settings.html",
        {
            "organization_id": organization_id,
            "account": account,
            "form": form,
            "prepayment": prepayment,
            "terminals": terminals,
            "dunning": dunning,
            "schedule_names": {item.sysid: item.name for item in schedules},
            "webhook_url": webhook_url(request, organization_id, account.provider),
            "provider": account.provider,
        },
        status=status,
    )


# ------------------------------------------------------------------------------------ links


@require_POST
@clinic_page()
def link_create(request: HttpRequest, organization_id: UUID, charge_id: UUID) -> HttpResponse:
    """ "Gerar link" in the charge's panel: the balance, by the methods chosen; back to the charge."""
    form = forms.LinkForm(request.POST)
    if not form.is_valid():
        messages.error(request, gettext("Escolha a forma de pagamento do link."))
        return redirect("med_finance:charge", organization_id, charge_id)
    try:
        with transaction.atomic():
            _service().create_link(
                actor=request.user,
                charge_id=charge_id,
                methods=form.cleaned_data["methods"],
                idempotency_key=f"page-link-{charge_id}-{request.POST.get('nonce', '')[:40]}",
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    else:
        messages.success(request, gettext("Link pedido ao Mercado Pago. Ele aparece aqui em instantes."))
    return redirect("med_finance:charge", organization_id, charge_id)


@require_POST
@clinic_page()
def terminal_send(request: HttpRequest, organization_id: UUID, charge_id: UUID) -> HttpResponse:
    """ "Cobrar na maquininha" in the charge's panel (#115): the balance to the terminal chosen; back to the charge."""
    try:
        installments = int(request.POST.get("installments") or 1)
    except ValueError:
        installments = 0
    try:
        with transaction.atomic():
            _service().charge_on_terminal(
                actor=request.user,
                charge_id=charge_id,
                terminal_id=request.POST.get("terminal_id", "")[:64],
                card_type=request.POST.get("card_type", "any")[:12],
                installments=installments,
                idempotency_key=f"page-terminal-{charge_id}-{request.POST.get('nonce', '')[:40]}",
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    else:
        messages.success(request, gettext("Cobrança enviada à maquininha. O paciente paga no aparelho."))
    return redirect("med_finance:charge", organization_id, charge_id)


@require_POST
@clinic_page()
def terminal_cancel(request: HttpRequest, organization_id: UUID, terminal_charge_id: UUID) -> HttpResponse:
    try:
        with transaction.atomic():
            row = _service().cancel_terminal_charge(
                actor=request.user, terminal_charge_id=terminal_charge_id, expected_revision=_revision(request)
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except Conflict as error:
        messages.error(request, conflict_text(error))
        try:
            return redirect("med_finance:charge", organization_id, UUID(request.POST.get("charge_id", "")))
        except ValueError:
            raise Http404 from None
    messages.success(
        request,
        gettext("Cobrança cancelada.")
        if row.status == "cancelled"
        else gettext("Cancelamento pedido à maquininha. Ele aparece aqui em instantes."),
    )
    return redirect("med_finance:charge", organization_id, row.charge_id)


@require_POST
@clinic_page()
def link_cancel(request: HttpRequest, organization_id: UUID, link_id: UUID) -> HttpResponse:
    try:
        with transaction.atomic():
            link = _service().cancel_link(actor=request.user, link_id=link_id, expected_revision=_revision(request))
    except (NotFound, Forbidden):
        raise Http404 from None
    except Conflict as error:
        messages.error(request, conflict_text(error))
        charge = request.POST.get("charge_id", "")
        try:
            return redirect("med_finance:charge", organization_id, UUID(charge))
        except ValueError:
            raise Http404 from None
    messages.success(request, gettext("Link cancelado. Um pagamento que ainda chegue por ele é registrado."))
    return redirect("med_finance:charge", organization_id, link.charge_id)


# --------------------------------------------------------------------------- reconciliation


def _ledger_choice(request: HttpRequest, choices: Any) -> Any:
    wanted = request.GET.get("conta") or request.POST.get("conta") or ""
    return next((item for item in choices if str(item.sysid) == wanted), choices[0] if choices else None)


@clinic_page()
def reconciliation(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Gestão › Conciliação bancária (#116): import the OFX of a ledger account and confirm the pairs suggested."""
    from .integration import BANK_LINE_STATUS

    if request.method not in ("GET", "POST"):
        return HttpResponse(status=405)
    service = _service()
    try:
        account = service.account(actor=request.user)
        choices = service.reconciliation_accounts(actor=request.user)
    except NotFound:
        raise Http404 from None
    choice = _ledger_choice(request, choices)
    form = forms.StatementForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and choice is not None and form.is_valid():
        upload = form.cleaned_data["file"]
        data = upload.read(2 * 1024 * 1024 + 1)
        try:
            with transaction.atomic():
                imported = service.import_statement(actor=request.user, ledger_account_id=choice.sysid, data=data)
        except (NotFound, Forbidden):
            raise Http404 from None
        except InvalidInput as error:
            form.add_error("file", _errors(error))
        else:
            if imported.again:
                messages.info(request, gettext("Este arquivo já foi importado: nada mudou."))
            else:
                messages.success(
                    request,
                    gettext("Extrato importado: %(new)s lançamentos novos, %(repeated)s já estavam aqui.")
                    % {"new": imported.new_lines, "repeated": imported.repeated_lines},
                )
            return redirect(f"{request.path}?conta={choice.sysid}")
    lines: tuple[Any, ...] = ()
    decided: tuple[Any, ...] = ()
    if choice is not None:
        lines = service.open_bank_lines(actor=request.user, ledger_account_id=choice.sysid)
        decided = service.decided_bank_lines(actor=request.user, ledger_account_id=choice.sysid)
    context = {
        "organization_id": organization_id,
        "account": account,
        "choices": choices,
        "choice": choice,
        "form": form,
        "lines": lines,
        "decided": decided,
        "status_domain": BANK_LINE_STATUS,
    }
    return render(request, "med_online_payments/reconciliation.html", context, status=400 if form.errors else 200)


@require_POST
@clinic_page()
def bank_line_decide(request: HttpRequest, organization_id: UUID, line_id: UUID) -> HttpResponse:
    """Confirm the pair of a bank line, set it aside, or reopen it; back to the page of its ledger account."""
    service = _service()
    action = request.POST.get("action", "")
    revision = _revision(request)
    try:
        with transaction.atomic():
            if action == "confirm":
                try:
                    ledger_line_id = UUID(request.POST.get("ledger_line_id", ""))
                except ValueError:
                    raise InvalidInput({"ledger_line_id": [gettext("Escolha um dos lançamentos sugeridos.")]}) from None
                service.confirm_bank_pair(
                    actor=request.user, line_id=line_id, ledger_line_id=ledger_line_id, expected_revision=revision
                )
                messages.success(request, gettext("Par confirmado."))
            elif action == "aside":
                service.set_bank_line_aside(actor=request.user, line_id=line_id, expected_revision=revision)
                messages.success(request, gettext("Lançamento marcado sem par no livro."))
            elif action == "reopen":
                service.reopen_bank_line(actor=request.user, line_id=line_id, expected_revision=revision)
                messages.success(request, gettext("Lançamento de volta à conciliação."))
            else:
                return HttpResponse(status=400)
    except (NotFound, Forbidden):
        raise Http404 from None
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    url = reverse("med_online_payments:reconciliation", args=(organization_id,))
    try:
        url += f"?conta={UUID(request.POST.get('conta', ''))}"
    except ValueError:
        pass
    return redirect(url)
