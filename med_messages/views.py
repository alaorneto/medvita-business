"""Pages of the Messages app: every read and write goes through MessagesService and the other apps' services.

The patient's tab shows the kind, the channel and the situation of each message, never the phone,
the e-mail or the text: the contact is Medvita Core's and is not copied here.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_GET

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
