"""Pages of the Pacotes app: every read and write goes through PackagesService and the other apps' services."""

from __future__ import annotations

import uuid
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext, ngettext
from django.views.decorators.http import require_POST

from applications.med_patients.service_api import PatientService, clinic_page, clinic_today
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.web.confirm import Confirmation, confirmation_step

from . import forms
from .integration import FINANCE_TAB, MEMBERSHIP_DOMAIN, PACKAGE_DOMAIN, QUOTE_DOMAIN, TAB_CODE, reads_a_desk
from .models import Product
from .service_api import PAGE_SIZE, PackagesService, ProductInput, QuoteItemInput
from .templatetags.med_packages_format import reais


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
    """The tabs of the patient: "Pacotes" is a view of "Financeiro", or a tab for who reads no cash desk."""
    from django.urls import NoReverseMatch

    current = (FINANCE_TAB, TAB_CODE)  # Never both: the second shows only without the first.
    navigation = []
    for tab in PatientService().page_tabs(actor=request.user, patient_id=patient_id):
        try:
            url = reverse(tab.url_name, args=(organization_id, patient_id))
        except NoReverseMatch:
            continue
        navigation.append({"label": tab.label, "icon": tab.icon, "url": url, "current": tab.code in current})
    return navigation


def _people(request: HttpRequest, patient_ids: Any) -> dict[UUID, Any]:
    """The patients of a list, by id, in one read; one the person does not read is left out."""
    ids = tuple(dict.fromkeys(patient_ids))[:200]
    return {item.sysid: item for item in PatientService().summaries(actor=request.user, patient_ids=ids)}


def _number(value: str, *, default: int = 0) -> int:
    try:
        return int(value)
    except ValueError:
        return default


def _pager(found: Any, *, query: str) -> Any:
    """A page of the service in the shape the core's pagination reads; ``query`` never has a search term."""

    def url(number: int) -> str:
        return f"?{query}{'&' if query else ''}page={number}"

    return SimpleNamespace(
        paginator=SimpleNamespace(count=found.total, num_pages=found.pages),
        number=found.page,
        start_index=(found.page - 1) * PAGE_SIZE + 1 if found.total else 0,
        end_index=(found.page - 1) * PAGE_SIZE + len(found.items),
        has_previous=found.page > 1,
        has_next=found.page < found.pages,
        previous_page_number=found.page - 1,
        next_page_number=found.page + 1,
        previous_url=url(found.page - 1),
        next_url=url(found.page + 1),
    )


def _search(request: HttpRequest) -> tuple[str, int]:
    """The term, which only a POST brings (a name never lands in the address), and the page asked."""
    term = request.POST.get("q", "").strip()[:100] if request.method == "POST" else ""
    return term, max(_number(request.POST.get("page", "") or request.GET.get("page", ""), default=1), 1)


def _empty(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Not set up, or not for the person: only who manages the access is offered the setup."""
    from skeleton.service_api.access import AccessService

    can_set_up = "access.manage" in AccessService().capabilities(actor=request.user)
    can_set_up = can_set_up and not _service().is_set_up(actor=request.user)
    return render(request, "med_packages/empty.html", {"organization_id": organization_id, "can_set_up": can_set_up})


def _writable(request: HttpRequest) -> None:
    """404 for who does not sell: the pages of the writes are not for who only reads the book."""
    try:
        writable = _service().book(actor=request.user).writable
    except NotFound:
        writable = False
    if not writable:
        raise Http404


def _fail(request: HttpRequest, error: Exception) -> None:
    if isinstance(error, InvalidInput):
        messages.error(request, _errors(error))
    elif isinstance(error, Conflict):
        messages.error(request, conflict_text(error))
    else:
        messages.error(request, gettext("Você só consulta os pacotes."))


# ------------------------------------------------------------------------------------ sold packages


@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Pacotes › Vendidos: who has sessions to use and until when (#231)."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        return _empty(request, organization_id)
    attention = request.GET.get("filter", "")
    attention = attention if attention in ("ending", "expiring") else ""
    term, page = _search(request)
    error = ""
    try:
        found = service.sold_packages(actor=request.user, attention=attention, query=term, page=page)
    except InvalidInput as problem:
        error, found = _errors(problem), service.sold_packages(actor=request.user, attention=attention, page=page)
    people = _people(request, (row.patient_id for row in found.items))
    query = f"filter={attention}" if attention else ""
    return render(
        request,
        "med_packages/home.html",
        {
            "organization_id": organization_id,
            "section": "sold",
            "book": book,
            "rows": [{"package": row, "patient": people.get(row.patient_id)} for row in found.items],
            "chips": [
                {"label": gettext("Todos"), "url": "?", "current": not attention},
                {
                    "label": gettext("Acabando"),
                    "url": "?filter=ending",
                    "current": attention == "ending",
                    "count": found.ending,
                },
                {
                    "label": gettext("Vencendo"),
                    "url": "?filter=expiring",
                    "current": attention == "expiring",
                    "count": found.expiring,
                },
            ],
            "attention": attention,
            "query": query,
            "pager": _pager(found, query=query),
            "search_term": term,
            "search_error": error,
            "today": clinic_today(actor=request.user),
            "package_domain": PACKAGE_DOMAIN,
        },
    )


@clinic_page()
def sell(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Vender pacote (#231): the patient, then the package; the sale opens its charge, ready to receive."""
    service = _service()
    _writable(request)
    header = None
    pick = forms.PatientPickForm(request.GET or None, organization_id=organization_id, actor=request.user)
    if request.GET.get("patient") and pick.is_valid():
        header = PatientService().header(actor=request.user, patient_id=UUID(pick.cleaned_data["patient"]))
    if header is None:
        if request.method == "POST":
            raise Http404
        return render(
            request,
            "med_packages/pick_patient.html",
            {
                "organization_id": organization_id,
                "section": "sold",
                "title": gettext("Vender pacote"),
                "form": pick,
                "cancel_url": reverse("med_packages:home", args=(organization_id,)),
            },
        )
    products = service.products(actor=request.user, kind=Product.Kind.PACKAGE, active_only=True)
    form = forms.SellForm(request.POST or None, products=products, today=clinic_today(actor=request.user))
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    sold = service.sell_package(
                        actor=request.user,
                        patient_id=header.sysid,
                        product_id=UUID(form.cleaned_data["product"]),
                        idempotency_key=f"sell-{request.POST.get('idempotency_key', '')[:180] or 'page'}",
                    )
            except NotFound:
                form.add_error(None, gettext("Seu usuário não tem um caixa para criar a conta da venda."))
            except Forbidden:
                form.add_error(None, gettext("Só quem altera os pacotes e o caixa vende."))
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Pacote vendido. Receba o pagamento nesta conta."))
                return redirect("med_finance:charge", organization_id, sold.charge_id)
    current = [row for row in service.packages(actor=request.user, patient_id=header.sysid) if row.state == "active"]
    return render(
        request,
        "med_packages/sell.html",
        {
            "organization_id": organization_id,
            "section": "sold",
            "patient": header,
            "form": form,
            "has_products": bool(products),
            "current": current,
            "idempotency_key": request.POST.get("idempotency_key") or uuid.uuid4().hex,
        },
        status=status,
    )


# ------------------------------------------------------------------------------------ products


@clinic_page()
def products(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Pacotes › Produtos e planos: what the clinic sells and for how much (#231)."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        return _empty(request, organization_id)
    found = service.products(actor=request.user)
    kinds = _kinds(request)
    return render(
        request,
        "med_packages/products.html",
        {
            "organization_id": organization_id,
            "section": "products",
            "book": book,
            "packages": [item for item in found if item.kind == Product.Kind.PACKAGE],
            "plans": [item for item in found if item.kind == Product.Kind.PLAN],
            "kind_names": {item.sysid: item.name for item in kinds},
        },
    )


@clinic_page()
def new_product(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Cadastrar pacote: a package of sessions or a recurring plan, on a page of its own."""
    _writable(request)
    form = forms.ProductForm(request.POST or None, kinds=_kinds(request), initial={"kind": Product.Kind.PACKAGE})
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            data = form.cleaned_data
            package = data["kind"] == Product.Kind.PACKAGE
            wanted = data["appointment_type"]
            try:
                with transaction.atomic():
                    made = _service().add_product(
                        actor=request.user,
                        data=ProductInput(
                            kind=data["kind"],
                            name=data["name"],
                            code=data["code"],
                            amount=data["amount"] or 0,
                            sessions=(data["sessions"] or 0) if package else 0,
                            validity_days=(data["validity_days"] or 0) if package else 0,
                            appointment_type_id=UUID(wanted) if package and wanted else None,
                            interval_months=0 if package else data["interval_months"] or 0,
                        ),
                        idempotency_key=request.POST.get("idempotency_key", "")[:190] or "page",
                    )
            except InvalidInput as error:
                for field, texts in error.errors.items():
                    form.add_error(field if field in form.fields else None, " ".join(str(text) for text in texts))
            except Forbidden:
                raise Http404 from None
            else:
                messages.success(request, gettext("%(name)s cadastrado.") % {"name": made.name})
                return redirect("med_packages:products", organization_id)
    return render(
        request,
        "med_packages/product_form.html",
        {
            "organization_id": organization_id,
            "section": "products",
            "form": form,
            "idempotency_key": request.POST.get("idempotency_key") or uuid.uuid4().hex,
        },
        status=status,
    )


@require_POST
@clinic_page()
def toggle_product(request: HttpRequest, organization_id: UUID, product_id: UUID) -> HttpResponse:
    active = request.POST.get("active") == "1"
    try:
        with transaction.atomic():
            product = _service().set_product_active(
                actor=request.user, product_id=product_id, active=active, expected_revision=_revision(request)
            )
    except NotFound:
        raise Http404 from None
    except (Conflict, Forbidden) as error:
        _fail(request, error)
    else:
        text = gettext("%(name)s à venda.") if active else gettext("%(name)s fora de venda.")
        messages.success(request, text % {"name": product.name})
    return redirect("med_packages:products", organization_id)


# ------------------------------------------------------------------------------------ the patient's tab


@clinic_page()
def patient(request: HttpRequest, organization_id: UUID, patient_id: UUID) -> HttpResponse:
    """Paciente › Financeiro › Pacotes (#64, #231): three lists; selling opens a page of its own."""
    service = _service()
    try:
        summary = service.patient_summary(actor=request.user, patient_id=patient_id)
        book = service.book(actor=request.user)
        header = PatientService().header(actor=request.user, patient_id=patient_id)
    except (NotFound, Forbidden):
        raise Http404 from None
    actions = []
    if book.writable:
        actions = [
            {
                "label": gettext("Aderir a um plano"),
                "url": reverse("med_packages:join", args=(organization_id, patient_id)),
                "action_icon": "refresh",
                "more": True,
            },
            {
                "label": gettext("Novo orçamento"),
                "url": reverse("med_packages:new_quote", args=(organization_id, patient_id)),
                "action_icon": "plus",
            },
            {
                "label": gettext("Vender pacote"),
                "url": f"{reverse('med_packages:sell', args=(organization_id,))}?patient={patient_id}",
                "action_icon": "plus",
                "primary": True,
            },
        ]
    return render(
        request,
        "med_packages/patient.html",
        {
            "organization_id": organization_id,
            "patient": header,
            "patient_header": header,
            "header_actions": actions,
            "tabs": _tabs(request, organization_id, patient_id),
            "beside_charges": reads_a_desk(request.user),
            "summary": summary,
            "book": book,
            "today": clinic_today(actor=request.user),
            "package_domain": PACKAGE_DOMAIN,
            "membership_domain": MEMBERSHIP_DOMAIN,
            "quote_domain": QUOTE_DOMAIN,
        },
    )


@clinic_page()
def join(request: HttpRequest, organization_id: UUID, patient_id: UUID) -> HttpResponse:
    """Aderir a um plano: the plan and when it starts, on a page of its own (#231)."""
    service = _service()
    _writable(request)
    try:
        header = PatientService().header(actor=request.user, patient_id=patient_id)
    except (NotFound, Forbidden):
        raise Http404 from None
    plans = service.products(actor=request.user, kind=Product.Kind.PLAN, active_only=True)
    form = forms.JoinForm(request.POST or None, products=plans, initial={"starts_on": clinic_today(actor=request.user)})
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.join_plan(
                        actor=request.user,
                        patient_id=patient_id,
                        product_id=UUID(form.cleaned_data["product"]),
                        starts_on=form.cleaned_data["starts_on"],
                        idempotency_key=f"join-{request.POST.get('idempotency_key', '')[:180] or 'page'}",
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(
                    request, gettext("Adesão registrada. A conta de cada ciclo sai no dia em que ele começa.")
                )
                return redirect("med_packages:patient", organization_id, patient_id)
    return render(
        request,
        "med_packages/join.html",
        {
            "organization_id": organization_id,
            "patient": header,
            "form": form,
            "has_products": bool(plans),
            "idempotency_key": request.POST.get("idempotency_key") or uuid.uuid4().hex,
        },
        status=status,
    )


def _describe_cancel_package(request: HttpRequest, organization_id: UUID, package_id: UUID) -> Confirmation:
    _writable(request)
    try:
        found = _service().package(actor=request.user, package_id=package_id)
    except NotFound:
        raise Http404 from None
    effects = []
    if found.state == "active":
        effects.append(
            ngettext(
                "A sessão restante deixa de valer.",
                "As %(count)d sessões restantes deixam de valer.",
                found.sessions_left,
            )
            % {"count": found.sessions_left}
        )
    return Confirmation(
        title=gettext("Cancelar o pacote %(name)s") % {"name": found.name},
        subject=gettext("%(left)d de %(total)d sessões · comprado em %(day)s")
        % {
            "left": found.sessions_left,
            "total": found.sessions_total,
            "day": found.purchased_on.strftime("%d/%m/%Y"),
        },
        message=gettext("O valor já pago não muda: a devolução é feita no Financeiro."),
        consequences=(*effects, gettext("O pacote cancelado não volta: para retomar, venda outro.")),
        submit_label=gettext("Cancelar pacote"),
        cancel_url=reverse("med_packages:patient", args=(organization_id, found.patient_id)),
        hidden={"expected_revision": found.revision},
    )


@clinic_page()
@confirmation_step(_describe_cancel_package)
@require_POST
def cancel_package(request: HttpRequest, organization_id: UUID, package_id: UUID) -> HttpResponse:
    return _cancel(
        request,
        organization_id,
        lambda: _service().cancel_package(
            actor=request.user, package_id=package_id, expected_revision=_revision(request)
        ),
        lambda: _service().package(actor=request.user, package_id=package_id),
        gettext("Pacote cancelado."),
    )


def _describe_cancel_membership(request: HttpRequest, organization_id: UUID, membership_id: UUID) -> Confirmation:
    _writable(request)
    try:
        found = _service().membership(actor=request.user, membership_id=membership_id)
    except NotFound:
        raise Http404 from None
    return Confirmation(
        title=gettext("Cancelar o plano %(name)s") % {"name": found.name},
        subject=gettext("Desde %(day)s · %(amount)s por ciclo")
        % {"day": found.starts_on.strftime("%d/%m/%Y"), "amount": reais(found.amount)},
        message=gettext("As contas já geradas não mudam: cancele cada uma no Financeiro, se for o caso."),
        consequences=(
            gettext("Os próximos ciclos não geram conta."),
            gettext("O plano cancelado não volta: para retomar, faça outra adesão."),
        ),
        submit_label=gettext("Cancelar plano"),
        cancel_url=reverse("med_packages:patient", args=(organization_id, found.patient_id)),
        hidden={"expected_revision": found.revision},
    )


@clinic_page()
@confirmation_step(_describe_cancel_membership)
@require_POST
def cancel_membership(request: HttpRequest, organization_id: UUID, membership_id: UUID) -> HttpResponse:
    return _cancel(
        request,
        organization_id,
        lambda: _service().cancel_membership(
            actor=request.user, membership_id=membership_id, expected_revision=_revision(request)
        ),
        lambda: _service().membership(actor=request.user, membership_id=membership_id),
        gettext("Plano cancelado: os próximos ciclos não geram conta."),
    )


def _cancel(request: HttpRequest, organization_id: UUID, call: Any, read: Any, text: str) -> HttpResponse:
    """Do a cancellation and go back to the patient's packages, with the refusal said there."""
    try:
        patient_id = read().patient_id
        with transaction.atomic():
            call()
    except NotFound:
        raise Http404 from None
    except (InvalidInput, Conflict, Forbidden) as error:
        _fail(request, error)
    else:
        messages.success(request, text)
    return redirect("med_packages:patient", organization_id, patient_id)


# ------------------------------------------------------------------------------------ quotes


def _prices(request: HttpRequest) -> list[Any]:
    from applications.med_finance.service_api import FinanceService

    try:
        return list(FinanceService().price_items(actor=request.user))
    except (NotFound, Forbidden):
        return []


@clinic_page()
def quotes(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Pacotes › Orçamentos: whose each one is and when it expires (#231)."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        return _empty(request, organization_id)
    labels = {"open": gettext("Em aberto"), "approved": gettext("Aprovados"), "expired": gettext("Vencidos")}
    state = request.GET.get("state", "open")
    state = state if state in labels else "open"
    term, page = _search(request)
    error = ""
    try:
        found = service.quote_page(actor=request.user, state=state, query=term, page=page)
    except InvalidInput as problem:
        error, found = _errors(problem), service.quote_page(actor=request.user, state=state, page=page)
    people = _people(request, (row.patient_id for row in found.items))
    return render(
        request,
        "med_packages/quotes.html",
        {
            "organization_id": organization_id,
            "section": "quotes",
            "book": book,
            "rows": [{"quote": row, "patient": people.get(row.patient_id)} for row in found.items],
            "chips": [
                {"label": label, "url": f"?state={key}", "current": key == state} for key, label in labels.items()
            ],
            "state": state,
            "query": f"state={state}",
            "pager": _pager(found, query=f"state={state}"),
            "search_term": term,
            "search_error": error,
            "today": clinic_today(actor=request.user),
            "quote_domain": QUOTE_DOMAIN,
        },
    )


@clinic_page()
def pick_quote_patient(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Novo orçamento from the list: the patient first, then the quote's own page."""
    _writable(request)
    form = forms.PatientPickForm(request.GET or None, organization_id=organization_id, actor=request.user)
    if request.GET.get("patient") and form.is_valid():
        return redirect("med_packages:new_quote", organization_id, UUID(form.cleaned_data["patient"]))
    return render(
        request,
        "med_packages/pick_patient.html",
        {
            "organization_id": organization_id,
            "section": "quotes",
            "title": gettext("Novo orçamento"),
            "form": form,
            "cancel_url": reverse("med_packages:quotes", args=(organization_id,)),
        },
    )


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
            "idempotency_key": request.POST.get("idempotency_key") or uuid.uuid4().hex,
        },
        status=status,
    )


def _describe_cancel_quote(request: HttpRequest, organization_id: UUID, quote_id: UUID) -> Confirmation:
    _writable(request)
    try:
        found = _service().quote(actor=request.user, quote_id=quote_id)
    except NotFound:
        raise Http404 from None
    return Confirmation(
        title=gettext("Cancelar o orçamento %(code)s") % {"code": found.code},
        subject=gettext("Total de %(amount)s, válido até %(day)s")
        % {"amount": reais(found.total), "day": found.valid_until.strftime("%d/%m/%Y")},
        message=gettext("Nenhuma conta é criada."),
        consequences=(gettext("O orçamento cancelado não pode ser aprovado: para retomar, faça outro."),),
        submit_label=gettext("Cancelar orçamento"),
        cancel_url=reverse("med_packages:quote", args=(organization_id, quote_id)),
        hidden={"expected_revision": found.revision},
    )


@clinic_page()
@confirmation_step(_describe_cancel_quote)
@require_POST
def cancel_quote(request: HttpRequest, organization_id: UUID, quote_id: UUID) -> HttpResponse:
    try:
        with transaction.atomic():
            _service().cancel_quote(actor=request.user, quote_id=quote_id, expected_revision=_revision(request))
    except NotFound:
        raise Http404 from None
    except (InvalidInput, Conflict, Forbidden) as error:
        _fail(request, error)
    else:
        messages.success(request, gettext("Orçamento cancelado."))
    return redirect("med_packages:quote", organization_id, quote_id)


@clinic_page()
def quote(request: HttpRequest, organization_id: UUID, quote_id: UUID) -> HttpResponse:
    """A quote: its lines, the approval that opens the charge ready to receive, and the print."""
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
                form = forms.ApproveForm(request.POST)
                if not form.is_valid():
                    messages.error(request, gettext("Diga como o paciente aprovou."))
                    return redirect("med_packages:quote", organization_id, quote_id)
                approved = service.approve_quote(
                    actor=request.user,
                    quote_id=quote_id,
                    approval_via=form.cleaned_data["approval_via"],
                    expected_revision=_revision(request),
                )
        except NotFound:
            raise Http404 from None
        except (InvalidInput, Conflict, Forbidden) as error:
            _fail(request, error)
            return redirect("med_packages:quote", organization_id, quote_id)
        messages.success(request, gettext("Orçamento aprovado. Receba o pagamento nesta conta."))
        return redirect("med_finance:charge", organization_id, approved.charge_id)
    template = "med_packages/quote_print.html" if request.GET.get("print") == "1" else "med_packages/quote.html"
    return render(
        request,
        template,
        {
            "organization_id": organization_id,
            "quote": found,
            "patient": header,
            "patient_header": header,
            "writable": book.writable,
            "today": clinic_today(actor=request.user),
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
                messages.success(request, gettext("Livro de pacotes criado."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(
        request,
        "med_packages/setup.html",
        {"organization_id": organization_id, "setup_flow": flow, "form": form, "done": False},
        status=status,
    )
