"""Pages of the Indicadores app: every read and write goes through InsightsService and the other apps' services."""

from __future__ import annotations

import csv
import uuid
from datetime import date, timedelta
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_POST

from applications.med_patients.service_api import PatientService, clinic_page, clinic_today
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.web.fragments import render_fragment

from . import forms
from .integration import GOAL_DOMAIN
from .periods import Period, before, is_month, month_start, percent_change, point_change, shortcuts
from .service_api import InsightsService, _professional_names, _schedules
from .templatetags.med_insights_format import _decimal, days, rate, reais

TABS = ("summary", "agenda", "finance")
ANY = "all"
FORMULA = ("=", "+", "-", "@", "\t", "\r")


def _service() -> InsightsService:
    return InsightsService()


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def conflict_text(error: Conflict) -> str:
    texts = {
        "stale_revision": gettext("O registro mudou desde que a página abriu. Atualize a página e tente de novo."),
        "already_set_up": gettext("Os indicadores já foram configurados nesta organização."),
        "duplicate_goal": gettext("Este profissional já tem uma meta dessa medida no mês."),
    }
    return texts.get(error.code, gettext("A operação conflita com o estado atual."))


def _uuid(value: str) -> UUID | None:
    try:
        return UUID(value) if value else None
    except ValueError:
        return None


def _choices(request: HttpRequest) -> tuple[list[Any], list[tuple[UUID, str]]]:
    """The schedules the actor reads and their professionals, for the filters."""
    schedules = sorted(_schedules(request.user).values(), key=lambda item: item.name.casefold())
    names = _professional_names(request.user)
    people = {item.professional_id for item in schedules if item.professional_id is not None}
    professionals = sorted(((key, names.get(key, "")) for key in people), key=lambda pair: pair[1].casefold())
    return schedules, professionals


def _filters(request: HttpRequest) -> tuple[forms.FilterForm, dict[str, Any], bool]:
    """The filter form, the values to use and whether what was asked is valid (a schedule outside the choices is not)."""
    today = clinic_today(actor=request.user)
    schedules, professionals = _choices(request)
    initial = {"start": today.replace(day=1), "end": today, "schedule": "", "professional": ""}
    data = {key: request.GET.get(key, "") for key in initial} if "start" in request.GET else None
    form = forms.FilterForm(data, schedules=schedules, professionals=professionals, initial=initial)
    chosen = dict(initial)
    valid = data is None or form.is_valid()
    if data is not None and valid:
        chosen.update(form.cleaned_data)
    return form, chosen, valid


def _can_set_up(request: HttpRequest) -> bool:
    from skeleton.service_api.access import AccessService

    return "access.manage" in AccessService().capabilities(actor=request.user)


def period_name(period: Period, today: date) -> str:
    """ "novembro" for a month (with the year when it is another), "2025" for a year, the days for any other."""
    from django.utils.formats import date_format

    if is_month(period):
        return date_format(period.start, "F" if period.start.year == today.year else r"F \d\e Y").lower()
    if (period.start.month, period.start.day, period.end.month, period.end.day) == (1, 1, 12, 31):
        return str(period.start.year)
    if period.end == today and period.start == month_start(today):
        return gettext("%(month)s até hoje") % {"month": date_format(today, "F").lower()}
    if period.end == today and period.start == date(today.year, 1, 1):
        return gettext("%(year)s até hoje") % {"year": today.year}
    if period.start == period.end:
        return f"{period.start:%d/%m/%Y}"
    return f"{period.start:%d/%m/%Y} a {period.end:%d/%m/%Y}"


def short_name(period: Period, today: date) -> str:
    """The name beside each number: "novembro" or "2025", and "antes" where the name would be a range of days."""
    name = period_name(period, today)
    return name if period.start == period.end or " a " not in name else gettext("antes")


def _tab(request: HttpRequest, organization_id: UUID, tab: str) -> HttpResponse:
    """The frame of a tab: the period and the filter; the numbers load in a region of their own (#232)."""
    service = _service()
    try:
        board = service.board(actor=request.user)
    except NotFound:
        if tab != "summary":
            raise Http404 from None
        return render(
            request,
            "med_insights/empty.html",
            {"organization_id": organization_id, "can_set_up": _can_set_up(request)},
        )
    form, chosen, valid = _filters(request)
    keep = {"agenda": "schedule", "finance": "professional"}.get(tab)
    for name in ("schedule", "professional"):
        if name != keep:
            del form.fields[name]
            chosen[name] = ""
    today = clinic_today(actor=request.user)
    period = Period(chosen["start"], chosen["end"])
    error = "" if valid else gettext("Revise os filtros.")
    if valid and period.end < period.start:
        error = gettext("O fim precisa ser depois do início.")
    elif valid and (period.end - period.start).days >= 366:
        error = gettext("Consulte no máximo %(days)s dias por vez.") % {"days": 366}
    extra = f"&{keep}={chosen[keep]}" if keep and chosen[keep] else ""
    labels = {"month": gettext("Este mês"), "previous": gettext("Mês anterior"), "year": gettext("Este ano")}
    chips = [
        {
            "label": labels[name],
            "url": f"?start={item.start.isoformat()}&end={item.end.isoformat()}{extra}",
            "current": item == period,
        }
        for name, item in shortcuts(today).items()
    ]
    return render(
        request,
        "med_insights/home.html",
        {
            "organization_id": organization_id,
            "board": board,
            "tab": tab,
            "form": form,
            "chips": chips,
            "error": error,
            "custom": not any(chip["current"] for chip in chips),
            "period_name": period_name(period, today),
            "previous_name": period_name(before(period), today) if not error else "",
            "query": f"start={period.start.isoformat()}&end={period.end.isoformat()}{extra}" if not error else "",
            "region": {
                "start": period.start.isoformat(),
                "end": period.end.isoformat(),
                "only": str(chosen[keep]) if keep and chosen[keep] else ANY,
            },
        },
        status=400 if error else 200,
    )


@require_GET
@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Indicadores › Resumo: the agenda and the money together, beside the period before (#26, #27, #232)."""
    return _tab(request, organization_id, "summary")


@require_GET
@clinic_page()
def agenda(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Indicadores › Agenda: how each schedule was used, beside the period before."""
    return _tab(request, organization_id, "agenda")


@require_GET
@clinic_page()
def finance(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Indicadores › Financeiro: what came in and by whom, beside the period before."""
    return _tab(request, organization_id, "finance")


def _change(current: Any, previous: Any) -> str:
    """ "8% a mais", "3 pontos a menos", "igual"; "—" with nothing to compare with."""
    from decimal import Decimal

    if isinstance(current, Decimal) or isinstance(previous, Decimal):
        points = point_change(current, previous)
        if points is None:
            return "—"
        text = gettext("1 ponto") if abs(points) == 1 else gettext("%(n)s pontos") % {"n": _decimal(abs(points))}
        value: Any = points
    else:
        value = percent_change(current, previous)
        if value is None:
            return "—"
        text = f"{abs(value)}%"
    if not value:
        return gettext("igual")
    return gettext("%(much)s a mais") % {"much": text} if value > 0 else gettext("%(much)s a menos") % {"much": text}


def _line(label: str, current: Any, previous: Any, show: Any = str) -> dict[str, str]:
    return {
        "label": label,
        "current": show(current) if current is not None else "—",
        "previous": show(previous) if previous is not None else "—",
        "change": _change(current, previous),
    }


@require_GET
@clinic_page()
def part(request: HttpRequest, organization_id: UUID, tab: str, start: str, end: str, only: str) -> HttpResponse:
    """The numbers of a tab: two periods of the agenda and of the money, read after the page opens."""
    if tab not in TABS:
        raise Http404
    try:
        period = Period(date.fromisoformat(start), date.fromisoformat(end))
        chosen = None if only == ANY else UUID(only)
    except ValueError:
        raise Http404 from None
    service, today = _service(), clinic_today(actor=request.user)
    try:
        service.board(actor=request.user)
    except NotFound:
        raise Http404 from None
    last = before(period)
    context: dict[str, Any] = {
        "organization_id": organization_id,
        "tab": tab,
        "period_name": period_name(period, today),
        "previous_name": period_name(last, today),
        "previous_short": short_name(last, today),
        "error": "",
    }
    try:
        if tab in ("summary", "agenda"):
            _agenda_part(request, service, period, last, chosen, context)
        if tab in ("summary", "finance"):
            _finance_part(request, service, period, last, chosen, context)
        if tab == "summary":
            context["lines"] = [*context["agenda_lines"], *context.get("finance_lines", ())]
            context["goals"] = service.goals(actor=request.user, month=today)
            context["goal_domain"] = GOAL_DOMAIN
            context["month"] = today
            context["today"] = today
    except NotFound:
        context["error"] = gettext("Nenhuma agenda que você lê corresponde ao filtro.")
    except InvalidInput as problem:
        context["error"] = _errors(problem)
    names = {"summary": "home", "agenda": "agenda", "finance": "finance"}
    return render_fragment(
        request,
        "med_insights/_part.html",
        context,
        title=gettext("Indicadores"),
        back_url=reverse(f"med_insights:{names[tab]}", args=(organization_id,)),
    )


def _agenda_part(
    request: HttpRequest, service: InsightsService, period: Period, last: Period, schedule_id: Any, context: dict
) -> None:
    now = service.agenda(actor=request.user, start=period.start, end=period.end, schedule_id=schedule_id)
    then = service.agenda(actor=request.user, start=last.start, end=last.end, schedule_id=schedule_id)
    old = {row.schedule_id: row for row in then.rows}
    context |= {
        "agenda": now,
        "agenda_before": then,
        "schedules": [{"row": row, "before": old.get(row.schedule_id)} for row in now.rows],
        "agenda_lines": [
            _line(gettext("Consultas"), now.total.appointments, then.total.appointments),
            _line(gettext("Taxa de falta"), now.total.no_show_rate, then.total.no_show_rate, rate),
            _line(gettext("Ocupação da agenda"), now.total.occupancy, then.total.occupancy, rate),
        ],
        "agenda_stats": [
            (gettext("Consultas"), now.total.appointments, then.total.appointments),
            (gettext("Faltas"), now.total.no_show, then.total.no_show),
            (gettext("Ocupação"), rate(now.total.occupancy), rate(then.total.occupancy)),
            (gettext("Marcadas com antecedência de"), days(now.total.lead_days), days(then.total.lead_days)),
        ],
    }


def _finance_part(
    request: HttpRequest, service: InsightsService, period: Period, last: Period, professional_id: Any, context: dict
) -> None:
    try:
        now = service.finance(actor=request.user, start=period.start, end=period.end, professional_id=professional_id)
        then = service.finance(actor=request.user, start=last.start, end=last.end, professional_id=professional_id)
        insurance = None
        if context["tab"] == "finance":
            insurance = service.insurance(actor=request.user, start=period.start, end=period.end)
    except (NotFound, Forbidden):
        context["finance"] = None
        return
    old = {row.key: row for row in then.by_professional}
    people = [
        _line(row.label, row.amount, old[row.key].amount if row.key in old else 0, reais) for row in now.by_professional
    ]
    seen = {row.key for row in now.by_professional}
    people += [_line(row.label, 0, row.amount, reais) for row in then.by_professional if row.key not in seen]
    methods = []
    if now.received > 0:
        methods = [
            {
                "label": row.label,
                "value": reais(row.amount),
                "percent": round(max(row.amount, 0) * 100 / now.received, 1),
                "tone": "brand" if index == 0 else "identity",
            }
            for index, row in enumerate(now.by_method)
        ]
    context |= {
        "finance": now,
        "insurance": insurance,
        "methods": methods,
        "people": people,
        "finance_lines": [
            _line(gettext("Recebido"), now.received, then.received, reais),
            _line(gettext("Valor médio por conta"), now.average_ticket, then.average_ticket, reais),
        ],
        "finance_stats": [
            (gettext("Faturado"), reais(now.charged), reais(then.charged)),
            (gettext("Recebido"), reais(now.received), reais(then.received)),
            (gettext("Valor médio por conta"), reais(now.average_ticket), reais(then.average_ticket)),
        ],
    }


@require_GET
@clinic_page()
def months(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The region "Recebido por mês": the last six months, for who reads the finance."""
    today = clinic_today(actor=request.user)
    try:
        found = _service().received_by_month(actor=request.user, until=today)
    except NotFound:
        found = ()
    top = max((row.amount for row in found), default=0)
    return render_fragment(
        request,
        "med_insights/_months.html",
        {"rows": [{"row": row, "bar": max(row.amount, 0) * 100 // top if top > 0 else 0} for row in found]},
        title=gettext("Recebido por mês"),
        back_url=reverse("med_insights:home", args=(organization_id,)),
    )


def _cell(value: object) -> str:
    text = "" if value is None else str(value)
    return f"'{text}" if text.startswith(FORMULA) else text


def _number(value: object) -> str:
    return "" if value is None else str(value).replace(".", ",")


@require_GET
@clinic_page()
def export(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The agenda indicators of the filtered period as CSV, one line per schedule and the total (#29)."""
    service = _service()
    _form, chosen, valid = _filters(request)
    if not valid:
        return HttpResponse(gettext("Revise os filtros."), status=400, content_type="text/plain; charset=utf-8")
    try:
        agenda = service.agenda(
            actor=request.user,
            start=chosen["start"],
            end=chosen["end"],
            schedule_id=_uuid(str(chosen["schedule"])),
            professional_id=_uuid(str(chosen["professional"])),
        )
    except NotFound:
        raise Http404 from None
    except InvalidInput as problem:
        return HttpResponse(_errors(problem), status=400, content_type="text/plain; charset=utf-8")
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    name = f"indicadores-{agenda.start.isoformat()}-{agenda.end.isoformat()}.csv"
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    response.write("\ufeff")
    writer = csv.writer(response, delimiter=";")
    writer.writerow(
        [
            gettext("Agenda"),
            gettext("Profissional"),
            gettext("Consultas"),
            gettext("Realizadas"),
            gettext("Faltas"),
            gettext("Taxa de falta (%)"),
            gettext("Cancelamentos"),
            gettext("Antecedência média (dias)"),
            gettext("Ocupação (%)"),
        ]
    )
    for row in (*agenda.rows, agenda.total):
        writer.writerow(
            [
                _cell(row.schedule_name),
                _cell(row.professional_name),
                row.appointments,
                row.completed,
                row.no_show,
                _number(row.no_show_rate),
                row.cancelled,
                _number(row.lead_days),
                _number(row.occupancy),
            ]
        )
    return response


@clinic_page()
def import_history(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Bring the appointments of a past period the events did not tell (up to 92 days), on its own page (#232)."""
    service = _service()
    try:
        if not service.board(actor=request.user).writable:
            raise Http404
    except NotFound:
        raise Http404 from None
    today = clinic_today(actor=request.user)
    form = forms.ImportForm(
        request.POST if request.method == "POST" else None, initial={"start": today - timedelta(days=90), "end": today}
    )
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    made = service.import_history(actor=request.user, **form.cleaned_data)
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            else:
                messages.success(request, gettext("%(count)s consulta(s) do histórico importada(s).") % {"count": made})
                return redirect("med_insights:home", organization_id)
    return render(
        request, "med_insights/import.html", {"organization_id": organization_id, "form": form}, status=status
    )


def _month(request: HttpRequest, today: date) -> date:
    try:
        return date.fromisoformat(request.GET.get("mes", "") + "-01")
    except ValueError:
        return today.replace(day=1)


@clinic_page()
def goals(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Indicadores › Metas: who, the measure, how far it went and what is missing (#30, #232)."""
    service = _service()
    try:
        board = service.board(actor=request.user)
    except NotFound:
        raise Http404 from None
    today = clinic_today(actor=request.user)
    month = _month(request, today)
    _schedules_found, professionals = _choices(request)
    form = forms.GoalForm(request.POST if request.method == "POST" else None, professionals=professionals)
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.add_goal(
                        actor=request.user,
                        professional_id=UUID(form.cleaned_data["professional"]),
                        month=month,
                        metric=form.cleaned_data["metric"],
                        target=form.cleaned_data["target"],
                        idempotency_key=request.POST.get("idempotency_key", "")[:200] or uuid.uuid4().hex,
                    )
            except NotFound:
                raise Http404 from None
            except Forbidden:
                form.add_error(None, gettext("Você só consulta os indicadores."))
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict as error:
                form.add_error(None, conflict_text(error))
            else:
                messages.success(request, gettext("Meta cadastrada."))
                return redirect(f"{request.path}?mes={month.strftime('%Y-%m')}")
    return render(
        request,
        "med_insights/goals.html",
        {
            "organization_id": organization_id,
            "board": board,
            "tab": "goals",
            "month": month,
            "months": [month_start(today, back) for back in range(-3, 12)],
            "goals": service.goals(actor=request.user, month=month, active_only=False),
            "goal_domain": GOAL_DOMAIN,
            "today": today,
            "form": form,
            "idempotency_key": uuid.uuid4().hex,
        },
        status=status,
    )


@require_POST
@clinic_page()
def goal_state(request: HttpRequest, organization_id: UUID, goal_id: UUID) -> HttpResponse:
    """Take a goal out of the month, or back."""
    month = request.POST.get("mes", "")
    try:
        revision = int(request.POST.get("expected_revision", ""))
        target = int(request.POST.get("target", ""))
    except ValueError:
        revision = target = 0
    try:
        with transaction.atomic():
            _service().set_goal(
                actor=request.user,
                goal_id=goal_id,
                target=target,
                is_active=request.POST.get("is_active") == "1",
                expected_revision=revision,
            )
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Você só consulta os indicadores."))
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    else:
        messages.success(request, gettext("Meta atualizada."))
    url = redirect("med_insights:goals", organization_id).url
    return redirect(f"{url}?mes={month}" if len(month) == 7 else url)


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The optional step "Indicadores" of the clinic setup: the board, given to the managers' groups."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = PatientService().setup_flow(actor=request.user, current="med_insights.board")
    service = _service()
    if service.is_set_up(actor=request.user):
        return render(
            request, "med_insights/setup.html", {"organization_id": organization_id, "setup_flow": flow, "done": True}
        )
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    access = AccessService()
    initial: dict[str, list[str]] = {"writer_groups": [], "reader_groups": []}
    for name, profile in (("writer_groups", "med_patients.clinic_admin"), ("reader_groups", "med_finance.finance")):
        group = access.profile_group(actor=request.user, profile_id=profile)
        if group is not None:
            initial[name].append(str(group.sysid))
    form = forms.SetupForm(request.POST if request.method == "POST" else None, groups=groups, initial=initial)
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.setup(
                        actor=request.user,
                        reader_group_ids=tuple(UUID(value) for value in form.cleaned_data["reader_groups"]),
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
                messages.success(request, gettext("Indicadores configurados."))
                return redirect("med_insights:home", organization_id)
    return render(
        request,
        "med_insights/setup.html",
        {"organization_id": organization_id, "setup_flow": flow, "form": form, "done": False},
        status=status,
    )
