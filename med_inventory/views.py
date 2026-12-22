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
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy, ngettext
from django.views.decorators.http import require_GET

from applications.med_patients.service_api import PatientService, clinic_page, clinic_today
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import forms
from .integration import BALANCE_DOMAIN, COUNT_DOMAIN, ITEM_DOMAIN
from .service_api import InventoryService, text_quantity

PARTS = ("items", "locations", "minimums")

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
        "preview_changed": gettext(
            "A contagem ou o saldo mudou desde que esta página abriu. Confira as diferenças de novo."
        ),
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


def _can_set_up(request: HttpRequest) -> bool:
    from skeleton.service_api.access import AccessService

    return "access.manage" in AccessService().capabilities(actor=request.user)


def _trail(organization_id: UUID, *links: tuple[str, str]) -> list[dict[str, str]]:
    first = {"label": gettext("Estoque"), "url": reverse("med_inventory:home", args=(organization_id,))}
    return [first, *({"label": label, "url": url} if url else {"label": label} for label, url in links)]


def _amount(value: Any, unit: str) -> str:
    return f"{text_quantity(value).replace('.', ',')} {unit}"


def _level(request: HttpRequest, item: Any, location: Any) -> tuple[str, str]:
    """How much of the item the location has, beside its minimum, and the state of it."""
    rows = _service().stock(actor=request.user, item_id=item.sysid, location_id=location.sysid if location else None)
    left = sum((row.quantity for row in rows), start=0)
    states = [row.state for row in rows]
    state = next((name for name in ("negative", "expired", "below_minimum", "expiring") if name in states), "ok")
    minimum = next((row.minimum for row in rows if row.minimum), None) if location else None
    if minimum:
        text = gettext("há %(left)s e o mínimo é %(minimum)s") % {
            "left": _amount(left, item.unit),
            "minimum": _amount(minimum, item.unit),
        }
    else:
        text = gettext("há %(left)s") % {"left": _amount(left, item.unit)}
    return text, state if rows else ""


def _chosen(request: HttpRequest, items: list[Any], locations: list[Any]) -> tuple[Any, Any]:
    """The item and the location a link of the list brought, when the form offers them."""
    item, location = _uuid(request.GET.get("item")), _uuid(request.GET.get("location"))
    return (
        next((row for row in items if row.sysid == item), None),
        next((row for row in locations if row.sysid == location), None),
    )


def _suppliers(request: HttpRequest) -> list[Any]:
    from applications.med_finance.service_api import FinanceService

    try:
        return list(FinanceService().suppliers(actor=request.user, active=True))
    except (NotFound, Forbidden, InvalidInput):
        return []


def _categories(request: HttpRequest) -> list[Any]:
    from applications.med_finance.service_api import FinanceService

    return list(FinanceService().expense_categories(actor=request.user))


@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Estoque by urgency: what expired and what is missing first, each with its next step (#232).

    The search goes by POST and filters the same list; the state and the location go by GET.
    """
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        return render(
            request,
            "med_inventory/empty.html",
            {"organization_id": organization_id, "can_set_up": _can_set_up(request)},
        )
    locations = service.locations(actor=request.user)
    current = _uuid(request.GET.get("location"))
    if current is not None and current not in {row.sysid for row in locations}:
        current = None
    state = request.GET.get("state", "")[:20]
    term = request.POST.get("q", "").strip()[:100] if request.method == "POST" else ""
    try:
        board = service.board(actor=request.user, state=state, query=term, location_id=current)
    except InvalidInput as error:
        if "query" in error.errors:
            messages.error(request, _errors(error))
            term = ""
        else:
            state = ""
        board = service.board(actor=request.user, state=state, query=term, location_id=current)

    def address(value: str) -> str:
        from urllib.parse import urlencode

        return "?" + urlencode({k: v for k, v in (("state", value), ("location", str(current or ""))) if v})

    chips = [
        {"label": gettext("Todos"), "url": address(""), "current": not state, "count": None},
        {
            "label": gettext("Abaixo do mínimo"),
            "url": address("below"),
            "current": state == "below",
            "count": board.below_minimum,
        },
        {
            "label": gettext("Vencidos"),
            "url": address("expired"),
            "current": state == "expired",
            "count": board.expired,
        },
    ]
    return render(
        request,
        "med_inventory/home.html",
        {
            "organization_id": organization_id,
            "book": book,
            "locations": locations,
            "current": current,
            "state": state,
            "search_term": term,
            "chips": chips,
            "rows": board.rows,
            "balance_domain": BALANCE_DOMAIN,
        },
    )


@clinic_page()
def catalog(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Itens e locais: the items, the locations and the minimums, one tab at a time (#232)."""
    service = _service()
    book = _book(request)
    part = request.GET.get("part", "")
    part = part if part in PARTS else "items"
    bound: dict[str, Any] = {}
    if request.method == "POST":
        if not book.writable:
            raise Http404
        action = request.POST.get("action", "")
        part = {
            "add_item": "items",
            "toggle_item": "items",
            "add_location": "locations",
            "toggle_location": "locations",
            "set_minimum": "minimums",
        }.get(action, "")
        if not part:
            raise Http404
        key = request.POST.get("idempotency_key", "")[:180] or "page"
        form: Any = None
        try:
            with transaction.atomic():
                if action == "add_item":
                    form = bound["items"] = forms.ItemForm(request.POST)
                    if form.is_valid():
                        made = service.add_item(actor=request.user, idempotency_key=f"item-{key}", **form.cleaned_data)
                        messages.success(
                            request,
                            gettext("%(name)s cadastrado como %(code)s.") % {"name": made.name, "code": made.code},
                        )
                elif action == "add_location":
                    form = bound["locations"] = forms.LocationForm(request.POST)
                    if form.is_valid():
                        service.add_location(
                            actor=request.user, name=form.cleaned_data["name"], idempotency_key=f"location-{key}"
                        )
                        messages.success(request, gettext("Local cadastrado."))
                elif action == "set_minimum":
                    form = bound["minimums"] = forms.MinimumForm(
                        request.POST,
                        items=service.items(actor=request.user),
                        locations=service.locations(actor=request.user),
                    )
                    if form.is_valid():
                        service.set_minimum(
                            actor=request.user,
                            item_id=UUID(form.cleaned_data["item"]),
                            location_id=UUID(form.cleaned_data["location"]),
                            quantity=form.cleaned_data["quantity"],
                        )
                        messages.success(request, gettext("Mínimo gravado."))
                else:
                    target = _uuid(request.POST.get("target"))
                    if target is None:
                        raise Http404
                    change = {"active": request.POST.get("active") == "1", "expected_revision": _revision(request)}
                    if action == "toggle_item":
                        service.set_item_active(actor=request.user, item_id=target, **change)
                    else:
                        service.set_location_active(actor=request.user, location_id=target, **change)
        except NotFound:
            raise Http404 from None
        except InvalidInput as error:
            if form is None:
                _fail(request, error)
            else:
                form.add_error(None, _errors(error))
        except (Conflict, Forbidden) as error:
            _fail(request, error)
        if form is None or form.is_valid():
            return redirect(f"{reverse('med_inventory:catalog', args=(organization_id,))}?part={part}")
    context: dict[str, Any] = {
        "organization_id": organization_id,
        "book": book,
        "part": part,
        "part_template": f"med_inventory/_part_{part}.html",
        "parts": [
            {"label": label, "url": f"?part={name}", "current": name == part}
            for name, label in zip(PARTS, (gettext("Itens"), gettext("Locais"), gettext("Mínimos")), strict=True)
        ],
        "breadcrumbs": _trail(organization_id, (gettext("Itens e locais"), "")),
        "idempotency_key": request.POST.get("idempotency_key") or uuid.uuid4().hex,
        "item_domain": ITEM_DOMAIN,
    }
    if part == "items":
        context |= {"items": service.items(actor=request.user), "form": bound.get(part) or forms.ItemForm()}
    elif part == "locations":
        context |= {"locations": service.locations(actor=request.user), "form": bound.get(part) or forms.LocationForm()}
    else:
        items, locations = _active(request)
        context |= {
            "minimums": service.minimums(actor=request.user),
            "can_set": bool(items and locations),
            "form": bound.get(part)
            or forms.MinimumForm(items=items, locations=locations, initial={"item": request.GET.get("item", "")}),
        }
    return render(request, "med_inventory/catalog.html", context, status=400 if bound else 200)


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
    item, location = _chosen(request, items, locations)
    form = forms.PurchaseForm(
        request.POST or None,
        items=items,
        locations=locations,
        suppliers=_suppliers(request),
        categories=_categories(request),
        initial={
            "occurred_on": today,
            "due_date": today,
            "item": str(item.sysid) if item else "",
            "location": str(location.sysid) if location else "",
        },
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
            "title": gettext("Registrar entrada"),
            "description": f"{item.name} · {_level(request, item, location)[0]}."
            if item
            else gettext("O que chegou soma ao saldo do local e cria a conta a pagar do fornecedor."),
            "breadcrumbs": _trail(organization_id, (gettext("Registrar entrada"), "")),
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
    item, location = _chosen(request, items, locations)
    initial: dict[str, Any] = {
        "occurred_on": clinic_today(actor=request.user),
        "item": str(item.sysid) if item else "",
        "location": str(location.sysid) if location else "",
    }
    lot = _uuid(request.GET.get("lot"))
    if item and location and lot:
        found = service.stock(actor=request.user, item_id=item.sysid, location_id=location.sysid)
        row = next((row for row in found if row.lot_id == lot), None)
        if row is not None:
            initial["lot"] = str(lot)
            if row.state == "expired":  # The next step of an expired lot is to throw it away.
                initial |= {
                    "quantity": text_quantity(-row.quantity).replace(".", ","),
                    "reason": gettext("Descarte de lote vencido"),
                }
    form = forms.AdjustmentForm(request.POST or None, items=items, locations=locations, lots=lots, initial=initial)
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
            "title": gettext("Registrar ajuste"),
            "description": f"{item.name} · {_level(request, item, location)[0]}."
            if item
            else gettext("Perda, quebra, descarte de vencido ou correção, sempre com o motivo."),
            "breadcrumbs": _trail(organization_id, (gettext("Registrar ajuste"), "")),
            "idempotency_key": request.POST.get("idempotency_key") or uuid.uuid4().hex,
        },
        status=status,
    )


@require_GET
@clinic_page()
def movements(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The statement of an item, the latest movement first, with the balance after each (#232)."""
    service = _service()
    book = _book(request)
    item_id = _uuid(request.GET.get("item"))
    if item_id is None:
        raise Http404
    try:
        item = next(row for row in service.items(actor=request.user) if row.sysid == item_id)
        locations = service.locations(actor=request.user)
        location = next((row for row in locations if str(row.sysid) == request.GET.get("location")), None)
        rows = service.movements(
            actor=request.user, item_id=item_id, location_id=location.sysid if location else None, limit=200
        )
    except (StopIteration, NotFound):
        raise Http404 from None
    level, state = _level(request, item, location)
    return render(
        request,
        "med_inventory/movements.html",
        {
            "organization_id": organization_id,
            "item": item,
            "rows": rows,
            "book": book,
            "location": location,
            "locations": locations,
            "level": level,
            "state": state,
            "balance_domain": BALANCE_DOMAIN,
            "breadcrumbs": _trail(organization_id, (item.name, "")),
            "location_names": {row.sysid: row.name for row in locations},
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
            "breadcrumbs": _trail(organization_id, (gettext("Inventários"), "")),
        },
    )


def _counts_trail(organization_id: UUID, *links: tuple[str, str]) -> list[dict[str, str]]:
    counts_url = reverse("med_inventory:counts", args=(organization_id,))
    return _trail(organization_id, (gettext("Inventários"), counts_url), *links)


@clinic_page()
def count(request: HttpRequest, organization_id: UUID, count_id: UUID) -> HttpResponse:
    """A count: what was counted on each line, then the review of what the closing does (#232)."""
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
                service.record_counted(actor=request.user, count_id=count_id, counted=counted)
        except (InvalidInput, Conflict, Forbidden) as error:
            _fail(request, error)
            return redirect("med_inventory:count", organization_id, count_id)
        if request.POST.get("action") == "review":
            return redirect("med_inventory:close_count", organization_id, count_id)
        messages.success(request, gettext("Contagem gravada."))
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
            "breadcrumbs": _counts_trail(organization_id, (found.code, "")),
        },
    )


@clinic_page()
def close_count(request: HttpRequest, organization_id: UUID, count_id: UUID) -> HttpResponse:
    """The review of a count: the adjustment of each line, then the closing of exactly those numbers (#232)."""
    service = _service()
    _book(request, write=True)
    page = redirect("med_inventory:count", organization_id, count_id)
    if request.method == "POST":
        try:
            with transaction.atomic():
                service.close_count(
                    actor=request.user,
                    count_id=count_id,
                    expected_revision=_revision(request),
                    expected_digest=request.POST.get("digest", "")[:64],
                )
        except NotFound:
            raise Http404 from None
        except (InvalidInput, Conflict, Forbidden) as error:
            _fail(request, error)
            if isinstance(error, Conflict) and error.code in ("preview_changed", "stale_revision"):
                return redirect("med_inventory:close_count", organization_id, count_id)
        else:
            messages.success(request, gettext("Inventário fechado; as diferenças viraram ajustes."))
        return page
    try:
        preview = service.preview_close(actor=request.user, count_id=count_id)
    except (NotFound, Forbidden):
        raise Http404 from None
    except Conflict as error:
        _fail(request, error)
        return page
    changed = sum(line.difference != 0 for line in preview.lines)
    consequences = [
        ngettext("%(count)d ajuste entra no estoque.", "%(count)d ajustes entram no estoque.", changed)
        % {"count": changed}
        if changed
        else gettext("Nenhum ajuste: tudo o que foi contado bate com o sistema.")
    ]
    if preview.uncounted:
        consequences.append(
            ngettext(
                "%(count)d linha sem contagem fica como está.",
                "%(count)d linhas sem contagem ficam como estão.",
                preview.uncounted,
            )
            % {"count": preview.uncounted}
        )
    consequences.append(gettext("O inventário é selado: a correção depois disso é um ajuste novo."))
    names = {row.sysid: row.name for row in service.locations(actor=request.user)}
    code = preview.count.code
    return render(
        request,
        "med_inventory/count_close.html",
        {
            "organization_id": organization_id,
            "preview": preview,
            "count": preview.count,
            "location": names.get(preview.count.location_id, ""),
            "consequences": consequences,
            "reversible": False,
            "breadcrumbs": _counts_trail(
                organization_id,
                (code, reverse("med_inventory:count", args=(organization_id, count_id))),
                (gettext("Fechar"), ""),
            ),
        },
    )


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The optional step "Estoque" of the clinic setup assistant: the book, given to the reception and the finance."""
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
                return redirect("med_inventory:home", organization_id)
    return render(
        request,
        "med_inventory/setup.html",
        {"organization_id": organization_id, "setup_flow": flow, "form": form, "done": False},
        status=status,
    )
