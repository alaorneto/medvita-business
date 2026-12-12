"""The public page of a reminder's link (#89): the patient confirms or cancels the appointment.

The core checks the link (``/l/<org>/<token>/``: unknown, expired, used or of another organization
is its neutral page), throttles it and audits it, and calls ``answer`` in ``system_context`` of the
organization. The page shows only the date, the time and the place; a POST that is not refused
spends the link's only use.
"""

from __future__ import annotations

from typing import Any

from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.service_api.public_links import PublicLinkPage, PublicLinkVisit

from . import services
from .models import Message

TEMPLATE = "med_messages/public_answer.html"
ACTIVE = {"scheduled", "confirmed"}
ACTIONS = {"confirm": "confirmed", "cancel": "cancelled"}
REFUSALS = {
    "rescheduled": gettext_lazy("O horário desta consulta mudou. Fale com a clínica."),
    "started": gettext_lazy("Esta consulta já começou e não pode mais ser respondida por aqui."),
    "invalid_transition": gettext_lazy("Esta consulta não pode mais ser confirmada ou cancelada por aqui."),
}


def _page(context: dict[str, Any], status: int = 200) -> PublicLinkPage:
    return PublicLinkPage(TEMPLATE, context, status=status)


def answer(visit: PublicLinkVisit) -> PublicLinkPage:
    """GET: the appointment and the two buttons. POST ``action=confirm|cancel``: the answer."""
    from applications.med_scheduling.service_api import SchedulingService

    row = Message.objects.filter(pk=visit.record_id, link_id=visit.link_id).first()
    if row is None or row.subject_id is None or row.subject_starts_at is None:
        return _page({"closed": gettext("Este link não pode ser usado.")}, status=404)
    scheduling = SchedulingService()
    try:
        notice = scheduling.appointment_notice(actor=None, appointment_id=row.subject_id)
    except NotFound:
        return _page({"closed": gettext("Este link não pode ser usado.")}, status=404)
    values = services.notice_values(notice)
    context: dict[str, Any] = {"data": values["data"], "hora": values["hora"], "local": values["local"]}
    if notice.starts_at != row.subject_starts_at:
        return _page({**context, "closed": REFUSALS["rescheduled"]}, status=409)
    if notice.status not in ACTIVE:
        return _page({**context, "closed": REFUSALS["invalid_transition"]}, status=409)
    if visit.method != "POST":
        return _page({**context, "confirmed": notice.status == "confirmed"})
    action = visit.form.get("action", "")
    if action not in ACTIONS:
        return _page({**context, "error": gettext("Escolha confirmar ou cancelar.")}, status=400)
    method = scheduling.confirm_by_patient if action == "confirm" else scheduling.cancel_by_patient
    try:
        method(actor=None, appointment_id=row.subject_id, expected_starts_at=row.subject_starts_at)
    except Conflict as error:
        text = REFUSALS.get(error.code, REFUSALS["invalid_transition"])
        return _page({**context, "closed": text}, status=409)
    except (NotFound, Forbidden, InvalidInput):
        return _page({"closed": gettext("Este link não pode ser usado.")}, status=404)
    row.answer, row.answered_at = ACTIONS[action], timezone.now()
    row.save(update_fields={"answer", "answered_at"})
    return _page({**context, "done": row.answer})
