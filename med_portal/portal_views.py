"""Pages of the portal: only services marked ``allow_external``, authorized by the app's link with the person."""

from __future__ import annotations

from uuid import UUID

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_safe

from skeleton.web.views import portal_page

from .service_api import PortalService


@portal_page
@require_safe
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    """The patients the person acts for, with what the portal shows of each."""
    patients = PortalService().my_patients(actor=request.user)
    return render(request, "med_portal/portal_home.html", {"organization_id": organization_id, "patients": patients})
