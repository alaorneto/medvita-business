"""Pages of the Repasse e rateio app: every read and write goes through PayoutService and the other apps' services.

The managers' pages need the book; "Meu repasse" shows only the actor's own statements.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext, ngettext
from django.views.decorators.http import require_GET, require_POST

from applications.med_patients.service_api import PatientService, clinic_page, clinic_today
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.web.confirm import Confirmation, confirmation_step
from skeleton.web.fragments import render_fragment

from . import forms
from .integration import BILL_DOMAIN
from .models import ExpenseRule
from .service_api import PayoutService, ShareInput


def _service() -> PayoutService:
    return PayoutService()


def conflict_text(error: Conflict) -> str:
    texts = {
        "stale_revision": gettext("O registro mudou desde que a página abriu. Atualize a página e tente de novo."),
        "period_closed": gettext("O período começa antes do fim do último fechamento: ele já foi fechado."),
        "already_set_up": gettext("O repasse já foi configurado nesta organização."),
        "already_billed": gettext("A conta a pagar já foi criada."),
        "preview_changed": gettext(
            "Os valores mudaram desde a conferência: entrou um pagamento, um estorno ou uma regra. Confira de novo."
        ),
    }
    return texts.get(error.code, gettext("A operação conflita com o estado atual."))


def bill_error_text(code: str) -> str:
    texts = {
        "supplier_inactive": gettext("O fornecedor dele está inativo. Ative o cadastro e tente de novo."),
        "bill_refused": gettext("O financeiro recusou a conta. Confira o fornecedor e tente de novo."),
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


def _parse_day(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise Http404 from None


def _can_set_up(request: HttpRequest) -> bool:
    from skeleton.service_api.access import AccessService

    return "access.manage" in AccessService().capabilities(actor=request.user)


def month_name(start: date, end: date, today: date) -> str:
    """ "novembro" for a whole month, "novembro de 2025" in another year; the days for any other period."""
    from django.utils.formats import date_format

    whole = start.day == 1 and end == (start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    if not whole:
        return f"{start:%d/%m} a {end:%d/%m/%Y}"
    return date_format(start, "F" if start.year == today.year else r"F \d\e Y").lower()


# ------------------------------------------------------------------------------------ managers


@require_GET
@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Repasse › Fechamentos: the period to close, already filled, and the closed ones (#56, #232)."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        return render(
            request,
            "med_payout/empty.html",
            {"organization_id": organization_id, "can_set_up": _can_set_up(request)},
        )
    summaries = service.closing_summaries(actor=request.user)
    today = clinic_today(actor=request.user)
    yesterday = today - timedelta(days=1)
    start = (
        summaries[0].closing.end + timedelta(days=1)
        if summaries
        else (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    )
    form = forms.CloseForm(
        initial={"start": start, "end": max(start, yesterday), "due_date": today + timedelta(days=5)}
    )
    if summaries:
        form.fields["start"].help_text = gettext("Dia seguinte ao último fechamento")
    return render(
        request,
        "med_payout/home.html",
        {
            "organization_id": organization_id,
            "section": "closings",
            "book": book,
            "summaries": summaries,
            "pending": service.pending(actor=request.user),
            # Closed up to yesterday: the next period starts today and is closed from tomorrow on.
            "closed_up_to_date": start > yesterday,
            "form": form,
            "bill_domain": BILL_DOMAIN,
        },
    )


def _close_dates(request: HttpRequest) -> dict[str, str]:
    return {name: request.POST.get(name, "")[:10] for name in ("start", "end", "due_date")}


@clinic_page()
def close(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The check of a period before closing it, with what changes; the POST closes it once (#232).

    The amounts read every payment of the period, so they load in a region of their own
    (``close_preview``), which carries the form: its digest is what the person saw, and its key
    makes a second click find the closing already made.
    """
    service = _service()
    try:
        writable = service.book(actor=request.user).writable
    except NotFound:
        raise Http404 from None
    if not writable:
        raise Http404
    if request.method == "POST":
        return _close_now(request, organization_id, service)
    form = forms.CloseForm(request.GET)
    if not form.is_valid():
        messages.error(request, gettext("Informe o período e o vencimento."))
        return redirect("med_payout:home", organization_id)
    dates = form.cleaned_data
    return render(
        request,
        "med_payout/close.html",
        {
            "organization_id": organization_id,
            "section": "closings",
            "dates": dates,
            "region": [dates[name].isoformat() for name in ("start", "end", "due_date")],
        },
    )


def _close_now(request: HttpRequest, organization_id: UUID, service: PayoutService) -> HttpResponse:
    form = forms.CloseForm(request.POST)
    digest = request.POST.get("digest", "")[:64]
    if not form.is_valid() or not digest:
        messages.error(request, gettext("Confira os valores do período antes de fechar."))
        return redirect("med_payout:home", organization_id)
    try:
        with transaction.atomic():
            made = service.close_period(
                actor=request.user,
                idempotency_key=request.POST.get("idempotency_key", "")[:200] or f"page-{digest}",
                expected_digest=digest,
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
        if error.code == "preview_changed":
            from urllib.parse import urlencode

            return redirect(
                f"{reverse('med_payout:close', args=(organization_id,))}?{urlencode(_close_dates(request))}"
            )
    else:
        messages.success(request, gettext("Período %(code)s fechado e selado.") % {"code": made.closing.code})
        return redirect("med_payout:closing", organization_id, made.closing.sysid)
    return redirect("med_payout:home", organization_id)


@require_GET
@clinic_page()
def close_preview(request: HttpRequest, organization_id: UUID, start: str, end: str, due: str) -> HttpResponse:
    """The region of ``close``: each one's amounts, what changes and the button that closes."""
    service = _service()
    due_date = _parse_day(due)
    error, preview, rows, consequences = "", None, [], []
    try:
        preview = service.preview_period(actor=request.user, start=_parse_day(start), end=_parse_day(end))
        names = {item.sysid: item.professional_name for item in service.members(actor=request.user)}
    except (NotFound, Forbidden):
        raise Http404 from None
    except InvalidInput as problem:
        error = _errors(problem)
    except Conflict as problem:
        error = conflict_text(problem)
    if preview is not None:
        rows = [{"row": item, "name": names.get(item.member_id, "")} for item in preview.rows]
        consequences = [gettext("O período fica selado e não muda mais.")]
        if preview.bill_count:
            consequences.append(
                ngettext(
                    "%(count)d conta a pagar é criada, com vencimento em %(day)s.",
                    "%(count)d contas a pagar são criadas, com vencimento em %(day)s.",
                    preview.bill_count,
                )
                % {"count": preview.bill_count, "day": f"{due_date:%d/%m/%Y}"}
            )
        if any(item.balance < 0 for item in preview.rows):
            consequences.append(gettext("O saldo negativo vai para o período seguinte, sem conta."))
        consequences.append(gettext("O que mudar depois entra no período seguinte."))
    return render_fragment(
        request,
        "med_payout/_close_preview.html",
        {
            "organization_id": organization_id,
            "preview": preview,
            "rows": rows,
            "error": error,
            "consequences": consequences,
            "due_date": due_date,
            "idempotency_key": uuid.uuid4().hex,
        },
        title=gettext("Fechar o repasse"),
        back_url=reverse("med_payout:home", args=(organization_id,)),
    )


@require_GET
@clinic_page()
def closing(request: HttpRequest, organization_id: UUID, closing_id: UUID) -> HttpResponse:
    """A closing: each one's amounts by the names of the check, with the way to the bill (#232)."""
    service = _service()
    try:
        found = service.closing(actor=request.user, closing_id=closing_id)
        states = dict(service.bill_states(actor=request.user, closing_id=closing_id))
        book = service.book(actor=request.user)
        members = {item.sysid: item for item in service.members(actor=request.user)}
    except NotFound:
        raise Http404 from None
    rows = [
        {
            "settlement": item,
            "name": members[item.member_id].professional_name if item.member_id in members else "",
            "state": states.get(item.sysid, "") or ("carried" if item.balance < 0 else "zero"),
            "error": bill_error_text(item.error) if item.error else "",
        }
        for item in found.settlements
    ]
    return render(
        request,
        "med_payout/closing.html",
        {
            "organization_id": organization_id,
            "section": "closings",
            "closing": found.closing,
            "shared": sum(item.revenue for item in found.settlements),
            "rows": rows,
            "refused": [row for row in rows if row["state"] == "refused"],
            "writable": book.writable,
            "bill_domain": BILL_DOMAIN,
            "due_date": clinic_today(actor=request.user) + timedelta(days=5),
        },
    )


@require_POST
@clinic_page()
def retry(request: HttpRequest, organization_id: UUID, closing_id: UUID, settlement_id: UUID) -> HttpResponse:
    form = forms.DueForm(request.POST)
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


# ------------------------------------------------------------------------------------ people and rules

PARTS = ("revenue", "people", "groups", "expense")


def _part_labels() -> dict[str, str]:
    return {
        "revenue": gettext("Receita"),
        "people": gettext("Profissionais"),
        "groups": gettext("Grupos"),
        "expense": gettext("Despesa"),
    }


def _part_url(organization_id: UUID, part: str) -> str:
    base = reverse("med_payout:rules", args=(organization_id,))
    return base if part == PARTS[0] else f"{base}?part={part}"


def _part_form(request: HttpRequest, service: PayoutService, part: str, data: Any = None) -> Any:
    """The form of the part shown, with only the choices it needs."""
    today = clinic_today(actor=request.user)
    if part == "people":
        return forms.MemberForm(data, professionals=_professionals(request), suppliers=_suppliers(request))
    members = service.members(actor=request.user)
    if part == "groups":
        return forms.GroupForm(data, members=members)
    equipment = service.equipment_options(actor=request.user)
    if part == "expense":
        return forms.ExpenseRuleForm(
            data,
            categories=_categories(request),
            groups=service.groups(actor=request.user),
            members=members,
            equipment=equipment,
            initial={"starts_on": today},
        )
    return forms.RevenueRuleForm(
        data,
        professionals=_professionals(request),
        members=members,
        equipment=equipment,
        rows=_rows(data),
        initial={"starts_on": today},
    )


def _rows(data: Any) -> int:
    """How many beneficiaries the revenue form shows: what was sent, and one more for "Acrescentar quem recebe"."""
    if data is None:
        return 1
    try:
        rows = int(data.get("rows", "1"))
    except ValueError:
        rows = 1
    return max(1, min(rows + (1 if "add_row" in data else 0), forms.REVENUE_ROWS))


@clinic_page()
def rules_page(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Repasse › Profissionais e regras: one part at a time, each with its own button (#55, #158, #159, #232)."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        raise Http404 from None
    part = request.GET.get("part", "")
    part = part if part in PARTS else PARTS[0]
    if request.method != "POST":
        return _rules_render(request, organization_id, service, book, part, None)
    if not book.writable:
        raise Http404
    if "add_row" in request.POST:
        form = _part_form(request, service, "revenue", request.POST)
        form.not_checked()
        return _rules_render(request, organization_id, service, book, "revenue", form)
    form = _part_form(request, service, part, request.POST)
    if form.is_valid():
        try:
            with transaction.atomic():
                text = _save_part(request, service, part, form)
        except NotFound:
            raise Http404 from None
        except Forbidden:
            form.add_error(None, gettext("Você só consulta o repasse."))
        except InvalidInput as error:
            form.add_error(None, _errors(error))
        except Conflict as error:
            form.add_error(None, conflict_text(error))
        else:
            messages.success(request, text)
            return redirect(_part_url(organization_id, part))
    return _rules_render(request, organization_id, service, book, part, form, status=400)


def _rules_render(
    request: HttpRequest,
    organization_id: UUID,
    service: PayoutService,
    book: Any,
    part: str,
    form: Any,
    *,
    status: int = 200,
) -> HttpResponse:
    members = service.members(actor=request.user)
    names = {item.sysid: item.professional_name for item in members}
    today = clinic_today(actor=request.user)
    context: dict[str, Any] = {
        "organization_id": organization_id,
        "section": "rules",
        "book": book,
        "part": part,
        "part_template": f"med_payout/_part_{part}.html",
        "parts": [
            {"label": label, "url": _part_url(organization_id, key), "current": key == part}
            for key, label in _part_labels().items()
        ],
        "members": members,
        "member_names": names,
        "today": today,
        "equipment_on": service.equipment_enabled(actor=request.user),
        "idempotency_key": request.POST.get("idempotency_key", "")[:190] or uuid.uuid4().hex,
    }
    if part == "revenue":
        rules = service.revenue_rules(actor=request.user)
        context |= {
            "rules": sorted(rules, key=lambda rule: _ended(rule, today)),
            "professional_names": {item.sysid: item.display_name for item in _professionals(request)},
            "basis_labels": {"gross": gettext("do valor pago"), "net": gettext("do líquido de taxas")},
        }
    elif part in ("groups", "expense"):
        groups = service.groups(actor=request.user)
        context["groups"] = [
            {"group": item, "names": [names.get(key, "") for key in item.member_ids]} for item in groups
        ]
        if part == "expense":
            context |= {
                "rules": sorted(service.expense_rules(actor=request.user), key=lambda rule: _ended(rule, today)),
                "group_names": {item.sysid: item.name for item in groups},
                "category_names": {item.code: item.label for item in _categories(request)},
                "method_labels": dict(ExpenseRule.Method.choices),
            }
    if book.writable:
        context["form"] = form if form is not None else _part_form(request, service, part)
    return render(request, "med_payout/rules.html", context, status=status)


def _ended(rule: Any, today: date) -> bool:
    return not rule.is_active or (rule.ends_on is not None and rule.ends_on <= today)


def _save_part(request: HttpRequest, service: PayoutService, part: str, form: Any) -> str:
    key = request.POST.get("idempotency_key", "")[:190] or "page"
    data = form.cleaned_data
    if part == "people":
        service.add_member(
            actor=request.user,
            professional_id=UUID(data["professional"]),
            supplier_id=UUID(data["supplier"]),
            idempotency_key=f"member-{key}",
        )
        return gettext("Profissional incluído no repasse.")
    if part == "groups":
        service.save_group(
            actor=request.user,
            name=data["name"],
            member_ids=tuple(UUID(item) for item in data["members"]),
            idempotency_key=f"group-{key}",
        )
        return gettext("Grupo criado.")
    if part == "expense":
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
        return gettext("Regra de despesa criada.")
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
    return gettext("Regra de receita criada.")


def _rule(request: HttpRequest, rule_id: UUID) -> tuple[str, Any]:
    """The rule in force and the part it is in; 404 for who does not change the book."""
    service = _service()
    try:
        if not service.book(actor=request.user).writable:
            raise Http404
        for part, rows in (
            ("revenue", service.revenue_rules(actor=request.user)),
            ("expense", service.expense_rules(actor=request.user)),
        ):
            found = next((row for row in rows if row.sysid == rule_id), None)
            if found is not None:
                return part, found
    except NotFound:
        pass
    raise Http404


def _describe_end(request: HttpRequest, organization_id: UUID, rule_id: UUID) -> Confirmation:
    from .templatetags.med_payout_format import share_text

    service = _service()
    part, rule = _rule(request, rule_id)
    today = clinic_today(actor=request.user)
    begins = rule.starts_on <= today
    lasts = gettext("A regra vale até hoje.") if begins else gettext("A regra ainda não valia e não vai valer.")
    if part == "revenue":
        names = {item.sysid: item.display_name for item in _professionals(request)}
        title = gettext("Encerrar a regra de receita")
        subject = " · ".join(
            (
                names.get(rule.professional_id, "—"),
                rule.item_code or gettext("todos os itens"),
                ", ".join(share_text(item) for item in rule.shares),
            )
        )
        rest = gettext("Receitas sem regra ficam com a clínica.")
    else:
        categories = {item.code: item.label for item in _categories(request)}
        groups = {item.sysid: item.name for item in service.groups(actor=request.user)}
        title = gettext("Encerrar a regra de despesa")
        subject = f"{categories.get(rule.category, rule.category)} · {groups.get(rule.group_id, '—')}"
        rest = gettext("Despesas sem regra ficam com a clínica.")
    back = _part_url(organization_id, part)
    return Confirmation(
        title=title,
        subject=subject,
        message=gettext("Para voltar a dividir, crie outra regra."),
        consequences=(lasts, gettext("Os períodos já fechados não mudam."), rest),
        submit_label=gettext("Encerrar regra"),
        cancel_url=back,
        hidden={"expected_revision": rule.revision},
        context={
            "breadcrumbs": [
                {"label": gettext("Repasse"), "url": reverse("med_payout:home", args=(organization_id,))},
                {"label": gettext("Profissionais e regras"), "url": back},
                {"label": gettext("Encerrar regra")},
            ]
        },
    )


@clinic_page()
@confirmation_step(_describe_end)
@require_POST
def end_rule(request: HttpRequest, organization_id: UUID, rule_id: UUID) -> HttpResponse:
    """End a rule: it is good until today; one that did not start yet is taken out (#232)."""
    part, rule = _rule(request, rule_id)
    today = clinic_today(actor=request.user)
    try:
        with transaction.atomic():
            _service().end_rule(
                actor=request.user,
                rule_id=rule_id,
                ends_on=today if rule.starts_on <= today else None,
                expected_revision=_revision(request),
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
        messages.success(request, gettext("Regra encerrada."))
    return redirect(_part_url(organization_id, part))


# ------------------------------------------------------------------------------------ the professional


@require_GET
@clinic_page()
def mine(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Meu repasse: the period not closed yet, in a region of its own, and the actor's closed ones (#58, #232)."""
    statements = _service().my_statements(actor=request.user)
    today = clinic_today(actor=request.user)
    return render(
        request,
        "med_payout/mine.html",
        {
            "organization_id": organization_id,
            "statements": statements,
            "latest": [{"statement": item, "name": month_name(item.start, item.end, today)} for item in statements[:2]],
        },
    )


@require_GET
@clinic_page()
def mine_open(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The region of ``mine`` with what the professional has so far in the open period."""
    return render_fragment(
        request,
        "med_payout/_mine_open.html",
        {"organization_id": organization_id, "open": _service().my_open_period(actor=request.user)},
        title=gettext("Meu repasse"),
        back_url=reverse("med_payout:mine", args=(organization_id,)),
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
            "month": month_name(found.start, found.end, clinic_today(actor=request.user)),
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
    """The optional step "Repasse e rateio" of the clinic setup: the book, given to the managers' groups."""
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
                messages.success(request, gettext("Repasse configurado. Agora inclua os profissionais."))
                return redirect(_part_url(organization_id, "people"))
    return render(
        request,
        "med_payout/setup.html",
        {"organization_id": organization_id, "setup_flow": flow, "form": form, "done": False},
        status=status,
    )
