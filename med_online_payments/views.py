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
    }
    return texts.get(error.code, gettext("A operação conflita com o estado atual."))


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("expected_revision", ""))
    except ValueError:
        return 0


def webhook_url(request: HttpRequest, organization_id: UUID) -> str:
    """The address the clinic saves in its Mercado Pago application: the core's route of the app's webhook."""
    return request.build_absolute_uri(f"/hooks/{organization_id}/{APP_LABEL}/{WEBHOOK_CODE}/")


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
        None if prepaying else request.POST or None,
        initial={"link_hours": account.link_hours, "max_installments": account.max_installments},
    )
    status = 200
    if prepaying:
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
            "schedule_names": {item.sysid: item.name for item in schedules},
            "webhook_url": webhook_url(request, organization_id),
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
