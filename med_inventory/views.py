"""Pages of the Estoque app: every read and write goes through InventoryService and the finance's services.

Filters go by GET with ids only; no page shows a patient.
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
from django.views.decorators.http import require_GET

from applications.med_patients.service_api import PatientService, clinic_page, clinic_today
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import forms
from .integration import BALANCE_DOMAIN, COUNT_DOMAIN, ITEM_DOMAIN
from .service_api import InventoryService

ERRORS = {
    "supplier_inactive": gettext_lazy("O fornecedor está inativo: a conta a pagar não foi criada."),
    "bill_refused": gettext_lazy("O financeiro recusou a conta a pagar."),
    "finance_forbidden": gettext_lazy("Você não altera a carteira do fornecedor: a conta a pagar não foi criada."),
}


def _service() -> InventoryService:
    return InventoryService()


def conflict_text(error: Conflict) -> str:
    texts = {
        "stale_revision": gettext("O registro mudou desde que a página abriu. Atualize a página e tente de novo."),
        "already_set_up": gettext("O estoque já foi configurado nesta organização."),
        "not_empty": gettext("O local ainda tem saldo: zere-o por ajuste ou inventário antes de fechá-lo."),
        "count_open": gettext("O local já tem um inventário aberto."),
        "closed": gettext("O inventário já foi fechado."),
        "nothing_counted": gettext("Conte ao menos uma linha antes de fechar."),
    }
    return texts.get(error.code, gettext("A operação conflita com o estado atual."))


def bill_error_text(code: str) -> str:
    if code.startswith("finance:"):
        return gettext("O financeiro recusou a conta a pagar (%(code)s).") % {"code": code.split(":", 1)[1]}
    return str(ERRORS.get(code, gettext("A conta a pagar não foi criada.")))


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("expected_revision", ""))
    except ValueError:
        return 0


def _uuid(value: str | None) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def _fail(request: HttpRequest, error: Exception) -> None:
    if isinstance(error, InvalidInput):
        messages.error(request, _errors(error))
    elif isinstance(error, Conflict):
        messages.error(request, conflict_text(error))
    else:
        messages.error(request, gettext("Você só consulta o estoque."))


def _book(request: HttpRequest, *, write: bool = False) -> Any:
    try:
        book = _service().book(actor=request.user)
    except NotFound:
        raise Http404 from None
    if write and not book.writable:
        raise Http404
    return book


def _suppliers(request: HttpRequest) -> list[Any]:
    from applications.med_finance.service_api import FinanceService

    try:
        return list(FinanceService().suppliers(actor=request.user, active=True))
    except (NotFound, Forbidden, InvalidInput):
        return []


def _categories(request: HttpRequest) -> list[Any]:
    from applications.med_finance.service_api import FinanceService

    return list(FinanceService().expense_categories(actor=request.user))


@require_GET
@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Estoque: the balances by location, item and lot, with the minimum and the expiry."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        return render(request, "med_inventory/empty.html", {"organization_id": organization_id})
    locations = service.locations(actor=request.user)
    current = _uuid(request.GET.get("location"))
    if current is not None and current not in {row.sysid for row in locations}:
        current = None
    rows = service.stock(actor=request.user, location_id=current)
    return render(
        request,
        "med_inventory/home.html",
        {
            "organization_id": organization_id,
            "book": book,
            "locations": locations,
            "current": current,
            "rows": rows,
            "alerts": sum(1 for row in rows if row.state != "ok"),
            "balance_domain": BALANCE_DOMAIN,
        },
    )


@clinic_page()
def catalog(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The items and the locations, with the minimums."""
    service = _service()
    book = _book(request)
    if request.method == "POST":
        if not book.writable:
            raise Http404
        action = request.POST.get("action", "")
        key = request.POST.get("idempotency_key", "")[:180] or "page"
        try:
            with transaction.atomic():
                if action == "add_item":
                    form = forms.ItemForm(request.POST)
                    if not form.is_valid():
                        messages.error(request, gettext("Confira os campos do item."))
                        return redirect("med_inventory:catalog", organization_id)
                    made = service.add_item(actor=request.user, idempotency_key=f"item-{key}", **form.cleaned_data)
                    messages.success(
                        request, gettext("%(name)s cadastrado como %(code)s.") % {"name": made.name, "code": made.code}
                    )
                elif action == "add_location":
                    form = forms.LocationForm(request.POST)
                    if not form.is_valid():
                        messages.error(request, gettext("Informe o nome do local."))
                        return redirect("med_inventory:catalog", organization_id)
                    service.add_location(
                        actor=request.user, name=form.cleaned_data["name"], idempotency_key=f"location-{key}"
                    )
                    messages.success(request, gettext("Local cadastrado."))
                elif action in ("toggle_item", "toggle_location"):
                    target = _uuid(request.POST.get("target"))
                    if target is None:
                        raise Http404
                    active = request.POST.get("active") == "1"
                    if action == "toggle_item":
                        service.set_item_active(
                            actor=request.user, item_id=target, active=active, expected_revision=_revision(request)
                        )
                    else:
                        service.set_location_active(
                            actor=request.user, location_id=target, active=active, expected_revision=_revision(request)
                        )
                elif action == "set_minimum":
                    form = forms.MinimumForm(
                        request.POST,
                        items=service.items(actor=request.user),
                        locations=service.locations(actor=request.user),
                    )
                    if not form.is_valid():
                        messages.error(request, gettext("Escolha o item, o local e o mínimo."))
                        return redirect("med_inventory:catalog", organization_id)
                    service.set_minimum(
                        actor=request.user,
                        item_id=UUID(form.cleaned_data["item"]),
                        location_id=UUID(form.cleaned_data["location"]),
                        quantity=form.cleaned_data["quantity"],
                    )
                    messages.success(request, gettext("Mínimo gravado."))
                else:
                    raise Http404
        except NotFound:
            raise Http404 from None
        except (InvalidInput, Conflict, Forbidden) as error:
            _fail(request, error)
        return redirect("med_inventory:catalog", organization_id)
    items = service.items(actor=request.user)
    locations = service.locations(actor=request.user)
    return render(
        request,
        "med_inventory/catalog.html",
        {
            "organization_id": organization_id,
            "book": book,
            "items": items,
            "locations": locations,
            "item_form": forms.ItemForm(),
            "location_form": forms.LocationForm(),
            "minimum_form": forms.MinimumForm(
                items=[row for row in items if row.is_active], locations=[row for row in locations if row.is_active]
            ),
            "idempotency_key": uuid.uuid4().hex,
            "item_domain": ITEM_DOMAIN,
        },
    )


def _active(request: HttpRequest) -> tuple[list[Any], list[Any]]:
    service = _service()
    return (
        list(service.items(actor=request.user, active_only=True)),
        list(service.locations(actor=request.user, active_only=True)),
    )


@clinic_page()
def purchase(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """An entry by purchase, with its payable in the finance's book (#33)."""
    _book(request, write=True)
    items, locations = _active(request)
    today = clinic_today(actor=request.user)
    form = forms.PurchaseForm(
        request.POST or None,
        items=items,
        locations=locations,
        suppliers=_suppliers(request),
        categories=_categories(request),
        initial={"occurred_on": today, "due_date": today, "item": request.GET.get("item", "")},
    )
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            data = form.cleaned_data
            try:
                with transaction.atomic():
                    made = _service().record_purchase(
                        actor=request.user,
                        item_id=UUID(data["item"]),
                        location_id=UUID(data["location"]),
                        quantity=data["quantity"],
                        occurred_on=data["occurred_on"],
                        supplier_id=UUID(data["supplier"]),
                        amount=data["amount"] or 0,
                        category=data["category"],
                        due_date=data["due_date"],
                        lot_number=data["lot_number"],
                        expires_on=data["expires_on"],
                        idempotency_key=request.POST.get("idempotency_key", "")[:190] or "page",
                    )
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except (NotFound, Forbidden):
                raise Http404 from None
            else:
                if made.error:
                    messages.warning(request, gettext("Entrada registrada.") + " " + bill_error_text(made.error))
                else:
                    messages.success(request, gettext("Entrada registrada; a conta a pagar está no financeiro."))
                return redirect("med_inventory:home", organization_id)
    return render(
        request,
        "med_inventory/movement_form.html",
        {
            "organization_id": organization_id,
            "form": form,
            "title": gettext("Entrada por compra"),
            "description": gettext("A entrada soma ao saldo do local e cria a conta a pagar do fornecedor."),
            "button": gettext("Registrar a entrada"),
            "idempotency_key": request.POST.get("idempotency_key") or uuid.uuid4().hex,
        },
        status=status,
    )


@clinic_page()
def adjustment(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """A loss, a breakage or a correction, with its reason (#33)."""
    from types import SimpleNamespace

    service = _service()
    _book(request, write=True)
    items, locations = _active(request)
    lots = [
        SimpleNamespace(sysid=lot.sysid, number=lot.number, item_label=item.name)
        for item in items
        if item.tracks_lots
        for lot in service.lots(actor=request.user, item_id=item.sysid)
    ]
    form = forms.AdjustmentForm(
        request.POST or None,
        items=items,
        locations=locations,
        lots=lots,
        initial={"occurred_on": clinic_today(actor=request.user)},
    )
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            data = form.cleaned_data
            try:
                with transaction.atomic():
                    service.record_adjustment(
                        actor=request.user,
                        item_id=UUID(data["item"]),
                        location_id=UUID(data["location"]),
                        lot_id=_uuid(data["lot"]),
                        quantity=data["quantity"],
                        reason=data["reason"],
                        occurred_on=data["occurred_on"],
                        idempotency_key=request.POST.get("idempotency_key", "")[:190] or "page",
                    )
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except (NotFound, Forbidden):
                raise Http404 from None
            else:
                messages.success(request, gettext("Ajuste registrado."))
                return redirect("med_inventory:home", organization_id)
    return render(
        request,
        "med_inventory/movement_form.html",
        {
            "organization_id": organization_id,
            "form": form,
            "title": gettext("Ajuste de estoque"),
            "description": gettext("Perda, quebra, descarte de vencido ou correção, sempre com o motivo."),
            "button": gettext("Registrar o ajuste"),
            "idempotency_key": request.POST.get("idempotency_key") or uuid.uuid4().hex,
        },
        status=status,
    )


@require_GET
@clinic_page()
def movements(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The statement of an item, the latest movement first."""
    service = _service()
    _book(request)
    item_id = _uuid(request.GET.get("item"))
    if item_id is None:
        raise Http404
    try:
        item = next(row for row in service.items(actor=request.user) if row.sysid == item_id)
        rows = service.movements(actor=request.user, item_id=item_id, limit=200)
    except (StopIteration, NotFound):
        raise Http404 from None
    return render(
        request,
        "med_inventory/movements.html",
        {
            "organization_id": organization_id,
            "item": item,
            "rows": rows,
            "location_names": {row.sysid: row.name for row in service.locations(actor=request.user)},
            "errors": {row.sysid: bill_error_text(row.error) for row in rows if row.error},
        },
    )


@clinic_page()
def counts(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The counts of the locations, and the opening of a new one (#36)."""
    service = _service()
    book = _book(request)
    locations = service.locations(actor=request.user, active_only=True)
    if request.method == "POST":
        if not book.writable:
            raise Http404
        form = forms.OpenCountForm(request.POST, locations=locations)
        if not form.is_valid():
            messages.error(request, gettext("Escolha o local."))
            return redirect("med_inventory:counts", organization_id)
        try:
            with transaction.atomic():
                made = service.open_count(
                    actor=request.user,
                    location_id=UUID(form.cleaned_data["location"]),
                    idempotency_key=request.POST.get("idempotency_key", "")[:190] or "page",
                )
        except NotFound:
            raise Http404 from None
        except (Conflict, Forbidden, InvalidInput) as error:
            _fail(request, error)
            return redirect("med_inventory:counts", organization_id)
        return redirect("med_inventory:count", organization_id, made.sysid)
    return render(
        request,
        "med_inventory/counts.html",
        {
            "organization_id": organization_id,
            "book": book,
            "rows": service.counts(actor=request.user),
            "location_names": {row.sysid: row.name for row in service.locations(actor=request.user)},
            "form": forms.OpenCountForm(locations=locations),
            "idempotency_key": uuid.uuid4().hex,
            "count_domain": COUNT_DOMAIN,
        },
    )


@clinic_page()
def count(request: HttpRequest, organization_id: UUID, count_id: UUID) -> HttpResponse:
    """A count: what was counted on each line, then the closing with the adjustments."""
    service = _service()
    book = _book(request)
    try:
        found = service.count(actor=request.user, count_id=count_id)
    except NotFound:
        raise Http404 from None
    if request.method == "POST":
        if not book.writable:
            raise Http404
        counted = {
            line.sysid: request.POST.get(f"counted_{line.sysid}", "").strip().replace(",", ".") for line in found.lines
        }
        try:
            with transaction.atomic():
                saved = service.record_counted(actor=request.user, count_id=count_id, counted=counted)
                if request.POST.get("action") == "close":
                    service.close_count(actor=request.user, count_id=count_id, expected_revision=saved.revision)
                    messages.success(request, gettext("Inventário fechado; as diferenças viraram ajustes."))
                else:
                    messages.success(request, gettext("Contagem gravada."))
        except (InvalidInput, Conflict, Forbidden) as error:
            _fail(request, error)
        return redirect("med_inventory:count", organization_id, count_id)
    location = next((row.name for row in service.locations(actor=request.user) if row.sysid == found.location_id), "")
    return render(
        request,
        "med_inventory/count.html",
        {
            "organization_id": organization_id,
            "count": found,
            "location": location,
            "writable": book.writable and found.status == "open",
            "count_domain": COUNT_DOMAIN,
        },
    )


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "Estoque" of the clinic setup assistant: the book, given to the reception and the finance."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = PatientService().setup_flow(actor=request.user, current="med_inventory.book")
    service = _service()
    if service.is_set_up(actor=request.user):
        return render(
            request, "med_inventory/setup.html", {"organization_id": organization_id, "setup_flow": flow, "done": True}
        )
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    access = AccessService()
    initial: dict[str, list[str]] = {"writer_groups": [], "reader_groups": []}
    for name, profiles in (
        ("writer_groups", ("med_patients.reception", "med_finance.finance")),
        ("reader_groups", ("med_patients.physician", "med_patients.health_professional")),
    ):
        for profile in profiles:
            group = access.profile_group(actor=request.user, profile_id=profile)
            if group is not None:
                initial[name].append(str(group.sysid))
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
                messages.success(request, gettext("Estoque configurado."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(
        request,
        "med_inventory/setup.html",
        {"organization_id": organization_id, "setup_flow": flow, "form": form, "done": False},
        status=status,
    )
