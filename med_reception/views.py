"""Pages of the Recepção app: every read and write goes through ReceptionService and Medvita Core's services.

The address of a device is shown once, in the answer to the POST that added it (never in a
redirect, an address or a log): whoever loses it revokes the device and adds another.
"""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_POST

from applications.med_patients.service_api import PatientService, clinic_page
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from . import forms
from .integration import DEVICE_DOMAIN
from .models import CheckIn, Device
from .service_api import ReceptionService, _rooms


def _service() -> ReceptionService:
    return ReceptionService()


def conflict_text(error: Conflict) -> str:
    texts = {
        "stale_revision": gettext("O registro mudou desde que a página abriu. Atualize a página e tente de novo."),
        "already_set_up": gettext("A recepção já foi configurada nesta organização."),
        "not_arrived": gettext("Só se chama no painel quem já teve a chegada registrada."),
    }
    return texts.get(error.code, gettext("A operação conflita com o estado atual."))


def _errors(error: InvalidInput) -> str:
    return " ".join(str(text) for texts in error.errors.values() for text in texts)


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("expected_revision", ""))
    except ValueError:
        return 0


@require_GET
@clinic_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Recepção: today's calls to the panel and how the patients told their arrival."""
    service = _service()
    try:
        desk = service.desk(actor=request.user)
    except NotFound:
        return render(request, "med_reception/empty.html", {"organization_id": organization_id})
    labels = dict(CheckIn.Via.choices)
    counts = [(labels[via], total) for via, total in service.check_ins(actor=request.user)]
    return render(
        request,
        "med_reception/home.html",
        {
            "organization_id": organization_id,
            "desk": desk,
            "calls": service.calls(actor=request.user),
            "counts": counts,
        },
    )


@require_POST
def call(request: HttpRequest, organization_id: UUID, appointment_id: UUID) -> HttpResponse:
    """ "Chamar no painel" of the appointment page: the call, then back to the appointment."""
    try:
        with transaction.atomic():
            called = _service().call(actor=request.user, appointment_id=appointment_id)
    except (NotFound, Forbidden):
        raise Http404 from None
    except Conflict as error:
        messages.error(request, conflict_text(error))
    else:
        if called.times > 1:
            messages.success(request, gettext("Chamada repetida no painel."))
        else:
            messages.success(request, gettext("Paciente chamado no painel: %(label)s.") % {"label": called.label})
    return redirect("med_scheduling:appointment", organization_id, appointment_id)


def _managed(request: HttpRequest) -> Any:
    try:
        desk = _service().desk(actor=request.user)
    except NotFound:
        raise Http404 from None
    if not desk.manages:
        raise Http404
    return desk


@clinic_page()
def devices(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Painéis e totens: the devices of the reception, the form that adds one and, once, its address."""
    desk = _managed(request)
    service = _service()
    rooms = _rooms(request.user)
    form = forms.DeviceForm(request.POST or None, rooms=rooms)
    issued, status = None, 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            data = form.cleaned_data
            try:
                with transaction.atomic():
                    issued = service.add_device(
                        actor=request.user,
                        kind=data["kind"],
                        name=data["name"],
                        room_id=UUID(data["room"]) if data["room"] and data["kind"] == Device.Kind.PANEL else None,
                        idempotency_key=request.POST.get("idempotency_key", "")[:200] or str(uuid.uuid4()),
                    )
            except (NotFound, Forbidden):
                raise Http404 from None
            except InvalidInput as error:
                form.add_error(None, _errors(error))
            else:
                status = 200
                form = forms.DeviceForm(rooms=rooms)
    names = {room.sysid: room.name for room in rooms}
    kinds = dict(Device.Kind.choices)
    rows = [(row, names.get(row.room_id, ""), kinds[row.kind]) for row in service.devices(actor=request.user)]
    return render(
        request,
        "med_reception/devices.html",
        {
            "organization_id": organization_id,
            "desk": desk,
            "form": form,
            "rows": rows,
            "issued": issued,
            "device_domain": DEVICE_DOMAIN,
            "idempotency_key": str(uuid.uuid4()),
        },
        status=status,
    )


@require_POST
def revoke(request: HttpRequest, organization_id: UUID, device_id: UUID) -> HttpResponse:
    _managed(request)
    try:
        with transaction.atomic():
            _service().revoke_device(actor=request.user, device_id=device_id, expected_revision=_revision(request))
    except (NotFound, Forbidden):
        raise Http404 from None
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    else:
        messages.success(request, gettext("Dispositivo revogado: ele para de funcionar na próxima atualização."))
    return redirect("med_reception:devices", organization_id)


@require_POST
def link_sending(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """Turn on or off the check-in link the Mensagens app sends before the appointment."""
    _managed(request)
    try:
        with transaction.atomic():
            _service().set_link_sending(
                actor=request.user, enabled=request.POST.get("enabled") == "1", expected_revision=_revision(request)
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except InvalidInput as error:
        messages.error(request, _errors(error))
    except Conflict as error:
        messages.error(request, conflict_text(error))
    else:
        messages.success(request, gettext("Envio do link de check-in atualizado."))
    return redirect("med_reception:devices", organization_id)


@clinic_page()
def setup(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The step "Recepção" of the clinic setup assistant: the desk, given to the reception and the professionals."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.organizations import OrganizationService

    flow = PatientService().setup_flow(actor=request.user, current="med_reception.desk")
    service = _service()
    if service.is_set_up(actor=request.user):
        return render(
            request, "med_reception/setup.html", {"organization_id": organization_id, "setup_flow": flow, "done": True}
        )
    try:
        groups = OrganizationService().groups(actor=request.user, page_size=100).items
    except Forbidden:
        raise Http404 from None
    access = AccessService()
    initial: dict[str, list[str]] = {"writer_groups": [], "reader_groups": []}
    for profile in ("med_patients.reception", "med_patients.physician", "med_patients.health_professional"):
        group = access.profile_group(actor=request.user, profile_id=profile)
        if group is not None:
            initial["writer_groups"].append(str(group.sysid))
    # An empty choice posts nothing: the form is bound by the method, not by the data.
    form = forms.SetupForm(request.POST if request.method == "POST" else None, groups=groups, initial=initial)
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
                messages.success(request, gettext("Recepção configurada."))
                return redirect("med_patients:clinic_setup", organization_id)
    return render(
        request,
        "med_reception/setup.html",
        {"organization_id": organization_id, "setup_flow": flow, "form": form, "done": False},
        status=status,
    )
