"""Pages of the Convênios app: every read and write goes through InsuranceService and the other apps' services."""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_POST

from applications.med_patients.service_api import PatientService, clinic_page, clinic_today
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import forms, services
from .integration import ANALYSIS_DOMAIN, GUIDE_DOMAIN, OPERATOR_DOMAIN
from .service_api import InsuranceService, OperatorInput
from .templatetags.med_insurance_format import reais

# The money columns of the reconciliation, in the order of the page and of the CSV.
MONEY_COLUMNS = ("billed", "received", "glossed", "pending")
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
# The reasons a card chosen by the person who bills can fix (``choose_card``).
CARD_REASONS = frozenset({"no_coverage", "card_expired", "card_number_too_long", "no_operator"})
# The patients whose cards the guides page reads, at most, to offer the choice.
CARD_PATIENTS = 20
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
        "not_closed": gettext("O lote não está fechado."),
        "already_set": gettext("O profissional já tem CBO-S. Atualize a página e tente de novo."),
        "statement_changed": gettext(
            "Já há um demonstrativo com este número desta operadora, com outro conteúdo. Confira com a operadora."
        ),
        "already_appealed": gettext("A glosa já tem recurso registrado."),
        "no_open_session": gettext("Abra o caixa padrão no Financeiro antes de registrar o recebimento."),
        "write_offs_not_enabled": gettext(
            "O caixa ainda não tem a conta de baixas no livro. Peça a quem administra a clínica para ativá-la em "
            "Configurações › Financeiro › Caixas."
        ),
        "not_insurance": gettext("A consulta não é de convênio."),
        "no_card": gettext("A consulta não tem carteirinha válida do paciente."),
        "no_operator": gettext("A operadora da carteirinha não está cadastrada nos Convênios."),
        "no_webservice": gettext("A operadora não tem webservice configurado."),
        "no_procedure": gettext("O tipo desta consulta não tem um código TUSS para pedir a autorização."),
        "no_billing_data": gettext(
            "Faltam dados do faturamento: o nome da clínica, o conselho ou o CBO-S do profissional."
        ),
        "guide_issued": gettext("A guia desta consulta já foi emitida."),
        "already_open": gettext("A autorização desta consulta já foi pedida."),
        "not_waiting": gettext("A operadora já decidiu esta autorização. Atualize a página."),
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
    cards = _cards_to_choose(request.user, book, guides) if tab == "pending" else {}
    rows = [(row, patients.get(row.patient_id), reason_text(row.reason), cards.get(row.sysid)) for row in guides]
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
            "analysis_domain": ANALYSIS_DOMAIN,
            "tuss_size": service.tuss_size(actor=request.user),
        },
    )


def _cards_to_choose(actor: Any, book: Any, guides: Any) -> dict[UUID, list[Any]]:
    """For each pending guide waiting for a card, the patient's cards valid on the day of the visit."""
    if not book.writable:
        return {}
    waiting = [row for row in guides if row.status == "pending" and row.reason in CARD_REASONS]
    found: dict[UUID, tuple[Any, ...]] = {}
    for patient_id in list(dict.fromkeys(row.patient_id for row in waiting))[:CARD_PATIENTS]:
        try:
            found[patient_id] = _service().patient_cards(actor=actor, patient_id=patient_id)
        except (NotFound, Forbidden):
            continue
    return {
        row.sysid: [
            card for card in found[row.patient_id] if card.valid_until is None or card.valid_until >= row.performed_on
        ]
        for row in waiting
        if row.patient_id in found
    }


@require_POST
@clinic_page()
def choose_card(request: HttpRequest, organization_id: UUID, guide_id: UUID) -> HttpResponse:
    """Choose the patient's card for a pending guide and issue it."""
    try:
        coverage_id = UUID(request.POST.get("coverage_id", ""))
    except ValueError:
        messages.error(request, gettext("Escolha uma carteirinha deste paciente."))
        return redirect("med_insurance:home", organization_id)
    try:
        with transaction.atomic():
            found = _service().choose_card(
                actor=request.user,
                guide_id=guide_id,
                coverage_id=coverage_id,
                expected_revision=_revision(request),
            )
    except NotFound:
        raise Http404 from None
    except (InvalidInput, Conflict, Forbidden) as error:
        _fail(request, error)
    else:
        if found.status == "issued":
            messages.success(request, gettext("Guia %(number)s emitida.") % {"number": found.number})
        else:
            messages.warning(
                request, gettext("A guia continua a conferir: %(reason)s") % {"reason": reason_text(found.reason)}
            )
    return redirect("med_insurance:home", organization_id)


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
        ans_code=data["ans_code"],
        name=data["name"],
        cnpj=data["cnpj"],
        payment_days=data["payment_days"],
        provider_code=data.get("provider_code", ""),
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
        "provider_code": found.provider_code,
        "is_active": found.is_active,
    }
    edit = forms.OperatorEditForm(initial=initial)
    table_form = forms.TableForm()
    current = service.webservice(actor=request.user, operator_id=operator_id) if book.writable else None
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
            "webservice": current,
            "webservice_form": forms.WebserviceForm(
                initial={
                    "eligibility_url": current.eligibility_url,
                    "authorization_url": current.authorization_url,
                    "authorization_status_url": current.authorization_status_url,
                    "login": current.login,
                    "is_active": current.is_active,
                }
                if current is not None
                else None
            ),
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


# ------------------------------------------------------------------------------------ billing data (#108)


@clinic_page()
def billing(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The clinic as the TISS batch names it (CNPJ, name, CNES) and the CBO-S of each professional."""
    from applications.med_scheduling.service_api import SchedulingService

    from .service_api import ProviderInput
    from .tiss import domains

    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        return _empty(request, organization_id)
    back = redirect("med_insurance:billing", organization_id)
    choices = sorted(domains.cbos().items(), key=lambda item: item[1])
    provider_form = forms.ProviderForm(
        initial={"name": book.provider_name, "cnpj": book.provider_cnpj, "cnes": book.cnes}
    )
    if request.method == "POST":
        if not book.writable:
            raise Http404
        action = request.POST.get("action", "")
        try:
            with transaction.atomic():
                if action == "provider":
                    provider_form = forms.ProviderForm(request.POST)
                    if not provider_form.is_valid():
                        messages.error(request, gettext("Confira o nome, o CNPJ e o CNES."))
                        return back
                    data = provider_form.cleaned_data
                    service.update_provider(
                        actor=request.user,
                        data=ProviderInput(cnpj=data["cnpj"], name=data["name"], cnes=data["cnes"]),
                        expected_revision=_revision(request),
                    )
                    messages.success(request, gettext("Dados do faturamento salvos."))
                elif action == "cbos":
                    form = forms.CbosForm(request.POST, choices=choices)
                    if not form.is_valid():
                        messages.error(request, gettext("Escolha um CBO-S da lista."))
                        return back
                    raw = request.POST.get("expected_revision", "")
                    service.set_cbos(
                        actor=request.user,
                        professional_id=UUID(request.POST.get("professional_id", "")),
                        cbos=form.cleaned_data["cbos"],
                        expected_revision=int(raw) if raw.isdigit() else None,
                    )
                    messages.success(request, gettext("CBO-S salvo."))
                else:
                    raise Http404
        except ValueError:
            raise Http404 from None
        except NotFound:
            raise Http404 from None
        except (InvalidInput, Conflict, Forbidden) as error:
            _fail(request, error)
        return back
    try:
        people = SchedulingService().professionals(actor=request.user, active_only=True)
    except NotFound:
        people = ()
    codes = {item.professional_id: item for item in service.professional_codes(actor=request.user)}
    rows = [
        {
            "professional": person,
            "code": codes.get(person.sysid),
            "form": forms.CbosForm(
                initial={"cbos": codes[person.sysid].cbos} if person.sysid in codes else None,
                choices=choices,
                auto_id=f"id_{person.sysid}_%s",
            ),
        }
        for person in people
    ]
    return render(
        request,
        "med_insurance/billing.html",
        {
            "organization_id": organization_id,
            "section": "billing",
            "book": book,
            "provider_form": provider_form,
            "rows": rows,
        },
    )


# ------------------------------------------------------------------------------------ batches (#108)


@clinic_page()
def batches(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The TISS batches, and the form that builds one for an operator, a kind of guide and a period."""
    from .integration import BATCH_DOMAIN

    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        return _empty(request, organization_id)
    operators = service.operators(actor=request.user, active_only=True)
    form = forms.BatchForm(request.POST or None, operators=operators)
    problems: list[str] = []
    status = 200
    if request.method == "POST":
        if not book.writable:
            raise Http404
        status = 400
        if form.is_valid():
            data = form.cleaned_data
            try:
                with transaction.atomic():
                    made = service.build_batch(
                        actor=request.user,
                        operator_id=UUID(data["operator"]),
                        kind=data["kind"],
                        period_start=data["period_start"],
                        period_end=data["period_end"],
                        consultation_type=data["consultation_type"],
                        service_type=data["service_type"],
                        idempotency_key=request.POST.get("idempotency_key", "")[:190] or "page",
                    )
            except InvalidInput as error:
                problems = [str(text) for texts in error.errors.values() for text in texts]
            except Conflict as error:
                problems = [conflict_text(error)]
            except (NotFound, Forbidden):
                raise Http404 from None
            else:
                messages.success(
                    request,
                    gettext("Lote %(number)s fechado com %(n)s guia(s).")
                    % {"number": made.number, "n": made.guide_count},
                )
                return redirect("med_insurance:batch", organization_id, made.sysid)
    return render(
        request,
        "med_insurance/batches.html",
        {
            "organization_id": organization_id,
            "section": "batches",
            "book": book,
            "batches": service.batches(actor=request.user),
            "form": form,
            "problems": problems,
            "idempotency_key": request.POST.get("idempotency_key") or uuid.uuid4().hex,
            "batch_domain": BATCH_DOMAIN,
        },
        status=status,
    )


@clinic_page()
def batch(request: HttpRequest, organization_id: UUID, batch_id: UUID) -> HttpResponse:
    """A batch: its guides, the download of its XML and its cancellation."""
    from .integration import BATCH_DOMAIN

    service = _service()
    try:
        book = service.book(actor=request.user)
        detail = service.batch(actor=request.user, batch_id=batch_id)
    except NotFound:
        raise Http404 from None
    if request.method == "POST":
        if not book.writable or request.POST.get("action") != "cancel":
            raise Http404
        try:
            with transaction.atomic():
                service.cancel_batch(actor=request.user, batch_id=batch_id, expected_revision=_revision(request))
        except NotFound:
            raise Http404 from None
        except (InvalidInput, Conflict, Forbidden) as error:
            _fail(request, error)
        else:
            messages.success(request, gettext("Lote cancelado; as guias dele podem entrar em outro lote."))
        return redirect("med_insurance:batch", organization_id, batch_id)
    patients = {
        item.sysid: item
        for item in PatientService().summaries(
            actor=request.user, patient_ids=tuple(dict.fromkeys(guide.patient_id for guide in detail.guides))
        )
    }
    return render(
        request,
        "med_insurance/batch.html",
        {
            "organization_id": organization_id,
            "section": "batches",
            "book": book,
            "detail": detail,
            "rows": [(guide, patients.get(guide.patient_id)) for guide in detail.guides],
            "batch_domain": BATCH_DOMAIN,
            "guide_domain": GUIDE_DOMAIN,
        },
    )


@clinic_page()
def batch_file(request: HttpRequest, organization_id: UUID, batch_id: UUID) -> HttpResponse:
    """The batch's XML: authorized again at every download, for who writes the book only."""
    try:
        found = _service().batch_file(actor=request.user, batch_id=batch_id)
    except (NotFound, Forbidden):
        raise Http404 from None
    except Conflict as error:
        messages.error(request, conflict_text(error))
        return redirect("med_insurance:batch", organization_id, batch_id)
    response = HttpResponse(found.content, content_type="application/xml; charset=ISO-8859-1")
    response["Content-Disposition"] = f'attachment; filename="{found.filename}"'
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


# ------------------------------------------------------------------------------------ statements (#109)


@clinic_page()
def statements(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The operators' statements of account analysis, and the form that imports one."""
    from .tiss.validation import MAX_BYTES

    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        return _empty(request, organization_id)
    operators = service.operators(actor=request.user, active_only=True)
    form = forms.StatementForm(request.POST or None, request.FILES or None, operators=operators)
    problems: list[str] = []
    status = 200
    if request.method == "POST":
        if not book.writable:
            raise Http404
        status = 400
        if form.is_valid():
            upload = form.cleaned_data["file"]
            content = upload.read(MAX_BYTES + 1)
            try:
                with transaction.atomic():
                    result = service.import_statement(
                        actor=request.user, operator_id=UUID(form.cleaned_data["operator"]), content=content
                    )
            except InvalidInput as error:
                problems = [str(text) for texts in error.errors.values() for text in texts]
            except Conflict as error:
                problems = [conflict_text(error)]
            except (NotFound, Forbidden):
                raise Http404 from None
            else:
                messages.success(
                    request,
                    gettext(
                        "Demonstrativo importado: %(created)s novo(s), %(repeated)s já importado(s), "
                        "%(matched)s guia(s) conferida(s), %(unmatched)s não encontrada(s)."
                    )
                    % {
                        "created": result.created,
                        "repeated": result.repeated,
                        "matched": result.matched,
                        "unmatched": result.unmatched,
                    },
                )
                return redirect("med_insurance:statement", organization_id, result.statements[0].sysid)
    return render(
        request,
        "med_insurance/statements.html",
        {
            "organization_id": organization_id,
            "section": "statements",
            "book": book,
            "statements": service.statements(actor=request.user),
            "form": form,
            "problems": problems,
        },
        status=status,
    )


@clinic_page()
def statement(request: HttpRequest, organization_id: UUID, statement_id: UUID) -> HttpResponse:
    """A statement: its guides, the operator's situation and values, and the glosas with their appeal."""
    from .integration import ANALYSIS_DOMAIN

    service = _service()
    try:
        book = service.book(actor=request.user)
        detail = service.statement(actor=request.user, statement_id=statement_id)
    except NotFound:
        raise Http404 from None
    patients = {
        item.sysid: item
        for item in PatientService().summaries(
            actor=request.user, patient_ids=tuple(dict.fromkeys(row.guide.patient_id for row in detail.guides))
        )
    }
    receipt_lines = _receipt_lines(request.user, book, statement_id)
    return render(
        request,
        "med_insurance/statement.html",
        {
            "organization_id": organization_id,
            "section": "statements",
            "book": book,
            "detail": detail,
            "rows": [(row, patients.get(row.guide.patient_id)) for row in detail.guides],
            "analysis_domain": ANALYSIS_DOMAIN,
            "appeal_form": forms.AppealForm(),
            "receipt_lines": receipt_lines,
            "gloss_lines": [line for line in receipt_lines if line.acceptable or line.written_off],
            "receipt_form": forms.ReceiptForm(),
            "idempotency_key": uuid.uuid4().hex,
        },
    )


@require_POST
@clinic_page()
def appeal(request: HttpRequest, organization_id: UUID, gloss_id: UUID) -> HttpResponse:
    """Record the appeal of a glosa."""
    back = request.POST.get("statement_id", "")
    try:
        target = redirect("med_insurance:statement", organization_id, UUID(back))
    except ValueError:
        target = redirect("med_insurance:statements", organization_id)
    form = forms.AppealForm(request.POST)
    if not form.is_valid():
        messages.error(request, gettext("Escreva a justificativa do recurso, com até 500 caracteres."))
        return target
    try:
        with transaction.atomic():
            _service().appeal_gloss(
                actor=request.user,
                gloss_id=gloss_id,
                text=form.cleaned_data["text"],
                expected_revision=_revision(request),
            )
    except NotFound:
        raise Http404 from None
    except (InvalidInput, Conflict, Forbidden) as error:
        _fail(request, error)
    else:
        messages.success(request, gettext("Recurso registrado. Envie-o pelo portal da operadora."))
    return target


# ------------------------------------------------------------------------------------ receipts (#110)


def _receipt_lines(actor: Any, book: Any, statement_id: UUID) -> tuple[Any, ...]:
    """The guides to receive, for who writes the book and reads the desk; nothing for anyone else."""
    if not book.writable:
        return ()
    try:
        return _service().receipt_lines(actor=actor, statement_id=statement_id)
    except (NotFound, Forbidden):
        return ()


@require_POST
@clinic_page()
def receive(request: HttpRequest, organization_id: UUID, statement_id: UUID) -> HttpResponse:
    """Register what the operator deposited for the guides of a statement, all or nothing."""
    target = redirect("med_insurance:statement", organization_id, statement_id)
    form = forms.ReceiptForm(request.POST)
    amounts: list[tuple[UUID, int]] = []
    for name, value in request.POST.items():
        if not name.startswith("amount-") or not value.strip():
            continue
        try:
            guide_id = UUID(name.removeprefix("amount-"))
            cents = forms.to_cents(value)
        except (ValueError, ValidationError):
            messages.error(request, gettext("Use valores como 1.234,56."))
            return target
        amounts.append((guide_id, cents))
    if not form.is_valid():
        messages.error(request, gettext("Escolha a forma do depósito."))
        return target
    try:
        with transaction.atomic():
            result = _service().receive_statement(
                actor=request.user,
                statement_id=statement_id,
                amounts=tuple(amounts),
                method=form.cleaned_data["method"],
                idempotency_key=request.POST.get("idempotency_key", "")[:190] or "page",
            )
    except NotFound:
        raise Http404 from None
    except (InvalidInput, Conflict, Forbidden) as error:
        _fail(request, error)
    else:
        messages.success(
            request,
            gettext("Recebimento registrado: %(n)s guia(s), %(amount)s.")
            % {"n": result.registered, "amount": reais(result.amount)},
        )
    return target


@require_POST
@clinic_page()
def accept_gloss(request: HttpRequest, organization_id: UUID, statement_id: UUID) -> HttpResponse:
    """Accept the glosa of a guide (#254): the Finance writes it off the guide's charge."""
    target = redirect("med_insurance:statement", organization_id, statement_id)
    try:
        guide_id = UUID(request.POST.get("guide_id", ""))
        cents = forms.to_cents(request.POST.get("amount", ""))
    except (ValueError, ValidationError):
        messages.error(request, gettext("Use valores como 1.234,56."))
        return target
    try:
        with transaction.atomic():
            _service().accept_gloss(
                actor=request.user,
                statement_id=statement_id,
                guide_id=guide_id,
                amount=cents,
                expected_revision=_revision(request),
            )
    except NotFound:
        raise Http404 from None
    except (InvalidInput, Conflict, Forbidden) as error:
        _fail(request, error)
    else:
        messages.success(
            request,
            gettext("Glosa aceita: %(amount)s baixados da conta da guia no Financeiro.") % {"amount": reais(cents)},
        )
    return target


@clinic_page()
def reconciliation(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Billed, received, glossed and pending per operator in a period, on the page or as CSV."""
    service = _service()
    try:
        book = service.book(actor=request.user)
    except NotFound:
        return _empty(request, organization_id)
    today = clinic_today(actor=request.user)
    initial = {"start": today.replace(day=1), "end": today}
    form = forms.ReconciliationForm(
        request.GET or None, initial=initial, operators=service.operators(actor=request.user)
    )
    start, end, operator = initial["start"], initial["end"], None
    if form.is_bound and form.is_valid():
        start, end = form.cleaned_data["start"], form.cleaned_data["end"]
        operator = UUID(form.cleaned_data["operator"]) if form.cleaned_data["operator"] else None
    try:
        report = service.reconciliation(actor=request.user, start=start, end=end, operator_id=operator)
    except InvalidInput as error:
        messages.error(request, _errors(error))
        report = service.reconciliation(actor=request.user, start=initial["start"], end=initial["end"])
    if request.GET.get("format") == "csv":
        header = (
            gettext("Operadora"),
            gettext("Guias"),
            gettext("Faturado"),
            gettext("Recebido"),
            gettext("Glosado"),
            gettext("Pendente"),
        )
        rows = [
            (row.operator_name, row.guides, *(services.reais(getattr(row, name)) for name in MONEY_COLUMNS))
            for row in (*report.rows, report.total)
        ]
        content = services.csv_text(header, rows)
        response = HttpResponse(content.encode("utf-8-sig"), content_type="text/csv; charset=utf-8")
        filename = f"convenios-conciliacao-{report.start.isoformat()}-{report.end.isoformat()}.csv"
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response["Cache-Control"] = "no-store"
        return response
    return render(
        request,
        "med_insurance/reconciliation.html",
        {
            "organization_id": organization_id,
            "section": "reconciliation",
            "book": book,
            "form": form,
            "report": report,
            "query": request.GET.urlencode(),
        },
    )


# ------------------------------------------------------------------------------- webservice (#111)


@require_POST
@clinic_page()
def webservice(request: HttpRequest, organization_id: UUID, operator_id: UUID) -> HttpResponse:
    """Save the operator's TISS webservice: the addresses, the login and, when typed, the password."""
    back = redirect("med_insurance:operator", organization_id, operator_id)
    form = forms.WebserviceForm(request.POST)
    if not form.is_valid():
        messages.error(request, gettext("Confira o endereço, o login e a senha."))
        return back
    revision = request.POST.get("expected_revision", "")
    try:
        with transaction.atomic():
            _service().configure_webservice(
                actor=request.user,
                operator_id=operator_id,
                eligibility_url=form.cleaned_data["eligibility_url"],
                login=form.cleaned_data["login"],
                password=form.cleaned_data["password"],
                is_active=form.cleaned_data["is_active"],
                expected_revision=int(revision) if revision.isdigit() else None,
                authorization_url=form.cleaned_data["authorization_url"],
                authorization_status_url=form.cleaned_data["authorization_status_url"],
            )
    except NotFound:
        raise Http404 from None
    except (InvalidInput, Conflict, Forbidden) as error:
        _fail(request, error)
    else:
        messages.success(request, gettext("Webservice da operadora salvo."))
    return back


@require_POST
@clinic_page()
def check_eligibility(request: HttpRequest, organization_id: UUID, appointment_id: UUID) -> HttpResponse:
    """Ask the operator whether the appointment's card is eligible; the answer comes to the appointment's panel."""
    target = redirect("med_scheduling:appointment", organization_id, appointment_id)
    try:
        with transaction.atomic():
            _service().request_eligibility(
                actor=request.user,
                appointment_id=appointment_id,
                idempotency_key=request.POST.get("idempotency_key", "")[:190] or "page",
            )
    except NotFound:
        raise Http404 from None
    except (InvalidInput, Conflict, Forbidden) as error:
        _fail(request, error)
    else:
        messages.success(request, gettext("Consulta pedida à operadora. A resposta aparece no painel da consulta."))
    return target


@require_POST
@clinic_page()
def request_authorization(request: HttpRequest, organization_id: UUID, appointment_id: UUID) -> HttpResponse:
    """Ask the operator to authorize the appointment's procedure; the clinical indication only from its professional."""
    target = redirect("med_scheduling:appointment", organization_id, appointment_id)
    try:
        with transaction.atomic():
            _service().request_authorization(
                actor=request.user,
                appointment_id=appointment_id,
                idempotency_key=request.POST.get("idempotency_key", "")[:190] or "page",
                indication=request.POST.get("indication", ""),
            )
    except NotFound:
        raise Http404 from None
    except (InvalidInput, Conflict, Forbidden) as error:
        _fail(request, error)
    else:
        messages.success(request, gettext("Autorização pedida à operadora. A resposta aparece no painel da consulta."))
    return target


@require_POST
@clinic_page()
def refresh_authorization(request: HttpRequest, organization_id: UUID, appointment_id: UUID) -> HttpResponse:
    """Ask the operator the situation of the appointment's authorization."""
    target = redirect("med_scheduling:appointment", organization_id, appointment_id)
    try:
        with transaction.atomic():
            _service().refresh_authorization(
                actor=request.user,
                appointment_id=appointment_id,
                idempotency_key=request.POST.get("idempotency_key", "")[:190] or "page",
            )
    except NotFound:
        raise Http404 from None
    except (InvalidInput, Conflict, Forbidden) as error:
        _fail(request, error)
    else:
        messages.success(request, gettext("Situação pedida à operadora. A resposta aparece no painel da consulta."))
    return target
