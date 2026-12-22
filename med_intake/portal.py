"""The answer of a pre-visit form in the patient portal (#47), for this app's own portal page.

``answer`` is not a service method: the page it returns is this app's, drawn by its own view
(``portal_views.answer``). It authorizes as ``IntakeService.portal_requests`` does: only a pending
request of a patient the portal links to the person, before the deadline and of an appointment
still to happen; any other is ``NotFound``. A POST locks the request.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.utils.formats import date_format

from skeleton.service_api import Forbidden, NotFound, as_uuid

from . import public
from .service_api import IntakeService, portal_rows

TEMPLATE = "med_intake/portal_answer.html"


def _zone(actor: Any) -> ZoneInfo:
    from applications.med_patients.service_api import clinic_timezone

    try:
        return ZoneInfo(clinic_timezone(actor=actor).name)
    except (ValueError, KeyError):
        return ZoneInfo("UTC")


def answer(*, actor: Any, request_id: UUID, post: bool, form: Mapping[str, str]) -> tuple[str, dict[str, Any], int]:
    """A step of the answer, without the birth date: the template, its context and the HTTP status."""
    from django.db import transaction

    from applications.med_scheduling.service_api import SchedulingService
    from skeleton.tenancy.context import current_context

    if not current_context().external:
        raise Forbidden()
    pk = as_uuid(request_id, field="request_id")
    with transaction.atomic():
        found = next(iter(portal_rows(actor, lock=post, only=pk)), None)
        if found is None:
            raise NotFound()
        row, appointment, _patients = found
        local = appointment.starts_at.astimezone(_zone(actor))
        when = {
            "date": date_format(local, "d/m/Y"),
            "time": date_format(local, "H:i"),
            "appointment_code": appointment.code,
            # Every practice: the agenda does not say in the portal which one the appointment is of.
            "clinics": SchedulingService().clinic_contacts(actor=actor),
        }
        if post and form.get("step") == "submit":
            sent = IntakeService().submit_in_portal(actor=actor, request_id=pk)
            if sent.answered:
                page = public.portal_sent(None, when=when, missing="")
            else:
                row.refresh_from_db()
                page = public.portal_sent(row, when=when, missing=sent.missing_section)
        else:
            page = public.answer_in_portal(row, when=when, post=post, form=dict(form))
    return TEMPLATE, dict(page.context), page.status
