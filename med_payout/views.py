"""Pages of the Repasse e rateio app: every read and write goes through PayoutService and the other apps' services.

The managers' pages need the book; "Meu repasse" shows only the actor's own statements.
"""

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
from django.views.decorators.http import require_GET, require_POST

from applications.med_patients.service_api import PatientService, clinic_page, clinic_today
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import forms
from .integration import SETTLEMENT_DOMAIN
from .models import ExpenseRule, RevenueRule
from .service_api import PayoutService, ShareInput


def _service() -> PayoutService:
    return PayoutService()


def conflict_text(error: Conflict) -> str:
    texts = {
        "stale_revision": gettext("O registro mudou desde que a página abriu. Atualize a página e tente de novo."),
        "period_closed": gettext("O período começa antes do fim do último fechamento: ele já foi fechado."),
        "already_set_up": gettext("O repasse já foi configurado nesta organização."),
        "already_billed": gettext("A conta a pagar já foi criada."),
    }
    return texts.get(error.code, gettext("A operação conflita com o estado atual."))


def bill_error_text(code: str) -> str:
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


def _suppliers(request: HttpRequest) -> list[Any]:
    from applications.med_finance.service_api import FinanceService

    try:
        return list(FinanceService().suppliers(actor=request.user, active=True))
    except (NotFound, Forbidden, InvalidInput):
        return []


def _categories(request: HttpRequest) -> list[Any]:
    from applications.med_finance.service_api import FinanceService

    return list(FinanceService().expense_categories(actor=request.user))


def _status(settlement: Any) -> str:
    if settlement.bill_id:
        return "billed"
    if settlement.error:
        return "refused"
    if settlement.balance < 0:
        return "carried"
    return "zero"


# ------------------------------------------------------------------------------------ managers


@require_GET
@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Repasse e rateio: the closings, what waits for the next one and the closing form (#56)."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        return render(request, "med_payout/empty.html", {"organization_id": organization_id})
    closings = service.closings(actor=request.user)
    today = clinic_today(actor=request.user)
    start = closings[0].end + timedelta(days=1) if closings else today.replace(day=1) - timedelta(days=1)
    start = start.replace(day=1) if not closings else start
    end = today - timedelta(days=1)
    return render(
        request,
        "med_payout/home.html",
        {
            "organization_id": organization_id,
            "book": book,
            "closings": closings,
            "pending": service.pending(actor=request.user),
            "form": forms.CloseForm(
                initial={"start": start, "end": max(start, end), "due_date": today + timedelta(days=5)}
            ),
            "idempotency_key": uuid.uuid4().hex,
        },
    )


@require_POST
@clinic_page()
def close(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Close a period; the closing page shows each one's balance and bill."""
    form = forms.CloseForm(request.POST)
    if not form.is_valid():
        messages.error(request, gettext("Informe o período e o vencimento."))
        return redirect("med_payout:home", organization_id)
    try:
        with transaction.atomic():
            made = _service().close_period(
                actor=request.user,
                idempotency_key=request.POST.get("idempotency_key", "")[:200] or "page",
                **form.cleaned_data,
            )
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Você só consulta o repasse."))
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    else:
        messages.success(request, gettext("Período %(code)s fechado e selado.") % {"code": made.closing.code})
        return redirect("med_payout:closing", organization_id, made.closing.sysid)
    return redirect("med_payout:home", organization_id)


@require_GET
@clinic_page()
def closing(request: HttpRequest, organization_id: UUID, closing_id: UUID) -> HttpResponse:
    """A closing: each member's revenue, expenses, balance and bill."""
    service = _service()
    try:
        found = service.closing(actor=request.user, closing_id=closing_id)
        book = service.book(actor=request.user)
        members = {item.sysid: item for item in service.members(actor=request.user)}
    except NotFound:
        raise Http404 from None
    rows = [
        {
            "settlement": item,
            "member": members.get(item.member_id),
            "status": _status(item),
            "error": bill_error_text(item.error) if item.error else "",
        }
        for item in found.settlements
    ]
    return render(
        request,
        "med_payout/closing.html",
        {
            "organization_id": organization_id,
            "closing": found.closing,
            "rows": rows,
            "writable": book.writable,
            "domain": SETTLEMENT_DOMAIN,
            "due_date": clinic_today(actor=request.user) + timedelta(days=5),
        },
    )


@require_POST
@clinic_page()
def retry(request: HttpRequest, organization_id: UUID, closing_id: UUID, settlement_id: UUID) -> HttpResponse:
    form = forms.CloseForm({"start": "2000-01-01", "end": "2000-01-01", "due_date": request.POST.get("due_date", "")})
    if not form.is_valid():
        messages.error(request, gettext("Informe o vencimento."))
        return redirect("med_payout:closing", organization_id, closing_id)
    try:
        with transaction.atomic():
            found = _service().retry_bill(
                actor=request.user,
                settlement_id=settlement_id,
                due_date=form.cleaned_data["due_date"],
                expected_revision=_revision(request),
            )
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Você só consulta o repasse."))
    except (InvalidInput, Conflict) as error:
        messages.error(request, _errors(error) if isinstance(error, InvalidInput) else conflict_text(error))
    else:
        if found.error:
            messages.warning(request, bill_error_text(found.error))
        else:
            messages.success(request, gettext("Conta a pagar criada."))
    return redirect("med_payout:closing", organization_id, closing_id)


def _rules_context(request: HttpRequest, service: PayoutService) -> dict[str, Any]:
    members = list(service.members(actor=request.user))
    groups = list(service.groups(actor=request.user))
    equipment = list(service.equipment_options(actor=request.user))
    professionals = _professionals(request)
    categories = _categories(request)
    names = {item.sysid: item.professional_name for item in members}
    return {
        "members": members,
        "groups": [{"group": item, "names": [names.get(key, "") for key in item.member_ids]} for item in groups],
        "revenue_rules": service.revenue_rules(actor=request.user),
        "expense_rules": service.expense_rules(actor=request.user),
        "member_names": names,
        "professional_names": {item.sysid: item.display_name for item in professionals},
        "group_names": {item.sysid: item.name for item in groups},
        "category_names": {item.code: item.label for item in categories},
        "member_form": forms.MemberForm(professionals=professionals, suppliers=_suppliers(request)),
        "group_form": forms.GroupForm(members=members),
        "revenue_form": forms.RevenueRuleForm(
            professionals=professionals,
            members=members,
            equipment=equipment,
            initial={"starts_on": clinic_today(actor=request.user)},
        ),
        "expense_form": forms.ExpenseRuleForm(
            categories=categories,
            groups=groups,
            members=members,
            equipment=equipment,
            initial={"starts_on": clinic_today(actor=request.user)},
        ),
        "equipment_on": bool(equipment) or service.equipment_enabled(actor=request.user),
        "basis_labels": dict(RevenueRule.Basis.choices),
        "method_labels": dict(ExpenseRule.Method.choices),
        "idempotency_key": uuid.uuid4().hex,
    }


@clinic_page()
def rules_page(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Who takes part, the groups and the rules of revenue and expenses (#55, #158, #159)."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        raise Http404 from None
    if request.method == "POST":
        if not book.writable:
            raise Http404
        return _rules_post(request, organization_id, service)
    context = {"organization_id": organization_id, "book": book} | _rules_context(request, service)
    return render(request, "med_payout/rules.html", context)


def _rules_post(request: HttpRequest, organization_id: UUID, service: PayoutService) -> HttpResponse:
    action = request.POST.get("action", "")
    key = request.POST.get("idempotency_key", "")[:190] or "page"
    back = redirect("med_payout:rules", organization_id)
    try:
        with transaction.atomic():
            if action == "member":
                form = forms.MemberForm(
                    request.POST, professionals=_professionals(request), suppliers=_suppliers(request)
                )
                if not form.is_valid():
                    messages.error(request, gettext("Escolha o profissional e o fornecedor."))
                    return back
                service.add_member(
                    actor=request.user,
                    professional_id=UUID(form.cleaned_data["professional"]),
                    supplier_id=UUID(form.cleaned_data["supplier"]),
                    idempotency_key=f"member-{key}",
                )
                messages.success(request, gettext("Profissional incluído no repasse."))
            elif action == "group":
                form = forms.GroupForm(request.POST, members=service.members(actor=request.user))
                if not form.is_valid():
                    messages.error(request, gettext("Informe o nome e os profissionais do grupo."))
                    return back
                service.save_group(
                    actor=request.user,
                    name=form.cleaned_data["name"],
                    member_ids=tuple(UUID(item) for item in form.cleaned_data["members"]),
                    idempotency_key=f"group-{key}",
                )
                messages.success(request, gettext("Grupo de partilha criado."))
            elif action == "revenue":
                form = forms.RevenueRuleForm(
                    request.POST,
                    professionals=_professionals(request),
                    members=service.members(actor=request.user),
                    equipment=service.equipment_options(actor=request.user),
                )
                if not form.is_valid():
                    messages.error(request, gettext("Confira os campos da regra de receita."))
                    return back
                data = form.cleaned_data
                service.add_revenue_rule(
                    actor=request.user,
                    professional_id=UUID(data["professional"]),
                    item_code=data["item_code"],
                    equipment_id=_uuid(data.get("equipment", "")),
                    basis=data["basis"],
                    starts_on=data["starts_on"],
                    ends_on=data["ends_on"],
                    shares=tuple(ShareInput(UUID(member), kind, value) for member, kind, value in form.shares()),
                    idempotency_key=f"revenue-{key}",
                )
                messages.success(request, gettext("Regra de receita cadastrada."))
            elif action == "expense":
                form = forms.ExpenseRuleForm(
                    request.POST,
                    categories=_categories(request),
                    groups=service.groups(actor=request.user),
                    members=service.members(actor=request.user),
                    equipment=service.equipment_options(actor=request.user),
                )
                if not form.is_valid():
                    messages.error(request, gettext("Confira os campos da regra de despesa."))
                    return back
                data = form.cleaned_data
                service.add_expense_rule(
                    actor=request.user,
                    group_id=UUID(data["group"]),
                    category=data["category"],
                    method=data["method"],
                    equipment_id=_uuid(data.get("equipment", "")),
                    starts_on=data["starts_on"],
                    ends_on=data["ends_on"],
                    shares=tuple((UUID(member), value) for member, value in form.percents()),
                    idempotency_key=f"expense-{key}",
                )
                messages.success(request, gettext("Regra de despesa cadastrada."))
            elif action == "end":
                service.end_rule(
                    actor=request.user,
                    rule_id=UUID(request.POST.get("rule_id", "")),
                    ends_on=None,
                    expected_revision=_revision(request),
                )
                messages.success(request, gettext("Regra encerrada."))
            else:
                raise Http404
    except (ValueError, NotFound):
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Você só consulta o repasse."))
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    return back


# ------------------------------------------------------------------------------------ the professional


@require_GET
@clinic_page()
def mine(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Meu repasse: the actor's own statements (#58)."""
    return render(
        request,
        "med_payout/mine.html",
        {"organization_id": organization_id, "statements": _service().my_statements(actor=request.user)},
    )


@clinic_page()
def statement(request: HttpRequest, organization_id: UUID, statement_id: UUID) -> HttpResponse:
    """One statement of the actor, with its breakdown and its PDF."""
    from skeleton.service_api.documents import DocumentService

    service = _service()
    try:
        found = service.statement(actor=request.user, statement_id=statement_id)
    except NotFound:
        raise Http404 from None
    if request.method == "POST":
        with transaction.atomic():
            service.statement_pdf(actor=request.user, statement_id=statement_id)
        messages.success(request, gettext("O PDF está sendo gerado; ele aparece aqui em instantes."))
        return redirect("med_payout:statement", organization_id, statement_id)
    documents = (
        DocumentService()
        .list_for_record(actor=request.user, table_key="med_payout.statement", record_id=statement_id)
        .items
    )
    document = documents[0] if documents else None
    equipment_on = service.equipment_enabled(actor=request.user)
    return render(
        request,
        "med_payout/statement.html",
        {
            "organization_id": organization_id,
            "statement": found,
            "revenue": [line for line in found.lines if line[0] == "revenue"],
            "expense": [line for line in found.lines if line[0] == "expense"],
            "equipment": [line for line in found.lines if line[0] == "equipment"] if equipment_on else [],
            "document": document,
            "download": (
                DocumentService().download_url(actor=request.user, document_id=document.sysid)
                if document is not None and document.state == "available"
                else ""
            ),
        },
    )


# ------------------------------------------------------------------------------------ setup


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "Repasse e rateio" of the clinic setup assistant: the book, given to the managers' groups."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = PatientService().setup_flow(actor=request.user, current="med_payout.book")
    service = _service()
    if service.is_set_up(actor=request.user):
        return render(
            request, "med_payout/setup.html", {"organization_id": organization_id, "setup_flow": flow, "done": True}
        )
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    access = AccessService()
    initial = []
    for profile in ("med_finance.finance", "med_patients.clinic_admin"):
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
                messages.success(request, gettext("Repasse configurado."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(
        request,
        "med_payout/setup.html",
        {"organization_id": organization_id, "setup_flow": flow, "form": form, "done": False},
        status=status,
    )
