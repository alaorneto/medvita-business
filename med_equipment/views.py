"""Pages of the Equipamentos app: every read and write goes through EquipmentService and the other apps' services.

Filters go by GET with codes only; the exported files are named after the list and the date, never
a person; an attached file is named after the record's code.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_POST

from applications.med_patients.service_api import PatientService, clinic_page, clinic_today
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import forms
from .integration import ORDER_DOMAIN, PLAN_DOMAIN, STATUS_DOMAIN
from .service_api import EquipmentInput, EquipmentService, PlanInput

EXTENSIONS = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg"}


def _service() -> EquipmentService:
    return EquipmentService()


def conflict_text(error: Conflict) -> str:
    texts = {
        "stale_revision": gettext("O registro mudou desde que a página abriu. Atualize a página e tente de novo."),
        "invalid_transition": gettext("A situação do equipamento não permite esta mudança."),
        "open_order": gettext("O equipamento tem uma ordem de serviço aberta: feche-a antes."),
        "retired": gettext("O equipamento foi baixado e não muda mais."),
        "closed": gettext("A ordem de serviço já foi fechada."),
        "certificate_missing": gettext("Anexe o certificado de calibração antes de fechar a ordem como aprovada."),
        "already_set_up": gettext("Os equipamentos já foram configurados nesta organização."),
        "already_billed": gettext("A conta a pagar já foi criada."),
        "quota_exceeded": gettext("A cota de arquivos da organização acabou."),
    }
    return texts.get(error.code, gettext("A operação conflita com o estado atual."))


def cost_error_text(code: str) -> str:
    texts = {
        "supplier_inactive": gettext("O financeiro recusou a conta: o fornecedor está inativo."),
        "bill_refused": gettext("O financeiro recusou a conta."),
        "finance_forbidden": gettext(
            "Você não altera a carteira do fornecedor: peça ao financeiro para gerar a conta."
        ),
    }
    return texts.get(code, gettext("O financeiro recusou a conta (%(code)s).") % {"code": code})


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("expected_revision", ""))
    except ValueError:
        return 0


def _uuid(value: str) -> UUID | None:
    try:
        return UUID(value) if value else None
    except ValueError:
        return None


def _professionals(request: HttpRequest) -> list[Any]:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        return list(SchedulingService().professionals(actor=request.user))
    except (NotFound, Forbidden):
        return []


def _rooms(request: HttpRequest) -> list[Any]:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        return [item for item in SchedulingService().rooms(actor=request.user) if item.kind == "equipment"]
    except (NotFound, Forbidden):
        return []


def _suppliers(request: HttpRequest) -> list[Any]:
    from applications.med_finance.service_api import FinanceService

    try:
        return list(FinanceService().suppliers(actor=request.user, active=True))
    except (NotFound, Forbidden, InvalidInput):
        return []


def _categories(request: HttpRequest) -> list[Any]:
    from applications.med_finance.service_api import FinanceService

    return list(FinanceService().expense_categories(actor=request.user))


def _names(items: list[Any], attribute: str) -> dict[UUID, str]:
    return {item.sysid: getattr(item, attribute) for item in items}


# ------------------------------------------------------------------------------------ list


@require_GET
@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Equipamentos: the inventory, filterable by state, kind, place and plan state (#157)."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        return render(request, "med_equipment/empty.html", {"organization_id": organization_id})
    filters = {key: request.GET.get(key, "")[:120] for key in ("status", "kind", "location", "plan_state")}
    try:
        rows = service.list(actor=request.user, **filters)
    except InvalidInput:
        filters = dict.fromkeys(filters, "")
        rows = service.list(actor=request.user)
    today = clinic_today(actor=request.user)
    return render(
        request,
        "med_equipment/home.html",
        {
            "organization_id": organization_id,
            "book": book,
            "rows": rows,
            "filters": filters,
            "kinds": service.kinds(actor=request.user),
            "statuses": forms.Equipment.Status.choices,
            "status_domain": STATUS_DOMAIN,
            "plan_domain": PLAN_DOMAIN,
            "period": forms.PeriodForm(initial={"start": today - timedelta(days=365), "end": today}),
        },
    )


@require_POST
@clinic_page()
def export(request: HttpRequest, organization_id: UUID, kind: str) -> HttpResponse:
    """The CSV of the inventory or of the orders of a period, downloaded at once (#157); audited."""
    service = _service()
    try:
        with transaction.atomic():
            if kind == "inventory":
                made = service.export_inventory(actor=request.user)
            elif kind == "orders":
                period = forms.PeriodForm(request.POST)
                if not period.is_valid():
                    messages.error(request, gettext("Escolha o período das ordens."))
                    return redirect("med_equipment:home", organization_id)
                made = service.export_orders(actor=request.user, **period.cleaned_data)
            else:
                raise Http404
    except NotFound:
        raise Http404 from None
    except InvalidInput as error:
        messages.error(request, _errors(error))
        return redirect("med_equipment:home", organization_id)
    response = HttpResponse(made.content.encode("utf-8-sig"), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{made.filename}"'
    response["Cache-Control"] = "no-store"
    return response


# ------------------------------------------------------------------------------------ record card


def _equipment_input(form: forms.EquipmentForm) -> EquipmentInput:
    data = form.cleaned_data
    return EquipmentInput(
        name=data["name"],
        kind=data["kind"],
        manufacturer=data["manufacturer"],
        model=data["model"],
        serial_number=data["serial_number"],
        anvisa_registration=data["anvisa_registration"],
        risk_class=data["risk_class"],
        location=data["location"],
        responsible_id=_uuid(data["responsible"]),
        supplier_id=_uuid(data["supplier"]),
        room_id=_uuid(data["room"]),
        acquired_on=data["acquired_on"],
        warranty_until=data["warranty_until"],
        acquisition_value=data["acquisition_value"],
        useful_life_months=data["useful_life_months"],
        residual_value=data["residual_value"] or 0,
        notes=data["notes"],
    )


def _equipment_form(request: HttpRequest, *, initial: dict[str, Any] | None = None) -> forms.EquipmentForm:
    return forms.EquipmentForm(
        request.POST or None,
        initial=initial,
        professionals=_professionals(request),
        suppliers=_suppliers(request),
        rooms=_rooms(request),
    )


@clinic_page()
def new(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Register an equipment received (#152)."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        raise Http404 from None
    if not book.writable:
        raise Http404
    form = _equipment_form(request)
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    made = service.register(
                        actor=request.user,
                        data=_equipment_input(form),
                        idempotency_key=request.POST.get("idempotency_key", "")[:200] or "page",
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            else:
                messages.success(request, gettext("Equipamento %(code)s cadastrado.") % {"code": made.code})
                return redirect("med_equipment:detail", organization_id, made.sysid)
    import uuid

    return render(
        request,
        "med_equipment/form.html",
        {"organization_id": organization_id, "form": form, "idempotency_key": uuid.uuid4().hex, "editing": None},
        status=status,
    )


@clinic_page()
def edit(request: HttpRequest, organization_id: UUID, equipment_id: UUID) -> HttpResponse:
    """Change the record card, with CAS."""
    service = _service()
    try:
        detail = service.detail(actor=request.user, equipment_id=equipment_id)
    except NotFound:
        raise Http404 from None
    if not detail.writable:
        raise Http404
    item = detail.equipment
    initial = {
        "name": item.name,
        "kind": item.kind,
        "manufacturer": item.manufacturer,
        "model": item.model,
        "serial_number": item.serial_number,
        "anvisa_registration": item.anvisa_registration,
        "risk_class": item.risk_class,
        "location": item.location,
        "responsible": str(item.responsible_id or ""),
        "supplier": str(item.supplier_id or ""),
        "room": str(item.room_id or ""),
        "acquired_on": item.acquired_on,
        "warranty_until": item.warranty_until,
        "acquisition_value": _money(item.acquisition_value),
        "useful_life_months": item.useful_life_months,
        "residual_value": _money(item.residual_value),
        "notes": item.notes,
    }
    form = _equipment_form(request, initial=initial)
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.update(
                        actor=request.user,
                        equipment_id=equipment_id,
                        data=_equipment_input(form),
                        expected_revision=_revision(request),
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Ficha atualizada."))
                return redirect("med_equipment:detail", organization_id, equipment_id)
    return render(
        request,
        "med_equipment/form.html",
        {"organization_id": organization_id, "form": form, "editing": item},
        status=status,
    )


def _money(cents: int | None) -> str:
    if cents is None:
        return ""
    return f"{cents // 100},{cents % 100:02d}"


@require_GET
@clinic_page()
def detail(request: HttpRequest, organization_id: UUID, equipment_id: UUID) -> HttpResponse:
    """The record card: identification, timeline, plans, orders, costs, uses and files."""
    service = _service()
    try:
        found = service.detail(actor=request.user, equipment_id=equipment_id)
        files = service.attachments(actor=request.user, target="equipment", record_id=equipment_id)
    except NotFound:
        raise Http404 from None
    today = clinic_today(actor=request.user)
    uses = service.uses(actor=request.user, equipment_id=equipment_id, start=today - timedelta(days=30), end=today)
    professionals = _professionals(request)
    suppliers = _suppliers(request)
    categories = _categories(request) if found.writable else []
    return render(
        request,
        "med_equipment/detail.html",
        {
            "organization_id": organization_id,
            "detail": found,
            "item": found.equipment,
            "files": files,
            "uses": uses,
            "professional_names": _names(professionals, "display_name"),
            "supplier_names": _names(suppliers, "name"),
            "category_names": {item.code: item.label for item in _categories(request)},
            "status_form": forms.StatusForm(initial={"occurred_on": today}),
            "transitions": [
                (code, label) for code, label in forms.Equipment.Status.choices if code in found.transitions
            ],
            "plan_form": forms.PlanForm(suppliers=suppliers, initial={"starts_on": today}),
            "order_form": forms.OrderForm(plans=found.plans, suppliers=suppliers),
            "acquisition_form": forms.AcquisitionForm(
                categories=categories, initial={"due_date": today + timedelta(days=30)}
            ),
            "status_domain": STATUS_DOMAIN,
            "plan_domain": PLAN_DOMAIN,
            "order_domain": ORDER_DOMAIN,
            "cost_errors": {cost.sysid: cost_error_text(cost.error) for cost in found.costs if cost.error},
            "plan_kinds": dict(forms.MaintenancePlan.Kind.choices),
            "plan_units": dict(forms.MaintenancePlan.Unit.choices),
            "order_kinds": dict(forms.ServiceOrder.Kind.choices),
            "cost_origins": dict(forms.Cost.Origin.choices),
        },
    )


@require_POST
@clinic_page()
def action(request: HttpRequest, organization_id: UUID, equipment_id: UUID, name: str) -> HttpResponse:
    """The actions of the record card: change the state, add a plan, open an order, bill the acquisition, attach."""
    service = _service()
    back = redirect("med_equipment:detail", organization_id, equipment_id)
    try:
        with transaction.atomic():
            if name == "status":
                form = forms.StatusForm(request.POST)
                if not form.is_valid():
                    messages.error(request, gettext("Escolha a situação e a data."))
                    return back
                service.change_status(
                    actor=request.user,
                    equipment_id=equipment_id,
                    expected_revision=_revision(request),
                    **form.cleaned_data,
                )
                messages.success(request, gettext("Situação do equipamento atualizada."))
            elif name == "plan":
                form = forms.PlanForm(request.POST, suppliers=_suppliers(request))
                if not form.is_valid():
                    messages.error(request, gettext("Confira os campos do plano."))
                    return back
                data = form.cleaned_data
                service.add_plan(
                    actor=request.user,
                    equipment_id=equipment_id,
                    data=PlanInput(
                        kind=data["kind"],
                        interval=data["interval"],
                        unit=data["unit"],
                        starts_on=data["starts_on"],
                        executor=data["executor"],
                        supplier_id=_uuid(data["supplier"]),
                        notice=data["notice"],
                        description=data["description"],
                    ),
                    idempotency_key=request.POST.get("idempotency_key", "")[:200] or "plan",
                )
                messages.success(request, gettext("Plano cadastrado."))
            elif name == "order":
                detail_now = service.detail(actor=request.user, equipment_id=equipment_id)
                form = forms.OrderForm(request.POST, plans=detail_now.plans, suppliers=_suppliers(request))
                if not form.is_valid():
                    messages.error(request, gettext("Confira os campos da ordem."))
                    return back
                data = form.cleaned_data
                order = service.open_order(
                    actor=request.user,
                    equipment_id=equipment_id,
                    kind=data["kind"],
                    plan_id=_uuid(data["plan"]),
                    problem=data["problem"],
                    executor=data["executor"],
                    supplier_id=_uuid(data["supplier"]),
                    idempotency_key=request.POST.get("idempotency_key", "")[:200] or "order",
                )
                messages.success(request, gettext("Ordem %(code)s aberta.") % {"code": order.code})
                return redirect("med_equipment:order", organization_id, order.sysid)
            elif name == "acquisition":
                form = forms.AcquisitionForm(request.POST, categories=_categories(request))
                if not form.is_valid():
                    messages.error(request, gettext("Escolha a categoria e o vencimento."))
                    return back
                cost = service.record_acquisition(
                    actor=request.user,
                    equipment_id=equipment_id,
                    idempotency_key=f"acquisition-{equipment_id}",
                    **form.cleaned_data,
                )
                if cost.error:
                    messages.warning(request, cost_error_text(cost.error))
                else:
                    messages.success(request, gettext("Conta a pagar da aquisição criada."))
            elif name == "attach":
                return _attach(request, "equipment", equipment_id, back)
            else:
                raise Http404
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Você só consulta os equipamentos."))
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    return back


def _attach(request: HttpRequest, target: str, record_id: UUID, back: HttpResponse) -> HttpResponse:
    upload = request.FILES.get("file")
    extension = EXTENSIONS.get(getattr(upload, "content_type", ""), "")
    if upload is None or not extension:
        messages.error(request, gettext("Envie um PDF, PNG ou JPEG."))
        return back
    _service().attach(actor=request.user, target=target, record_id=record_id, extension=extension, stream=upload)
    messages.success(request, gettext("Arquivo anexado."))
    return back


@require_POST
@clinic_page()
def plan_action(request: HttpRequest, organization_id: UUID, equipment_id: UUID, plan_id: UUID) -> HttpResponse:
    """End a plan or take it back."""
    try:
        with transaction.atomic():
            _service().set_plan_active(
                actor=request.user,
                plan_id=plan_id,
                active=request.POST.get("active") == "1",
                expected_revision=_revision(request),
            )
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Você só consulta os equipamentos."))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    return redirect("med_equipment:detail", organization_id, equipment_id)


@require_POST
@clinic_page()
def cost_retry(request: HttpRequest, organization_id: UUID, equipment_id: UUID, cost_id: UUID) -> HttpResponse:
    """Ask the finance app again for the bill of a cost it refused."""
    try:
        with transaction.atomic():
            cost = _service().retry_bill(actor=request.user, cost_id=cost_id, expected_revision=_revision(request))
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Você só consulta os equipamentos."))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    else:
        if cost.error:
            messages.warning(request, cost_error_text(cost.error))
        else:
            messages.success(request, gettext("Conta a pagar criada."))
    return redirect("med_equipment:detail", organization_id, equipment_id)


@require_GET
@clinic_page()
def attachment(
    request: HttpRequest, organization_id: UUID, target: str, record_id: UUID, attachment_id: UUID
) -> HttpResponse:
    """To the core's authorized download of a file (it re-authorizes on every request)."""
    if target not in ("equipment", "order"):
        raise Http404
    try:
        url = _service().attachment_url(
            actor=request.user, target=target, record_id=record_id, attachment_id=attachment_id
        )
    except NotFound:
        raise Http404 from None
    return redirect(url)


# ------------------------------------------------------------------------------------ service orders


@clinic_page()
def order(request: HttpRequest, organization_id: UUID, order_id: UUID) -> HttpResponse:
    """A service order: what was asked, its files, and the close with the result (#154)."""
    service = _service()
    try:
        found = service.order(actor=request.user, order_id=order_id)
        book = service.book(actor=request.user)
    except NotFound:
        raise Http404 from None
    writable = book.writable and found.status == "open"
    categories = _categories(request) if writable else []
    today = clinic_today(actor=request.user)
    form = forms.CloseForm(
        request.POST if request.method == "POST" and request.POST.get("action") == "close" else None,
        categories=categories,
        initial={"performed_on": today, "due_date": today + timedelta(days=30)},
    )
    status = 200
    if request.method == "POST":
        if not writable:
            raise Http404
        back = redirect("med_equipment:order", organization_id, order_id)
        try:
            with transaction.atomic():
                if request.POST.get("action") == "attach":
                    return _attach(request, "order", order_id, back)
                status = 400
                if form.is_valid():
                    data = form.cleaned_data
                    service.close_order(
                        actor=request.user,
                        order_id=order_id,
                        performed_on=data["performed_on"],
                        result=data["result"],
                        restriction=data["restriction"],
                        report=data["report"],
                        parts_cost=data["parts_cost"] or 0,
                        service_cost=data["service_cost"] or 0,
                        category=data["category"],
                        due_date=data["due_date"],
                        expected_revision=_revision(request),
                    )
                    messages.success(request, gettext("Ordem %(code)s fechada e selada.") % {"code": found.code})
                    return redirect("med_equipment:detail", organization_id, found.equipment_id)
        except (NotFound, Forbidden):
            raise Http404 from None
        except InvalidInput as error:
            form.add_error(None, _errors(error))
        except Conflict as error:
            form.add_error(None, conflict_text(error))
    return render(
        request,
        "med_equipment/order.html",
        {
            "organization_id": organization_id,
            "order": found,
            "files": service.attachments(actor=request.user, target="order", record_id=order_id),
            "form": form,
            "writable": writable,
            "order_domain": ORDER_DOMAIN,
            "kinds": dict(forms.ServiceOrder.Kind.choices),
            "executors": dict(forms.MaintenancePlan.Executor.choices),
        },
        status=status,
    )


# ------------------------------------------------------------------------------------ setup


def _setup_flow(request: HttpRequest) -> Any:
    return PatientService().setup_flow(actor=request.user, current="med_equipment.book")


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "Equipamentos" of the clinic setup assistant: the book, shared with the groups chosen."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = _setup_flow(request)
    service = _service()
    if service.is_set_up(actor=request.user):
        return render(
            request, "med_equipment/setup.html", {"organization_id": organization_id, "setup_flow": flow, "done": True}
        )
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    access = AccessService()
    initial: dict[str, list[str]] = {"writer_groups": [], "reader_groups": []}
    for field, profile in (
        ("writer_groups", "med_patients.reception"),
        ("reader_groups", "med_patients.health_professional"),
        ("reader_groups", "med_patients.physician"),
    ):
        group = access.profile_group(actor=request.user, profile_id=profile)
        if group is not None:
            initial[field].append(str(group.sysid))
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
                messages.success(request, gettext("Equipamentos configurados."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(
        request,
        "med_equipment/setup.html",
        {"organization_id": organization_id, "setup_flow": flow, "form": form, "done": False},
        status=status,
    )
