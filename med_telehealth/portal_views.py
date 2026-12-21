"""The patient's entry into the teleconsultation from the portal (#133): to the room's page, where the term is accepted."""

from __future__ import annotations

from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import redirect
from django.utils.translation import gettext
from django.views.decorators.http import require_POST

from skeleton.service_api import Conflict, NotFound
from skeleton.web.views import portal_page

from .service_api import TelehealthService


@portal_page
@require_POST
def enter(request: HttpRequest, organization_id: UUID, appointment_id: UUID) -> HttpResponse:
    """A short link of the patient to the room's page; its address is only in the redirect."""
    try:
        with transaction.atomic():
            issued = TelehealthService().portal_enter(actor=request.user, appointment_id=appointment_id)
    except NotFound:
        raise Http404 from None
    except Conflict as error:
        texts = {
            "not_open_yet": gettext("A sala abre 15 minutos antes da consulta."),
            "ended": gettext("Esta teleconsulta já terminou."),
            "closed": gettext("Esta teleconsulta foi cancelada ou passou a presencial."),
        }
        messages.error(request, texts.get(error.code, gettext("A sala não está disponível agora.")))
        return redirect("web:portal-organization", organization_id)
    response = HttpResponseRedirect(issued.url, status=303)
    response["Cache-Control"] = "no-store"
    return response
