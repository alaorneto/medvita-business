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
from .models import Message
from .service_api import MessagesService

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
        "kind": services.KINDS.get(item.kind, item.kind),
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


def _setup_flow(request: HttpRequest) -> Any:
    return PatientService().setup_flow(actor=request.user, current="med_messages.center")


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "Mensagens" of the clinic setup assistant: the center, read by the groups chosen."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = _setup_flow(request)
    service = _service()
    context: dict[str, Any] = {"organization_id": organization_id, "setup_flow": flow}
    if service.is_set_up(actor=request.user):
        return render(request, "med_messages/setup.html", {**context, "done": True})
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    access = AccessService()
    initial = []
    for profile in READER_PROFILES:
        group = access.profile_group(actor=request.user, profile_id=profile)
        if group is not None:
            initial.append(str(group.sysid))
    form = forms.SetupForm(request.POST or None, groups=groups, initial={"reader_groups": initial})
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
                messages.success(request, gettext("Mensagens configuradas."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(request, "med_messages/setup.html", {**context, "form": form, "done": False}, status=status)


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


def _settings_context(request: HttpRequest, organization_id: UUID, **forms_given: Any) -> dict[str, Any]:
    service = _service()
    try:
        center = service.center(actor=request.user)
        templates = service.templates(actor=request.user)
        rules = service.reminder_rules(actor=request.user)
        surveys = service.survey_rules(actor=request.user)
    except NotFound:
        raise Http404 from None
    if not center.writable:
        raise Http404
    schedules = _schedules(request)
    names = {row.sysid: row.name for row in schedules}
    by_template = {row.sysid: row for row in templates}
    reminders = [row for row in templates if row.kind == "med_messages.reminder"]
    survey_templates = [row for row in templates if row.kind == "med_messages.survey"]
    return {
        "organization_id": organization_id,
        "center": center,
        "templates": [{"row": row, "kind": services.KINDS.get(row.kind, row.kind)} for row in templates],
        "rules": [
            {
                "row": row,
                "schedule": names.get(row.schedule_id, gettext("Agenda que você não lê")),
                "template": by_template[row.template_id].name if row.template_id in by_template else "",
            }
            for row in rules
        ],
        "whatsapp_form": forms_given.get("whatsapp_form")
        or forms.WhatsAppForm(
            initial={
                "phone_number_id": center.whatsapp_phone_number_id,
                "business_account_id": center.whatsapp_business_account_id,
            }
        ),
        "rule_form": forms_given.get("rule_form") or forms.RuleForm(schedules=schedules, templates=reminders),
        "surveys": [
            {
                "row": row,
                "schedule": names.get(row.schedule_id, gettext("Agenda que você não lê")),
                "template": by_template[row.template_id].name if row.template_id in by_template else "",
            }
            for row in surveys
        ],
        "survey_form": forms_given.get("survey_form")
        or forms.SurveyRuleForm(schedules=schedules, templates=survey_templates),
        "placeholders": services.PLACEHOLDERS,
    }


@require_GET
@clinic_page()
def settings(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Configurações › Mensagens: the reminders of each schedule, the templates and the clinic's WhatsApp."""
    return render(request, "med_messages/settings.html", _settings_context(request, organization_id))


@require_POST
@clinic_page()
def settings_whatsapp(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    form = forms.WhatsAppForm(request.POST)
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
            messages.success(request, gettext("WhatsApp da clínica salvo."))
            return redirect("med_messages:settings", organization_id)
    context = _settings_context(request, organization_id, whatsapp_form=form)
    return render(request, "med_messages/settings.html", context, status=400)


@require_POST
@clinic_page()
def settings_rule_add(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    service = _service()
    try:
        reminders = [row for row in service.templates(actor=request.user) if row.kind == "med_messages.reminder"]
    except NotFound:
        raise Http404 from None
    form = forms.RuleForm(request.POST, schedules=_schedules(request), templates=reminders)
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
            messages.success(request, gettext("Lembrete criado. Vale para as consultas marcadas a partir de agora."))
            return redirect("med_messages:settings", organization_id)
    context = _settings_context(request, organization_id, rule_form=form)
    return render(request, "med_messages/settings.html", context, status=400)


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
    return redirect("med_messages:settings", organization_id)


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
                return redirect("med_messages:settings", organization_id)
    return render(
        request,
        "med_messages/settings_template.html",
        {
            "organization_id": organization_id,
            "form": form,
            "current": current,
            "placeholders": services.PLACEHOLDERS,
        },
        status=status,
    )


# ------------------------------------------------------------------------- satisfaction survey (#91)


@require_POST
@clinic_page()
def settings_survey_add(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    service = _service()
    try:
        templates = [row for row in service.templates(actor=request.user) if row.kind == "med_messages.survey"]
    except NotFound:
        raise Http404 from None
    form = forms.SurveyRuleForm(request.POST, schedules=_schedules(request), templates=templates)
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
            messages.success(request, gettext("Pesquisa ligada. Vale para as consultas concluídas a partir de agora."))
            return redirect("med_messages:settings", organization_id)
    context = _settings_context(request, organization_id, survey_form=form)
    return render(request, "med_messages/settings.html", context, status=400)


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
    return redirect("med_messages:settings", organization_id)


@require_GET
@clinic_page()
def survey_report(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Configurações › Pesquisa de satisfação: the NPS by professional in a period (the last 30 days first)."""
    from datetime import timedelta

    from django.utils import timezone

    today = timezone.localdate()
    form = forms.PeriodForm(request.GET or {"date_from": today - timedelta(days=29), "date_to": today})
    rows: tuple[Any, ...] = ()
    status = 200
    if form.is_valid():
        try:
            rows = _service().survey_report(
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
        {"organization_id": organization_id, "form": form, "rows": rows},
        status=status,
    )


@require_GET
@clinic_page()
def usage(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Configurações › Uso das mensagens (#92): what went in a month, by channel, and the estimated WhatsApp cost."""
    from django.utils import timezone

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


def _campaigns_context(request: HttpRequest, organization_id: UUID, form: Any = None) -> dict[str, Any]:
    service = _service()
    try:
        rows = service.campaigns(actor=request.user)
        templates = [row for row in service.templates(actor=request.user) if row.kind == services.CAMPAIGN_KIND]
    except (NotFound, Forbidden):
        raise Http404 from None
    names = {row.sysid: row.name for row in templates}
    return {
        "organization_id": organization_id,
        "rows": [_campaign_row(row, names) for row in rows],
        "form": form or forms.CampaignForm(templates=templates),
        "has_templates": bool(templates),
    }


@clinic_page()
def campaigns(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Campanhas (#129): the campaigns scheduled and a new one, to a ready-made segment."""
    if request.method not in ("GET", "POST"):
        return HttpResponse(status=405)
    if request.method == "GET":
        return render(request, "med_messages/campaigns.html", _campaigns_context(request, organization_id))
    service = _service()
    try:
        templates = [row for row in service.templates(actor=request.user) if row.kind == services.CAMPAIGN_KIND]
    except NotFound:
        raise Http404 from None
    form = forms.CampaignForm(request.POST, templates=templates)
    if form.is_valid():
        values = form.cleaned_data
        try:
            with transaction.atomic():
                service.schedule_campaign(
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
    context = _campaigns_context(request, organization_id, form=form)
    return render(request, "med_messages/campaigns.html", context, status=400)


@require_POST
@clinic_page()
def campaign_cancel(request: HttpRequest, organization_id: UUID, campaign_id: UUID) -> HttpResponse:
    """Cancel a campaign (the button of its row): what is still queued does not go."""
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
