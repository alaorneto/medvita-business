"""The renewal of a prescription in the patient portal (#131): the person asks, the author decides in the queue."""

from __future__ import annotations

from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods

from applications.med_scheduling.service_api import SchedulingService
from skeleton.service_api import InvalidInput
from skeleton.web.views import portal_page

from .integration import RENEWAL
from .service_api import PrescriptionService


@portal_page
@require_http_methods(["GET", "HEAD", "POST"])
def renewals(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The prescriptions the person may ask to renew, and the answer of the last request of each."""
    service = PrescriptionService()
    errors: dict[str, list[str]] = {}
    if request.method == "POST":
        try:
            with transaction.atomic():
                service.request_renewal(
                    actor=request.user,
                    prescription_id=request.POST.get("prescription_id", ""),
                    note=request.POST.get("note", ""),
                )
        except InvalidInput as refused:
            errors = refused.errors
        else:
            messages.success(request, gettext("Pedido enviado ao médico. A resposta aparece nesta página."))
            return HttpResponseRedirect(request.path)
    rows = service.portal_renewables(actor=request.user)
    context = {
        "organization_id": organization_id,
        "renewables": rows,
        "errors": errors,
        "status_domain": RENEWAL,
        "clinics": SchedulingService().clinic_contacts(actor=request.user),
    }
    return render(request, "med_prescription/portal_renewals.html", context, status=400 if errors else 200)
