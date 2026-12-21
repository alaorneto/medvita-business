"""Pages of the Convênios app: every read and write goes through InsuranceService and the other apps' services."""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_POST

from applications.med_patients.service_api import PatientService, clinic_page
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import forms
from .integration import GUIDE_DOMAIN, OPERATOR_DOMAIN
from .service_api import InsuranceService, OperatorInput

# Why a guide waits, as the person who bills reads it.
REASON_TEXTS = {
    "no_coverage": gettext_lazy("A consulta não foi marcada por uma carteirinha do paciente."),
    "card_expired": gettext_lazy("A carteirinha estava vencida no dia da consulta."),
    "card_number_too_long": gettext_lazy("O número da carteirinha passa de 20 caracteres, o limite da guia TISS."),
    "no_operator": gettext_lazy("A operadora da carteirinha não está cadastrada (registro ANS)."),
    "no_procedure": gettext_lazy("O código de faturamento do tipo de consulta não está na tabela TUSS."),
    "procedure_out_of_force": gettext_lazy("O código TUSS não estava em vigor no dia da consulta."),
    "no_price": gettext_lazy("O procedimento não tem preço na tabela da operadora."),
    "finance_refused": gettext_lazy("O Financeiro recusou a conta: confira o caixa padrão."),
}
STATUS_TABS = (
    ("pending", gettext_lazy("A conferir")),
    ("issued", gettext_lazy("Emitidas")),
    ("discarded", gettext_lazy("Descartadas")),
)


def _service() -> InsuranceService:
    return InsuranceService()


def conflict_text(error: Conflict) -> str:
    texts = {
        "stale_revision": gettext("O registro mudou desde que a página abriu. Atualize a página e tente de novo."),
        "already_set_up": gettext("Os convênios já foram configurados nesta organização."),
        "already_priced": gettext("O procedimento já está na tabela."),
        "not_pending": gettext("A guia não está mais a conferir."),
    }
    return texts.get(error.code) or str(error.detail)


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("expected_revision", ""))
    except ValueError:
        return 0


def _fail(request: HttpRequest, error: Exception) -> None:
    if isinstance(error, InvalidInput):
        messages.error(request, _errors(error))
    elif isinstance(error, Conflict):
        messages.error(request, conflict_text(error))
    else:
        messages.error(request, gettext("Você só consulta os convênios."))


def _empty(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    return render(request, "med_insurance/empty.html", {"organization_id": organization_id})


def reason_text(code: str) -> str:
    if code.startswith("finance:"):
        return gettext("O Financeiro recusou a conta (%(code)s).") % {"code": code.split(":", 1)[1]}
    return str(REASON_TEXTS.get(code, ""))


# ------------------------------------------------------------------------------------ guides


@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Convênios: the guides of the visits paid by a health plan, by situation, and the button that issues them."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        return _empty(request, organization_id)
    tab = request.GET.get("tab", "pending")
    if tab not in dict(STATUS_TABS):
        tab = "pending"
    guides = service.guides(actor=request.user, status=tab)
    patients = {
        item.sysid: item
        for item in PatientService().summaries(
            actor=request.user, patient_ids=tuple(dict.fromkeys(row.patient_id for row in guides))
        )
    }
    rows = [(row, patients.get(row.patient_id), reason_text(row.reason)) for row in guides]
    return render(
        request,
        "med_insurance/home.html",
        {
            "organization_id": organization_id,
            "section": "guides",
            "book": book,
            "rows": rows,
            "tab": tab,
            "tabs": STATUS_TABS,
            "pending": service.pending_count(actor=request.user),
            "guide_domain": GUIDE_DOMAIN,
            "tuss_size": service.tuss_size(actor=request.user),
        },
    )


@require_POST
@clinic_page()
def issue(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Issue the pending guides: each one gets its number and its charge, or stays with its reason."""
    try:
        with transaction.atomic():
            result = _service().issue_guides(actor=request.user)
    except NotFound:
        raise Http404 from None
    except (InvalidInput, Forbidden) as error:
        _fail(request, error)
        return redirect("med_insurance:home", organization_id)
    if result.issued:
        messages.success(
            request,
            gettext("%(n)s guia(s) emitida(s); as contas estão no Financeiro.") % {"n": result.issued},
        )
    if result.waiting:
        messages.warning(request, gettext("%(n)s guia(s) ainda a conferir: veja o motivo.") % {"n": result.waiting})
    if result.unreadable:
        messages.warning(
            request,
            gettext("%(n)s guia(s) de consulta ou paciente que você não lê ficaram para quem lê.")
            % {"n": result.unreadable},
        )
    if not (result.issued or result.waiting or result.unreadable):
        messages.info(request, gettext("Nenhuma guia a conferir."))
    return redirect("med_insurance:home", organization_id)


@require_POST
@clinic_page()
def discard(request: HttpRequest, organization_id: UUID, guide_id: UUID) -> HttpResponse:
    try:
        with transaction.atomic():
            _service().discard_guide(actor=request.user, guide_id=guide_id, expected_revision=_revision(request))
    except NotFound:
        raise Http404 from None
    except (InvalidInput, Conflict, Forbidden) as error:
        _fail(request, error)
    else:
        messages.success(request, gettext("Guia descartada."))
    return redirect("med_insurance:home", organization_id)


# ------------------------------------------------------------------------------------ operators


def _operator_input(data: dict[str, Any]) -> OperatorInput:
    return OperatorInput(
        ans_code=data["ans_code"], name=data["name"], cnpj=data["cnpj"], payment_days=data["payment_days"]
    )


@clinic_page()
def operators(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The operators the clinic bills, and the form of a new one."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        return _empty(request, organization_id)
    form = forms.OperatorForm(request.POST or None)
    status = 200
    if request.method == "POST":
        if not book.writable:
            raise Http404
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    made = service.add_operator(
                        actor=request.user,
                        data=_operator_input(form.cleaned_data),
                        idempotency_key=request.POST.get("idempotency_key", "")[:190] or "page",
                    )
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            except Forbidden:
                raise Http404 from None
            else:
                messages.success(request, gettext("%(name)s cadastrada.") % {"name": made.name})
                return redirect("med_insurance:operator", organization_id, made.sysid)
    return render(
        request,
        "med_insurance/operators.html",
        {
            "organization_id": organization_id,
            "section": "operators",
            "book": book,
            "operators": service.operators(actor=request.user),
            "form": form,
            "idempotency_key": request.POST.get("idempotency_key") or uuid.uuid4().hex,
            "operator_domain": OPERATOR_DOMAIN,
        },
        status=status,
    )


@clinic_page()
def operator(request: HttpRequest, organization_id: UUID, operator_id: UUID) -> HttpResponse:
    """An operator: its data, its price tables and the form of a new table."""
    service = _service()
    try:
        book = service.book(actor=request.user)
        found = service.operator(actor=request.user, operator_id=operator_id)
    except NotFound:
        raise Http404 from None
    back = redirect("med_insurance:operator", organization_id, operator_id)
    initial = {
        "name": found.name,
        "ans_code": found.ans_code,
        "cnpj": found.cnpj,
        "payment_days": found.payment_days,
        "is_active": found.is_active,
    }
    edit = forms.OperatorEditForm(initial=initial)
    table_form = forms.TableForm()
    status = 200
    if request.method == "POST":
        if not book.writable:
            raise Http404
        action = request.POST.get("action", "")
        status = 400
        try:
            with transaction.atomic():
                if action == "update":
                    edit = forms.OperatorEditForm(request.POST)
                    if edit.is_valid():
                        service.update_operator(
                            actor=request.user,
                            operator_id=operator_id,
                            data=_operator_input(edit.cleaned_data),
                            is_active=edit.cleaned_data["is_active"],
                            expected_revision=_revision(request),
                        )
                        messages.success(request, gettext("Operadora salva."))
                        return back
                elif action == "table":
                    table_form = forms.TableForm(request.POST)
                    if table_form.is_valid():
                        made = service.add_price_table(
                            actor=request.user,
                            operator_id=operator_id,
                            name=table_form.cleaned_data["name"],
                            plan_name=table_form.cleaned_data["plan_name"],
                            idempotency_key=request.POST.get("idempotency_key", "")[:190] or "page",
                        )
                        messages.success(request, gettext("Tabela %(name)s criada.") % {"name": made.name})
                        return redirect("med_insurance:table", organization_id, made.sysid)
                else:
                    raise Http404
        except (InvalidInput, Conflict, Forbidden) as error:
            _fail(request, error)
            return back
    return render(
        request,
        "med_insurance/operator.html",
        {
            "organization_id": organization_id,
            "section": "operators",
            "book": book,
            "operator": found,
            "tables": service.price_tables(actor=request.user, operator_id=operator_id),
            "edit_form": edit,
            "table_form": table_form,
            "idempotency_key": uuid.uuid4().hex,
            "operator_domain": OPERATOR_DOMAIN,
        },
        status=status,
    )


@clinic_page()
def table(request: HttpRequest, organization_id: UUID, table_id: UUID) -> HttpResponse:
    """A price table: the TUSS procedures and their values, and the forms to add, change or remove one."""
    service = _service()
    try:
        book = service.book(actor=request.user)
        detail = service.price_table(actor=request.user, table_id=table_id)
        owner = service.operator(actor=request.user, operator_id=detail.table.operator_id)
    except NotFound:
        raise Http404 from None
    back = redirect("med_insurance:table", organization_id, table_id)
    price_form = forms.PriceForm()
    if request.method == "POST":
        if not book.writable:
            raise Http404
        action = request.POST.get("action", "")
        try:
            with transaction.atomic():
                if action == "add":
                    price_form = forms.PriceForm(request.POST)
                    if not price_form.is_valid():
                        messages.error(request, gettext("Confira o código TUSS e o valor."))
                        return back
                    made = service.add_price(
                        actor=request.user,
                        table_id=table_id,
                        code=price_form.cleaned_data["code"],
                        amount=price_form.cleaned_data["amount"],
                        idempotency_key=request.POST.get("idempotency_key", "")[:190] or "page",
                    )
                    messages.success(request, gettext("%(code)s incluído na tabela.") % {"code": made.code})
                elif action == "update":
                    amount = forms.AmountForm(request.POST)
                    if not amount.is_valid():
                        messages.error(request, gettext("Use um valor como 1.234,56."))
                        return back
                    service.update_price(
                        actor=request.user,
                        item_id=UUID(request.POST.get("item_id", "")),
                        amount=amount.cleaned_data["amount"],
                        expected_revision=_revision(request),
                    )
                    messages.success(request, gettext("Valor salvo."))
                elif action == "remove":
                    service.remove_price(
                        actor=request.user,
                        item_id=UUID(request.POST.get("item_id", "")),
                        expected_revision=_revision(request),
                    )
                    messages.success(request, gettext("Procedimento retirado da tabela."))
                elif action == "active":
                    service.set_price_table_active(
                        actor=request.user,
                        table_id=table_id,
                        active=request.POST.get("active") == "1",
                        expected_revision=_revision(request),
                    )
                    messages.success(request, gettext("Tabela salva."))
                else:
                    raise Http404
        except (ValueError, NotFound):
            raise Http404 from None
        except (InvalidInput, Conflict, Forbidden) as error:
            _fail(request, error)
        return back
    return render(
        request,
        "med_insurance/table.html",
        {
            "organization_id": organization_id,
            "section": "operators",
            "book": book,
            "detail": detail,
            "operator": owner,
            "price_form": price_form,
            "idempotency_key": uuid.uuid4().hex,
            "tuss_size": service.tuss_size(actor=request.user),
        },
    )


# ------------------------------------------------------------------------------------ setup


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "Convênios" of the clinic setup assistant: the book, given to the finance and read by the reception."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = PatientService().setup_flow(actor=request.user, current="med_insurance.book")
    service = _service()
    if service.is_set_up(actor=request.user):
        return render(
            request, "med_insurance/setup.html", {"organization_id": organization_id, "setup_flow": flow, "done": True}
        )
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    access = AccessService()
    initial: dict[str, list[str]] = {"writer_groups": [], "reader_groups": []}
    for profile, field_name in (("med_finance.finance", "writer_groups"), ("med_patients.reception", "reader_groups")):
        group = access.profile_group(actor=request.user, profile_id=profile)
        if group is not None:
            initial[field_name].append(str(group.sysid))
    form = forms.SetupForm(request.POST or None, groups=groups, initial=initial)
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
                messages.success(request, gettext("Convênios configurados."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(
        request,
        "med_insurance/setup.html",
        {"organization_id": organization_id, "setup_flow": flow, "form": form, "done": False},
        status=status,
    )
