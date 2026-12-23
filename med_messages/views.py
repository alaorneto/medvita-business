"""Pages of the Messages app: every read and write goes through MessagesService and the other apps' services.

The patient's tab shows the kind, the channel and the situation of each message, never the phone,
the e-mail or the text: the contact is Medvita Core's and is not copied here.
"""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext, gettext_lazy, ngettext
from django.views.decorators.http import require_GET, require_POST

from applications.med_patients.service_api import PatientService, clinic_page
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import forms, services
from .deliveries import TOKEN_MISSING, TOKEN_STORED
from .models import Message
from .service_api import MessagesService, kind_label

TAB_CODE = "med_messages.history"
READER_PROFILES = ("med_patients.reception", "med_patients.physician", "med_patients.health_professional")


def _service() -> MessagesService:
    return MessagesService()


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("expected_revision", ""))
    except ValueError:
        return 0


def _tabs(request: HttpRequest, organization_id: UUID, patient_id: UUID) -> list[dict[str, Any]]:
    """The tabs of the patient page, this one marked as the current."""
    from django.urls import NoReverseMatch, reverse

    navigation = []
    for tab in PatientService().page_tabs(actor=request.user, patient_id=patient_id):
        try:
            url = reverse(tab.url_name, args=(organization_id, patient_id))
        except NoReverseMatch:
            continue
        navigation.append({"label": tab.label, "icon": tab.icon, "url": url, "current": tab.code == TAB_CODE})
    return navigation


def _row(item: Any) -> dict[str, Any]:
    labels = dict(Message.Status.choices)
    return {
        "kind": kind_label(item.kind),
        "channel": services.CHANNELS.get(item.channel, ""),
        "status": item.status,
        "status_label": labels.get(item.status, item.status),
        "reason": services.REASONS.get(item.reason, ""),
        "created_at": item.created_at,
        "send_at": item.send_at if item.status == Message.Status.QUEUED else None,
        "sent_at": item.sent_at,
        "delivered_at": item.delivered_at,
        "read_at": item.read_at,
        "answer": services.ANSWERS.get(item.answer, ""),
    }


@require_GET
@clinic_page()
def patient(request: HttpRequest, organization_id: UUID, patient_id: UUID) -> HttpResponse:
    """The "Mensagens" tab of the patient page: the latest messages, read only."""
    try:
        rows = _service().patient_messages(actor=request.user, patient_id=patient_id)
        header = PatientService().header(actor=request.user, patient_id=patient_id)
        tabs = _tabs(request, organization_id, patient_id)
    except (NotFound, Forbidden):
        raise Http404 from None
    return render(
        request,
        "med_messages/patient.html",
        {
            "organization_id": organization_id,
            "patient": header,
            "patient_header": header,
            "tabs": tabs,
            "rows": [_row(item) for item in rows],
        },
    )


@require_GET
@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The old address of the setup step (before #228): the messages are turned on in the settings now."""
    return redirect("med_messages:settings_start", organization_id)


@clinic_page()
def settings_start(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Configurações › Mensagens e portal, before the center exists: create it, read by the groups chosen."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    service = _service()
    access = AccessService()
    if "access.manage" not in access.capabilities(actor=request.user):
        raise Http404
    if service.is_set_up(actor=request.user):
        return redirect("med_messages:settings_reminders", organization_id)
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    initial = []
    for profile in READER_PROFILES:
        group = access.profile_group(actor=request.user, profile_id=profile)
        if group is not None:
            initial.append(str(group.sysid))
    form = forms.SetupForm(
        request.POST if request.method == "POST" else None, groups=groups, initial={"reader_groups": initial}
    )
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.setup(
                        actor=request.user,
                        reader_group_ids=tuple(UUID(value) for value in form.cleaned_data["reader_groups"]),
                        idempotency_key=f"page-setup-{organization_id}",
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            except Conflict:
                form.add_error(None, gettext("As Mensagens já foram configuradas nesta organização."))
            else:
                messages.success(request, gettext("Central criada. Crie agora o primeiro lembrete."))
                return redirect("med_messages:settings_reminders", organization_id)
    return render(
        request,
        "med_messages/settings_start.html",
        {"organization_id": organization_id, "settings_section": "reminders", "form": form},
        status=status,
    )


# ------------------------------------------------------------------------------------ settings (#88)

CONFLICTS = {
    "stale_revision": gettext_lazy("O registro mudou desde que a página abriu. Atualize a página e tente de novo."),
    "template_exists": gettext_lazy("Já existe um modelo com este nome neste tipo de mensagem."),
    "rule_exists": gettext_lazy("Esta agenda já tem um lembrete com estas horas."),
    "survey_exists": gettext_lazy("Esta agenda já tem pesquisa de satisfação."),
    "campaign_closed": gettext_lazy("Esta campanha já terminou ou foi cancelada."),
}


def _conflict(error: Conflict) -> str:
    return str(CONFLICTS.get(error.code, gettext_lazy("A operação conflita com o estado atual.")))


def _schedules(request: HttpRequest) -> list[Any]:
    from applications.med_scheduling.service_api import SchedulingService

    try:
        return list(SchedulingService().schedules(actor=request.user))
    except (NotFound, Forbidden):
        return []


def _add_errors(form: Any, error: InvalidInput, fields: dict[str, str] | None = None) -> None:
    for field, texts in error.errors.items():
        name = (fields or {}).get(field, field)
        form.add_error(name if name in form.fields else None, " ".join(str(text) for text in texts))


def _center(request: HttpRequest) -> Any:
    """The center, for who changes it; 404 for anyone else."""
    try:
        center = _service().center(actor=request.user)
    except NotFound:
        raise Http404 from None
    if not center.writable:
        raise Http404
    return center


def _settings_center(request: HttpRequest) -> Any:
    """The center, or ``None`` when it was never created and the person may do it (``settings_start``)."""
    from skeleton.service_api.access import AccessService

    if not _service().is_set_up(actor=request.user) and "access.manage" in AccessService().capabilities(
        actor=request.user
    ):
        return None
    return _center(request)


def _start(organization_id: UUID) -> HttpResponse:
    return redirect("med_messages:settings_start", organization_id)


def _whatsapp_off(center: Any) -> bool:
    """Whether nothing goes by WhatsApp for sure: without the clinic's numbers, or without the token."""
    return (
        not (center.whatsapp_phone_number_id and center.whatsapp_business_account_id)
        or center.whatsapp_token_state == TOKEN_MISSING
    )


def _schedule_rows(request: HttpRequest, rules: Any, templates: Any) -> list[dict[str, Any]]:
    names = {row.sysid: row.name for row in _schedules(request)}
    by_template = {row.sysid: row.name for row in templates}
    return [
        {
            "row": row,
            "schedule": names.get(row.schedule_id, gettext("Agenda que você não lê")),
            "template": by_template.get(row.template_id, ""),
        }
        for row in rules
    ]


@require_GET
@clinic_page()
def settings(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The app's one screen in Configurações › Mensagens e portal: it only leads to the first tab (#228)."""
    return redirect("med_messages:settings_reminders", organization_id)


@require_GET
@clinic_page()
def settings_reminders(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The tab Lembretes: the reminders of each schedule, and whether WhatsApp can take them."""
    center = _settings_center(request)
    if center is None:
        return _start(organization_id)
    service = _service()
    rules = service.reminder_rules(actor=request.user)
    return render(
        request,
        "med_messages/settings.html",
        {
            "organization_id": organization_id,
            "settings_section": "reminders",
            "rules": _schedule_rows(request, rules, service.templates(actor=request.user)),
            "whatsapp_off": _whatsapp_off(center),
        },
    )


def _token_url(organization_id: UUID) -> str:
    """Where the token is written: the app's page of the core, which encrypts it and never shows it again."""
    from django.urls import reverse

    return reverse("application-admin", args=(organization_id, "med_messages"))


def _connection(request: HttpRequest, organization_id: UUID, center: Any) -> dict[str, Any]:
    """The three steps of the clinic's WhatsApp and the one that is next, from what the app knows.

    Whether Meta approved the templates is not known here: that step never says it is done.
    """
    from django.urls import reverse

    numbers = bool(center.whatsapp_phone_number_id and center.whatsapp_business_account_id)
    token = center.whatsapp_token_state
    whatsapp_url = reverse("med_messages:settings_whatsapp", args=(organization_id,))
    check = {
        "label": gettext("Conferir de novo") if token else gettext("Conferir"),
        "url": reverse("med_messages:settings_whatsapp_check", args=(organization_id,)),
        "icon": "refresh",
        "method": "post",
        "fields": {},
    }
    write = {"label": gettext("Gravar o token"), "url": _token_url(organization_id), "icon": "key"}
    now: dict[str, Any] = {}
    if not numbers:
        now = {
            "eyebrow": gettext("Passo 1 de 3"),
            "title": gettext("Faltam os números da sua conta"),
            "detail": gettext("Copie os dois números do WhatsApp Manager e salve abaixo."),
            "primary": {"label": gettext("Preencher os números"), "url": f"{whatsapp_url}#numeros"},
        }
    elif token == TOKEN_MISSING:
        now = {
            "eyebrow": gettext("Passo 2 de 3"),
            "title": gettext("Falta gravar o token"),
            "detail": gettext(
                "Sem ele, nenhuma mensagem sai pelo WhatsApp. Você copia o token na página da Meta; ele fica cifrado "
                "e não aparece de novo."
            ),
            "primary": write,
            "secondary": {**check, "label": gettext("Já gravei")},
        }
    states = {
        TOKEN_STORED: ("completed", gettext("Gravado")),
        TOKEN_MISSING: ("pending", gettext("Falta gravar")),
        "": ("withdrawn", gettext("A conferir")),
    }
    done, todo = ("completed", gettext("Feito")), ("pending", gettext("Falta preencher"))
    steps = [
        {
            "title": gettext("1. Copie os dois números da sua conta"),
            "detail": gettext("No WhatsApp Manager, em Números de telefone."),
            "state": done if numbers else todo,
        },
        {
            "title": gettext("2. Grave o token do WhatsApp"),
            "detail": gettext("Em Aplicativos, Mensagens."),
            "state": states.get(token, states[""]),
            "action": check if token == "" else (None if token == TOKEN_STORED else write),
        },
        {
            "title": gettext("3. Confira os modelos aprovados"),
            "detail": gettext("O nome de cada modelo aqui precisa ser o do aprovado na Meta."),
            "state": ("withdrawn", gettext("A conferir")),
            "action": {
                "label": gettext("Ver modelos"),
                "url": reverse("med_messages:settings_templates", args=(organization_id,)),
            },
        },
    ]
    return {"now": now, "steps": steps}


@clinic_page()
def settings_whatsapp(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The tab WhatsApp: what is missing to turn it on, the clinic's numbers at Meta and who pays."""
    from .service_api import InboxService

    center = _settings_center(request)
    if center is None:
        return _start(organization_id)
    form = forms.WhatsAppForm(
        request.POST if request.method == "POST" else None,
        initial={
            "phone_number_id": center.whatsapp_phone_number_id,
            "business_account_id": center.whatsapp_business_account_id,
        },
    )
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                with transaction.atomic():
                    _service().connect_whatsapp(
                        actor=request.user,
                        phone_number_id=form.cleaned_data["phone_number_id"].strip(),
                        business_account_id=form.cleaned_data["business_account_id"].strip(),
                        expected_revision=_revision(request),
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                _add_errors(form, error)
            except Conflict as error:
                form.add_error(None, _conflict(error))
            else:
                messages.success(request, gettext("Números da conta salvos."))
                return redirect("med_messages:settings_whatsapp", organization_id)
    return render(
        request,
        "med_messages/settings_whatsapp.html",
        {
            "organization_id": organization_id,
            "settings_section": "whatsapp",
            "center": center,
            "form": form,
            "inbox_on": InboxService().is_set_up(actor=request.user),
            **_connection(request, organization_id, center),
        },
        status=status,
    )


@require_POST
@clinic_page()
def settings_whatsapp_check(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Look again whether the token is stored: a job does it, since a page reads no secret."""
    try:
        with transaction.atomic():
            _service().check_whatsapp(actor=request.user)
    except (NotFound, Forbidden):
        raise Http404 from None
    messages.success(request, gettext("Conferência pedida. Atualize a página em alguns segundos."))
    return redirect("med_messages:settings_whatsapp", organization_id)


@clinic_page()
def settings_rule_add(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """A new reminder: the schedule, how long before, and the template."""
    _center(request)
    service = _service()
    reminders = [row for row in service.templates(actor=request.user) if row.kind == "med_messages.reminder"]
    form = forms.RuleForm(
        request.POST if request.method == "POST" else None, schedules=_schedules(request), templates=reminders
    )
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            values = form.cleaned_data
            try:
                with transaction.atomic():
                    service.add_reminder_rule(
                        actor=request.user,
                        schedule_id=UUID(values["schedule"]),
                        hours_before=values["hours_before"],
                        template_id=UUID(values["template"]),
                        idempotency_key=f"rule-{values['schedule']}-{values['hours_before']}",
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                _add_errors(form, error, {"schedule_id": "schedule", "template_id": "template"})
            except Conflict as error:
                form.add_error(None, _conflict(error))
            else:
                messages.success(
                    request, gettext("Lembrete criado. Vale para as consultas marcadas a partir de agora.")
                )
                return redirect("med_messages:settings_reminders", organization_id)
    return render(
        request,
        "med_messages/settings_rule.html",
        {"organization_id": organization_id, "settings_section": "reminders", "form": form},
        status=status,
    )


@require_POST
@clinic_page()
def settings_rule(request: HttpRequest, organization_id: UUID, rule_id: UUID) -> HttpResponse:
    """Turn a reminder rule on or off (the button of its row)."""
    service = _service()
    try:
        rule = next((row for row in service.reminder_rules(actor=request.user) if row.sysid == rule_id), None)
        if rule is None:
            raise Http404
        with transaction.atomic():
            service.set_reminder_rule(
                actor=request.user,
                rule_id=rule_id,
                is_active=request.POST.get("is_active") == "1",
                template_id=rule.template_id,
                expected_revision=_revision(request),
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except (InvalidInput, Conflict) as error:
        text = _conflict(error) if isinstance(error, Conflict) else _errors(error)
        messages.error(request, text)
    else:
        messages.success(request, gettext("Lembrete atualizado."))
    return redirect("med_messages:settings_reminders", organization_id)


@require_GET
@clinic_page()
def settings_templates(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The tab Modelos: the text of each kind of message and the template it goes as on WhatsApp."""
    if _settings_center(request) is None:
        return _start(organization_id)
    return render(
        request,
        "med_messages/settings_templates.html",
        {
            "organization_id": organization_id,
            "settings_section": "templates",
            "templates": [
                {"row": row, "kind": kind_label(row.kind)} for row in _service().templates(actor=request.user)
            ],
        },
    )


@clinic_page()
def settings_template(request: HttpRequest, organization_id: UUID, template_id: UUID | None = None) -> HttpResponse:
    """A new template, or the one of ``template_id``: name, text and the WhatsApp template it goes as."""
    service = _service()
    try:
        center = service.center(actor=request.user)
        current = None
        if template_id is not None:
            current = next((row for row in service.templates(actor=request.user) if row.sysid == template_id), None)
            if current is None:
                raise Http404
    except NotFound:
        raise Http404 from None
    if not center.writable:
        raise Http404
    initial = (
        {"name": current.name, "body": current.body, "whatsapp_template": current.whatsapp_template}
        if current
        else {"kind": "med_messages.reminder"}
    )
    form = forms.TemplateForm(
        request.POST or None, initial=initial, kinds=services.KINDS.items(), editing=current is not None
    )
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            values = form.cleaned_data
            try:
                with transaction.atomic():
                    if current is None:
                        service.create_template(
                            actor=request.user,
                            kind=values["kind"],
                            name=values["name"],
                            body=values["body"],
                            whatsapp_template=values["whatsapp_template"],
                            idempotency_key=f"template-{values['kind']}-{hashlib.sha256(values['name'].encode()).hexdigest()[:16]}",
                        )
                    else:
                        service.update_template(
                            actor=request.user,
                            template_id=current.sysid,
                            name=values["name"],
                            body=values["body"],
                            whatsapp_template=values["whatsapp_template"],
                            expected_revision=_revision(request),
                        )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                _add_errors(form, error)
            except Conflict as error:
                form.add_error(None, _conflict(error))
            else:
                messages.success(request, gettext("Modelo salvo."))
                return redirect("med_messages:settings_templates", organization_id)
    return render(
        request,
        "med_messages/settings_template.html",
        {
            "organization_id": organization_id,
            "form": form,
            "settings_section": "templates",
            "current": current,
            "placeholders": services.PLACEHOLDERS,
        },
        status=status,
    )


# ------------------------------------------------------------------------- satisfaction survey (#91)


@clinic_page()
def settings_survey_add(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Turn the survey on in a schedule."""
    _center(request)
    service = _service()
    templates = [row for row in service.templates(actor=request.user) if row.kind == "med_messages.survey"]
    form = forms.SurveyRuleForm(
        request.POST if request.method == "POST" else None, schedules=_schedules(request), templates=templates
    )
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            values = form.cleaned_data
            try:
                with transaction.atomic():
                    service.add_survey_rule(
                        actor=request.user,
                        schedule_id=UUID(values["schedule"]),
                        hours_after=values["hours_after"],
                        template_id=UUID(values["template"]),
                        idempotency_key=f"survey-{values['schedule']}",
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                _add_errors(form, error, {"schedule_id": "schedule", "template_id": "template"})
            except Conflict as error:
                form.add_error(None, _conflict(error))
            else:
                messages.success(
                    request, gettext("Pesquisa ligada. Vale para as consultas concluídas a partir de agora.")
                )
                return redirect("med_messages:settings_surveys", organization_id)
    return render(
        request,
        "med_messages/settings_survey.html",
        {"organization_id": organization_id, "settings_section": "surveys", "form": form},
        status=status,
    )


@require_POST
@clinic_page()
def settings_survey(request: HttpRequest, organization_id: UUID, rule_id: UUID) -> HttpResponse:
    """Turn a schedule's survey on or off (the button of its row)."""
    try:
        with transaction.atomic():
            _service().set_survey_rule(
                actor=request.user,
                rule_id=rule_id,
                is_active=request.POST.get("is_active") == "1",
                expected_revision=_revision(request),
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except (InvalidInput, Conflict) as error:
        messages.error(request, _conflict(error) if isinstance(error, Conflict) else _errors(error))
    else:
        messages.success(request, gettext("Pesquisa atualizada."))
    return redirect("med_messages:settings_surveys", organization_id)


def _moved(request: HttpRequest, route: str, organization_id: UUID) -> HttpResponse:
    from django.urls import reverse

    query = request.META.get("QUERY_STRING", "")
    return redirect(reverse(route, args=(organization_id,)) + (f"?{query}" if query else ""))


@require_GET
@clinic_page()
def survey_report(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The old address of the report (before #228): a tab of the settings now, with the period asked for."""
    return _moved(request, "med_messages:settings_surveys", organization_id)


@require_GET
@clinic_page()
def settings_surveys(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The tab Pesquisa: the NPS by professional in a period (the last 30 days first) and the schedules that ask."""
    from datetime import timedelta

    from django.utils import timezone

    if _settings_center(request) is None:
        return _start(organization_id)
    service = _service()
    today = timezone.localdate()
    form = forms.PeriodForm(request.GET or {"date_from": today - timedelta(days=29), "date_to": today})
    rows: tuple[Any, ...] = ()
    status = 200
    if form.is_valid():
        try:
            rows = service.survey_report(
                actor=request.user, date_from=form.cleaned_data["date_from"], date_to=form.cleaned_data["date_to"]
            )
        except (NotFound, Forbidden):
            raise Http404 from None
        except InvalidInput as error:
            form.add_error(None, _errors(error))
            status = 400
    else:
        status = 400
    return render(
        request,
        "med_messages/survey_report.html",
        {
            "organization_id": organization_id,
            "settings_section": "surveys",
            "form": form,
            "rows": rows,
            "surveys": _schedule_rows(
                request, service.survey_rules(actor=request.user), service.templates(actor=request.user)
            ),
        },
        status=status,
    )


@require_GET
@clinic_page()
def usage(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The old address of the usage (before #228): a page of the settings now, with the month asked for."""
    return _moved(request, "med_messages:settings_usage", organization_id)


@require_GET
@clinic_page()
def settings_usage(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Uso das mensagens (#92), from the tab WhatsApp: what went in a month, by channel, and the estimated WhatsApp cost."""
    from django.utils import timezone

    if _settings_center(request) is None:
        return _start(organization_id)
    form = forms.MonthForm(request.GET or {"month": timezone.localdate().strftime("%Y-%m")})
    rows: tuple[Any, ...] = ()
    status = 200
    if form.is_valid():
        try:
            rows = _service().month_usage(actor=request.user, month=form.cleaned_data["month"])
        except (NotFound, Forbidden):
            raise Http404 from None
    else:
        status = 400
    lines = [
        {
            "channel": services.CHANNELS.get(row.channel, row.channel),
            "category": services.CATEGORIES.get(row.category, row.category) if row.channel == "whatsapp" else "—",
            "sent": row.sent,
            "delivered": row.delivered,
            "read": row.read,
            "failed": row.failed,
            "cost": row.estimated_cost,
        }
        for row in rows
    ]
    costs = [row.estimated_cost for row in rows if row.estimated_cost is not None]
    return render(
        request,
        "med_messages/usage.html",
        {
            "organization_id": organization_id,
            "form": form,
            "rows": lines,
            "settings_section": "whatsapp",
            "total_sent": sum(row.sent for row in rows),
            "total_cost": sum(costs) if costs else None,
        },
        status=status,
    )


# ------------------------------------------------------------------------------------ campaigns (#129)

CAMPAIGN_STATUS = {
    # The five fixed tones of the base: scheduled and sending are under way, done is success.
    "scheduled": "queued",
    "running": "running",
    "done": "completed",
    "cancelled": "cancelled",
}


def _campaign_row(item: Any, templates: dict[UUID, str]) -> dict[str, Any]:
    from .models import Campaign

    labels = dict(Message.Status.choices)
    counts = dict(item.messages)
    went = sum(counts.get(code, 0) for code in ("sent", "delivered", "read"))
    parts = [gettext("%(count)s enviadas") % {"count": went}] if went else []
    for code in ("queued", "blocked", "failed", "cancelled"):
        if counts.get(code):
            parts.append(f"{counts[code]} {str(labels[code]).lower()}")
    segment = str(services.SEGMENTS.get(item.segment, item.segment))
    if item.segment == "inactive":
        segment = ngettext("Inativos há %(months)s mês", "Inativos há %(months)s meses", item.inactive_months) % {
            "months": item.inactive_months
        }
    return {
        "item": item,
        "segment": segment,
        "template": templates.get(item.template_id, ""),
        "status_code": CAMPAIGN_STATUS.get(item.status, item.status),
        "status_label": dict(Campaign.Status.choices).get(item.status, item.status),
        "messages": " · ".join(parts),
        "open": item.status in ("scheduled", "running"),
    }


def _campaign_templates(request: HttpRequest) -> list[Any]:
    try:
        return [row for row in _service().templates(actor=request.user) if row.kind == services.CAMPAIGN_KIND]
    except (NotFound, Forbidden):
        raise Http404 from None


@require_GET
@clinic_page()
def campaigns(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Campanhas (#129): the campaigns scheduled and sent, each with what came of it."""
    try:
        rows = _service().campaigns(actor=request.user)
    except (NotFound, Forbidden):
        raise Http404 from None
    names = {row.sysid: row.name for row in _campaign_templates(request)}
    return render(
        request,
        "med_messages/campaigns.html",
        {"organization_id": organization_id, "rows": [_campaign_row(row, names) for row in rows]},
    )


@clinic_page()
def campaign_new(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """A new campaign, to a ready-made segment, on a page of its own (#228)."""
    _center(request)
    templates = _campaign_templates(request)
    form = forms.CampaignForm(request.POST if request.method == "POST" else None, templates=templates)
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            values = form.cleaned_data
            try:
                with transaction.atomic():
                    _service().schedule_campaign(
                        actor=request.user,
                        name=values["name"],
                        segment=values["segment"],
                        inactive_months=values["inactive_months"] if values["segment"] == "inactive" else None,
                        template_id=UUID(values["template"]),
                        send_at=values["send_at"],
                        idempotency_key=f"campaign-{values['request_key']}",
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                _add_errors(form, error, {"template_id": "template", "send_at": "send_date"})
            else:
                messages.success(request, gettext("Campanha agendada. Só recebe quem consentiu com campanhas."))
                return redirect("med_messages:campaigns", organization_id)
    return render(
        request,
        "med_messages/campaign_new.html",
        {"organization_id": organization_id, "form": form, "has_templates": bool(templates)},
        status=status,
    )


@clinic_page()
def campaign_cancel(request: HttpRequest, organization_id: UUID, campaign_id: UUID) -> HttpResponse:
    """GET: what cancelling does. POST: the campaign cancelled; what is still queued does not go."""
    if request.method != "POST":
        try:
            rows = _service().campaigns(actor=request.user)
        except (NotFound, Forbidden):
            raise Http404 from None
        found = next((row for row in rows if row.sysid == campaign_id), None)
        if found is None:
            raise Http404
        row = _campaign_row(found, {})
        if not row["open"]:
            messages.error(request, str(CONFLICTS["campaign_closed"]))
            return redirect("med_messages:campaigns", organization_id)
        return render(
            request,
            "med_messages/campaign_cancel.html",
            {
                "organization_id": organization_id,
                "row": row,
                "consequences": [
                    gettext("As mensagens que ainda não saíram não serão enviadas."),
                    gettext("As que já saíram não voltam."),
                    gettext("Para enviar de novo, crie outra campanha."),
                ],
            },
        )
    try:
        with transaction.atomic():
            _service().cancel_campaign(
                actor=request.user, campaign_id=campaign_id, expected_revision=_revision(request)
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except Conflict as error:
        messages.error(request, _conflict(error))
    else:
        messages.success(request, gettext("Campanha cancelada. O que estava na fila não sai."))
    return redirect("med_messages:campaigns", organization_id)
