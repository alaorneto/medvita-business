"""Pages of the Pacotes app: every read and write goes through PackagesService and the other apps' services."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_POST

from applications.med_patients.service_api import PatientService, clinic_page, clinic_today
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import forms
from .integration import MEMBERSHIP_DOMAIN, PACKAGE_DOMAIN, QUOTE_DOMAIN, TAB_CODE
from .models import Product
from .service_api import PackagesService, ProductInput, QuoteItemInput


def _service() -> PackagesService:
    return PackagesService()


def conflict_text(error: Conflict) -> str:
    texts = {
        "stale_revision": gettext("O registro mudou desde que a página abriu. Atualize a página e tente de novo."),
        "already_set_up": gettext("Os pacotes já foram configurados nesta organização."),
        "already_member": gettext("O paciente já está neste plano."),
        "already_cancelled": gettext("Já está cancelado."),
        "expired": gettext("O orçamento venceu: faça um novo."),
        "not_open": gettext("O orçamento não está em aberto."),
        "appointment_charged": gettext("A consulta já tem uma conta."),
    }
    return texts.get(error.code, gettext("A operação conflita com o estado atual."))


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("expected_revision", ""))
    except ValueError:
        return 0


def _kinds(request: HttpRequest) -> list[Any]:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        return list(SchedulingService().appointment_types(actor=request.user))
    except (NotFound, Forbidden):
        return []


def _tabs(request: HttpRequest, organization_id: UUID, patient_id: UUID) -> list[dict[str, Any]]:
    from django.urls import NoReverseMatch, reverse

    navigation = []
    for tab in PatientService().page_tabs(actor=request.user, patient_id=patient_id):
        try:
            url = reverse(tab.url_name, args=(organization_id, patient_id))
        except NoReverseMatch:
            continue
        navigation.append({"label": tab.label, "icon": tab.icon, "url": url, "current": tab.code == TAB_CODE})
    return navigation


def _fail(request: HttpRequest, error: Exception) -> None:
    if isinstance(error, InvalidInput):
        messages.error(request, _errors(error))
    elif isinstance(error, Conflict):
        messages.error(request, conflict_text(error))
    else:
        messages.error(request, gettext("Você só consulta os pacotes."))


# ------------------------------------------------------------------------------------ products


@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Pacotes: the packages and plans the clinic sells, and the open quotes."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        return render(request, "med_packages/empty.html", {"organization_id": organization_id})
    kinds = _kinds(request)
    if request.method == "POST":
        if not book.writable:
            raise Http404
        form = forms.ProductForm(request.POST, kinds=kinds)
        if not form.is_valid():
            messages.error(request, gettext("Confira os campos do produto."))
            return redirect("med_packages:home", organization_id)
        data = form.cleaned_data
        try:
            with transaction.atomic():
                made = service.add_product(
                    actor=request.user,
                    data=ProductInput(
                        kind=data["kind"],
                        name=data["name"],
                        code=data["code"],
                        amount=data["amount"] or 0,
                        sessions=data["sessions"] or 0,
                        validity_days=data["validity_days"] or 0,
                        appointment_type_id=UUID(data["appointment_type"]) if data["appointment_type"] else None,
                        interval_months=data["interval_months"] or 0,
                    ),
                    idempotency_key=request.POST.get("idempotency_key", "")[:190] or "page",
                )
        except (InvalidInput, Conflict, Forbidden) as error:
            _fail(request, error)
        else:
            messages.success(request, gettext("%(name)s cadastrado.") % {"name": made.name})
        return redirect("med_packages:home", organization_id)
    return render(
        request,
        "med_packages/home.html",
        {
            "organization_id": organization_id,
            "book": book,
            "packages": service.products(actor=request.user, kind=Product.Kind.PACKAGE),
            "plans": service.products(actor=request.user, kind=Product.Kind.PLAN),
            "quotes": [item for item in service.quotes(actor=request.user) if item.state == "open"],
            "kind_names": {item.sysid: item.name for item in kinds},
            "form": forms.ProductForm(kinds=kinds),
            "idempotency_key": uuid.uuid4().hex,
            "quote_domain": QUOTE_DOMAIN,
        },
    )


@require_POST
@clinic_page()
def toggle_product(request: HttpRequest, organization_id: UUID, product_id: UUID) -> HttpResponse:
    try:
        with transaction.atomic():
            _service().set_product_active(
                actor=request.user,
                product_id=product_id,
                active=request.POST.get("active") == "1",
                expected_revision=_revision(request),
            )
    except NotFound:
        raise Http404 from None
    except (Conflict, Forbidden) as error:
        _fail(request, error)
    return redirect("med_packages:home", organization_id)


# ------------------------------------------------------------------------------------ the patient's tab


@clinic_page()
def patient(request: HttpRequest, organization_id: UUID, patient_id: UUID) -> HttpResponse:
    """The "Pacotes" tab of the patient page: packages and sessions left, plans and quotes (#64)."""
    service = _service()
    try:
        summary = service.patient_summary(actor=request.user, patient_id=patient_id)
        book = service.book(actor=request.user)
        header = PatientService().header(actor=request.user, patient_id=patient_id)
    except (NotFound, Forbidden):
        raise Http404 from None
    back = redirect("med_packages:patient", organization_id, patient_id)
    if request.method == "POST":
        if not book.writable:
            raise Http404
        action = request.POST.get("action", "")
        key = request.POST.get("idempotency_key", "")[:180] or "page"
        try:
            with transaction.atomic():
                if action == "sell":
                    service.sell_package(
                        actor=request.user,
                        patient_id=patient_id,
                        product_id=UUID(request.POST.get("product", "")),
                        idempotency_key=f"sell-{key}",
                    )
                    messages.success(request, gettext("Pacote vendido; a conta está no caixa."))
                elif action == "join":
                    form = forms.JoinForm(request.POST, products=service.products(actor=request.user, kind="plan"))
                    if not form.is_valid():
                        messages.error(request, gettext("Escolha o plano e o início."))
                        return back
                    service.join_plan(
                        actor=request.user,
                        patient_id=patient_id,
                        product_id=UUID(form.cleaned_data["product"]),
                        starts_on=form.cleaned_data["starts_on"],
                        idempotency_key=f"join-{key}",
                    )
                    messages.success(
                        request, gettext("Adesão registrada; a conta de cada ciclo sai no dia em que ele começa.")
                    )
                elif action == "cancel_package":
                    service.cancel_package(
                        actor=request.user,
                        package_id=UUID(request.POST.get("package_id", "")),
                        expected_revision=_revision(request),
                    )
                    messages.success(request, gettext("Pacote cancelado."))
                elif action == "cancel_membership":
                    service.cancel_membership(
                        actor=request.user,
                        membership_id=UUID(request.POST.get("membership_id", "")),
                        expected_revision=_revision(request),
                    )
                    messages.success(request, gettext("Plano cancelado: os próximos ciclos não geram conta."))
                else:
                    raise Http404
        except (ValueError, NotFound):
            raise Http404 from None
        except (InvalidInput, Conflict, Forbidden) as error:
            _fail(request, error)
        return back
    products = service.products(actor=request.user, active_only=True)
    return render(
        request,
        "med_packages/patient.html",
        {
            "organization_id": organization_id,
            "patient": header,
            "patient_header": header,
            "tabs": _tabs(request, organization_id, patient_id),
            "summary": summary,
            "book": book,
            "sell_form": forms.SellForm(products=[item for item in products if item.kind == "package"]),
            "join_form": forms.JoinForm(
                products=[item for item in products if item.kind == "plan"],
                initial={"starts_on": clinic_today(actor=request.user)},
            ),
            "has_packages": any(item.kind == "package" for item in products),
            "has_plans": any(item.kind == "plan" for item in products),
            "idempotency_key": uuid.uuid4().hex,
            "package_domain": PACKAGE_DOMAIN,
            "membership_domain": MEMBERSHIP_DOMAIN,
            "quote_domain": QUOTE_DOMAIN,
        },
    )


# ------------------------------------------------------------------------------------ quotes


def _prices(request: HttpRequest) -> list[Any]:
    from applications.med_finance.service_api import FinanceService

    try:
        return list(FinanceService().price_items(actor=request.user))
    except (NotFound, Forbidden):
        return []


@clinic_page()
def new_quote(request: HttpRequest, organization_id: UUID, patient_id: UUID) -> HttpResponse:
    """A new quote for the patient, from the price list or free lines (#63)."""
    service = _service()
    try:
        book = service.book(actor=request.user)
        header = PatientService().header(actor=request.user, patient_id=patient_id)
    except (NotFound, Forbidden):
        raise Http404 from None
    if not book.writable:
        raise Http404
    prices = _prices(request)
    form = forms.QuoteForm(
        request.POST or None,
        prices=prices,
        initial={"valid_until": clinic_today(actor=request.user) + timedelta(days=30)},
    )
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            items = tuple(
                QuoteItemInput(
                    quantity=line["quantity"],
                    price_item_id=UUID(line["price"]) if line["price"] else None,
                    description=line["description"],
                    unit_amount=line["unit"],
                    discount_amount=line["discount"],
                )
                for line in form.lines()
            )
            try:
                with transaction.atomic():
                    made = service.create_quote(
                        actor=request.user,
                        patient_id=patient_id,
                        items=items,
                        valid_until=form.cleaned_data["valid_until"],
                        note=form.cleaned_data["note"],
                        idempotency_key=request.POST.get("idempotency_key", "")[:190] or "page",
                    )
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Forbidden:
                raise Http404 from None
            else:
                messages.success(request, gettext("Orçamento %(code)s criado.") % {"code": made.code})
                return redirect("med_packages:quote", organization_id, made.sysid)
    return render(
        request,
        "med_packages/quote_form.html",
        {
            "organization_id": organization_id,
            "patient": header,
            "form": form,
            "rows": [
                [form[f"{name}_{index}"] for name in ("price", "description", "unit", "quantity", "discount")]
                for index in range(forms.QUOTE_ROWS)
            ],
            "idempotency_key": request.POST.get("idempotency_key") or uuid.uuid4().hex,
        },
        status=status,
    )


@clinic_page()
def quote(request: HttpRequest, organization_id: UUID, quote_id: UUID) -> HttpResponse:
    """A quote: its lines, the approval that turns it into a charge, the cancellation and the print."""
    service = _service()
    try:
        found = service.quote(actor=request.user, quote_id=quote_id)
        book = service.book(actor=request.user)
        header = PatientService().header(actor=request.user, patient_id=found.patient_id)
    except (NotFound, Forbidden):
        raise Http404 from None
    if request.method == "POST":
        if not book.writable:
            raise Http404
        try:
            with transaction.atomic():
                if request.POST.get("action") == "cancel":
                    service.cancel_quote(actor=request.user, quote_id=quote_id, expected_revision=_revision(request))
                    messages.success(request, gettext("Orçamento cancelado."))
                else:
                    form = forms.ApproveForm(request.POST)
                    if not form.is_valid():
                        messages.error(request, gettext("Diga como o paciente aprovou."))
                        return redirect("med_packages:quote", organization_id, quote_id)
                    service.approve_quote(
                        actor=request.user,
                        quote_id=quote_id,
                        approval_via=form.cleaned_data["approval_via"],
                        expected_revision=_revision(request),
                    )
                    messages.success(request, gettext("Orçamento aprovado; a conta está no caixa."))
        except NotFound:
            raise Http404 from None
        except (InvalidInput, Conflict, Forbidden) as error:
            _fail(request, error)
        return redirect("med_packages:quote", organization_id, quote_id)
    template = "med_packages/quote_print.html" if request.GET.get("print") == "1" else "med_packages/quote.html"
    return render(
        request,
        template,
        {
            "organization_id": organization_id,
            "quote": found,
            "patient": header,
            "writable": book.writable,
            "form": forms.ApproveForm(),
            "quote_domain": QUOTE_DOMAIN,
        },
    )


# ------------------------------------------------------------------------------------ setup


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "Pacotes" of the clinic setup assistant: the book, given to the reception and the finance."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = PatientService().setup_flow(actor=request.user, current="med_packages.book")
    service = _service()
    if service.is_set_up(actor=request.user):
        return render(
            request, "med_packages/setup.html", {"organization_id": organization_id, "setup_flow": flow, "done": True}
        )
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
                messages.success(request, gettext("Pacotes configurados."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(
        request,
        "med_packages/setup.html",
        {"organization_id": organization_id, "setup_flow": flow, "form": form, "done": False},
        status=status,
    )
