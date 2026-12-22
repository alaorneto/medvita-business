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
from django.utils.translation import gettext, ngettext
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
    return _number(request.POST.get("expected_revision", ""))


def _number(value: str, *, default: int = 0) -> int:
    try:
        return int(value)
    except ValueError:
        return default


def webhook_url(request: HttpRequest, organization_id: UUID, provider: str = WEBHOOK_CODE) -> str:
    """The address the clinic saves at its provider: the core's route of the provider's webhook."""
    return request.build_absolute_uri(f"/hooks/{organization_id}/{APP_LABEL}/{provider}/")


def _keys_url(request: HttpRequest, organization_id: UUID) -> str:
    """The core's page where the app's keys are written, for who administers the organization's apps."""
    from skeleton.service_api.access import AccessService

    if "apps.manage" not in AccessService().capabilities(actor=request.user):
        return ""
    return reverse("application-admin", args=(organization_id, APP_LABEL))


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
        context["keys_url"] = _keys_url(request, organization_id)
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
                messages.success(request, gettext("Pagamento online ligado. Faltam os três passos no provedor."))
                return redirect("med_online_payments:setup", organization_id)
    return render(request, "med_online_payments/setup.html", {**context, "form": form, "done": False}, status=status)


# ------------------------------------------------------------------------------------ settings


MAX_TERMINALS = 20


def _terminal_rows(request: HttpRequest, account: Any) -> list[Any]:
    """The rows of the terminals' table: the stored ones, or the posted ones with one more or one less."""
    if request.method != "POST":
        return [
            forms.TerminalForm(prefix=f"terminal-{index}", initial={"name": item.name, "code": item.id})
            for index, item in enumerate(account.terminals)
        ]
    count = min(_number(request.POST.get("terminals", "")), MAX_TERMINALS)
    values = [
        (request.POST.get(f"terminal-{index}-name", ""), request.POST.get(f"terminal-{index}-code", ""))
        for index in range(count)
    ]
    action = request.POST.get("action", "")
    if action == "add_terminal":
        values.append(("", ""))
    elif action.startswith("remove_terminal-"):
        removed = _number(action.partition("-")[2], default=-1)
        values = [item for index, item in enumerate(values) if index != removed]
    return [
        forms.TerminalForm({f"terminal-{index}-name": name, f"terminal-{index}-code": code}, prefix=f"terminal-{index}")
        for index, (name, code) in enumerate(values[:MAX_TERMINALS])
    ]


def _save_settings(request: HttpRequest, account: Any, form: Any, terminals: tuple[Any, ...]) -> None:
    """Only the parts that changed, in one transaction, each after the revision the last one left."""
    service, values = _service(), form.cleaned_data
    revision = _revision(request)
    if (values["link_hours"], values["max_installments"]) != (account.link_hours, account.max_installments):
        revision = service.configure(
            actor=request.user,
            link_hours=values["link_hours"],
            max_installments=values["max_installments"],
            expected_revision=revision,
        ).revision
    offered = {UUID(value) for value, _label in form.fields["schedules"].choices}
    # A schedule the person does not see, or no longer active, keeps what it had.
    chosen = {UUID(value) for value in values["schedules"]} | (set(account.prepaid_schedules) - offered)
    if (chosen, values["prepay_hours"]) != (set(account.prepaid_schedules), account.prepay_hours):
        revision = service.configure_prepayment(
            actor=request.user,
            schedule_ids=tuple(chosen),
            prepay_hours=values["prepay_hours"],
            expected_revision=revision,
        ).revision
    if form.dunning_days() != account.dunning_days:
        revision = service.configure_dunning(
            actor=request.user, days=form.dunning_days(), expected_revision=revision
        ).revision
    if terminals != account.terminals:
        service.configure_terminals(actor=request.user, terminals=terminals, expected_revision=revision)


@clinic_page()
def settings(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The screen of the settings menu: leads to the page, which who only reads the account also opens."""
    return redirect("med_online_payments:settings_account", organization_id)


@clinic_page()
def settings_account(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Configuração › Financeiro e notas › Pagamento online: the state of the provider's account and one form (#231).

    Before the first answer of the provider, the three steps to connect it come first; after it, they
    go away. Who only reads the account sees the values and who can change them.
    """
    from applications.med_scheduling.service_api import SchedulingService
    from skeleton.service_api.organizations import OrganizationService

    from .integration import CONNECTION_STATUS
    from .service_api import TerminalInfo

    service = _service()
    try:
        account = service.account(actor=request.user)
        connection = service.connection(actor=request.user)
    except NotFound:
        raise Http404 from None
    if request.method == "POST" and not account.writable:
        raise Http404
    schedules = SchedulingService().schedules(actor=request.user)
    terminals = _terminal_rows(request, account)
    # "Acrescentar" and "Remover" of a terminal only draw the form again: nothing is saved.
    redrawing = request.method == "POST" and request.POST.get("action", "save") != "save"
    initial = {
        "link_hours": account.link_hours,
        "max_installments": account.max_installments,
        "schedules": [str(value) for value in account.prepaid_schedules],
        "prepay_hours": account.prepay_hours,
        **{f"dunning_{step}": value for step, value in enumerate(account.dunning_days, start=1)},
    }
    form = forms.SettingsForm(request.POST or None, schedules=schedules, initial=initial)
    status = 200
    if request.method == "POST" and not redrawing:
        status = 400
        if all([form.is_valid(), *(row.is_valid() for row in terminals)]):
            given = tuple(
                TerminalInfo(row.cleaned_data["code"].strip(), row.cleaned_data["name"].strip()) for row in terminals
            )
            try:
                with transaction.atomic():
                    _save_settings(request, account, form, tuple(item for item in given if item.id or item.name))
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                for field, texts in error.errors.items():
                    target = {"days": "dunning_1", "schedule_ids": "schedules"}.get(field, field)
                    form.add_error(target if target in form.fields else None, " ".join(str(text) for text in texts))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Configuração do pagamento online salva."))
                return redirect("med_online_payments:settings_account", organization_id)
    names = {item.sysid: item.name for item in schedules}
    return render(
        request,
        "med_online_payments/settings.html",
        {
            "organization_id": organization_id,
            "account": account,
            "connection": connection,
            "connection_domain": CONNECTION_STATUS,
            "form": form,
            "terminals": terminals,
            "terminals_full": len(terminals) >= MAX_TERMINALS,
            "revision": _revision(request) if request.method == "POST" else account.revision,
            "prepaid_names": [names[value] for value in account.prepaid_schedules if value in names],
            "administrators": ()
            if account.writable
            else OrganizationService().administrators(actor=request.user, limit=3),
            "webhook_url": webhook_url(request, organization_id, account.provider),
            "keys_url": _keys_url(request, organization_id),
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
    """Financeiro › Conciliação (#116, #231): import the OFX of a ledger account and confirm the pairs suggested."""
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
    # Posted with the form even when no file was chosen, so the page says what is missing.
    form = forms.StatementForm(*((request.POST, request.FILES) if request.method == "POST" else ()))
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
                    ngettext(
                        "Extrato importado: %(count)d lançamento novo, %(repeated)d já estavam aqui.",
                        "Extrato importado: %(count)d lançamentos novos, %(repeated)d já estavam aqui.",
                        imported.new_lines,
                    )
                    % {"count": imported.new_lines, "repeated": imported.repeated_lines},
                )
            return redirect(f"{request.path}?conta={choice.sysid}")
    lines: tuple[Any, ...] = ()
    decided: tuple[Any, ...] = ()
    imported_until = None
    if choice is not None:
        imported_until = service.imported_until(actor=request.user, ledger_account_id=choice.sysid)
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
        "imported_until": imported_until,
        "importing": bool(form.errors) or "importar" in request.GET,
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
                messages.success(request, gettext("Lançamento de volta em A conciliar."))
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
