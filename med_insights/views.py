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
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_POST

from applications.med_patients.service_api import PatientService, clinic_page, clinic_today
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import forms
from .service_api import InsightsService, _professional_names, _schedules
from .templatetags.med_insights_format import reais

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


@require_GET
@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Indicadores: the agenda of each schedule, the money of the period and the month's goals (#26, #27, #29)."""
    service = _service()
    try:
        board = service.board(actor=request.user)
    except NotFound:
        return render(request, "med_insights/empty.html", {"organization_id": organization_id})
    form, chosen, valid = _filters(request)
    schedule_id, professional_id = _uuid(str(chosen["schedule"])), _uuid(str(chosen["professional"]))
    agenda = finance = insurance = None
    error = "" if valid else gettext("Revise os filtros.")
    try:
        if error:
            raise InvalidInput({"filters": [error]})
        agenda = service.agenda(
            actor=request.user,
            start=chosen["start"],
            end=chosen["end"],
            schedule_id=schedule_id,
            professional_id=professional_id,
        )
    except InvalidInput as problem:
        error = _errors(problem)
    except NotFound:
        error = gettext("Nenhuma agenda que você lê corresponde ao filtro.")
    if not error:
        try:
            finance = service.finance(
                actor=request.user, start=chosen["start"], end=chosen["end"], professional_id=professional_id
            )
            insurance = service.insurance(actor=request.user, start=chosen["start"], end=chosen["end"])
        except (NotFound, Forbidden):
            finance = insurance = None
    methods = []
    if finance is not None and finance.received > 0:
        methods = [
            {
                "label": row.label,
                "value": reais(row.amount),
                "percent": round(max(row.amount, 0) * 100 / finance.received, 1),
                "tone": "brand" if index == 0 else "identity",
            }
            for index, row in enumerate(finance.by_method)
        ]
    today = clinic_today(actor=request.user)
    return render(
        request,
        "med_insights/home.html",
        {
            "organization_id": organization_id,
            "board": board,
            "form": form,
            "agenda": agenda,
            "finance": finance,
            "insurance": insurance,
            "methods": methods,
            "error": error,
            "query": request.GET.urlencode(),
            "goals": service.goals(actor=request.user, month=today) if not error else (),
            "import_form": forms.ImportForm(initial={"start": today - timedelta(days=90), "end": today}),
        },
        status=400 if error else 200,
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


@require_POST
@clinic_page()
def import_history(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Bring the appointments of a past period the events did not tell (up to 92 days)."""
    form = forms.ImportForm(request.POST)
    if not form.is_valid():
        messages.error(request, gettext("Informe o período."))
        return redirect("med_insights:home", organization_id)
    try:
        with transaction.atomic():
            made = _service().import_history(actor=request.user, **form.cleaned_data)
    except NotFound:
        raise Http404 from None
    except Forbidden:
        messages.error(request, gettext("Você só consulta os indicadores."))
    except InvalidInput as error:
        messages.error(request, _errors(error))
    else:
        messages.success(request, gettext("%(count)s consulta(s) do histórico importada(s).") % {"count": made})
    return redirect("med_insights:home", organization_id)


def _month(request: HttpRequest, today: date) -> date:
    try:
        return date.fromisoformat(request.GET.get("mes", "") + "-01")
    except ValueError:
        return today.replace(day=1)


@clinic_page()
def goals(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The goals of a month: who, the measure, the target and how far it went (#30)."""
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
    previous = (month - timedelta(days=1)).replace(day=1)
    following = (month + timedelta(days=32)).replace(day=1)
    return render(
        request,
        "med_insights/goals.html",
        {
            "organization_id": organization_id,
            "board": board,
            "month": month,
            "previous": previous.strftime("%Y-%m"),
            "following": following.strftime("%Y-%m"),
            "goals": service.goals(actor=request.user, month=month, active_only=False),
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
    """The step "Indicadores" of the clinic setup assistant: the board, given to the managers' groups."""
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
                return redirect("med_patients:clinic_setup", organization_id)
    return render(
        request,
        "med_insights/setup.html",
        {"organization_id": organization_id, "setup_flow": flow, "form": form, "done": False},
        status=status,
    )
