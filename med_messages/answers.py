"""The public pages of the messages' links: confirm or cancel (#89), take a freed time (#90), answer a survey (#91).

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


OFFER_TEMPLATE = "med_messages/public_offer.html"
OFFER_GONE = gettext_lazy("Esta oferta não vale mais. Você continua na lista de espera.")


def offer(visit: PublicLinkVisit) -> PublicLinkPage:
    """GET: the freed time and the two buttons. POST ``action=accept|decline``: take it or pass it on."""
    from applications.med_scheduling.service_api import SchedulingService

    from .waitlist import offer_next

    row = Message.objects.filter(pk=visit.record_id, link_id=visit.link_id, kind="med_messages.waitlist_offer").first()
    scheduling = SchedulingService()
    notice = None
    if row is not None and row.subject_id and row.waitlist_entry_id and row.subject_starts_at:
        try:
            notice = scheduling.appointment_notice(actor=None, appointment_id=row.subject_id)
        except NotFound:
            notice = None
    if notice is None:
        return PublicLinkPage(OFFER_TEMPLATE, {"closed": gettext("Este link não pode ser usado.")}, status=404)
    values = services.notice_values(notice)
    context: dict[str, Any] = {"data": values["data"], "hora": values["hora"], "local": values["local"]}
    if row.subject_starts_at <= timezone.now():
        return PublicLinkPage(OFFER_TEMPLATE, {**context, "closed": OFFER_GONE}, status=409)
    if visit.method != "POST":
        return PublicLinkPage(OFFER_TEMPLATE, context)
    action = visit.form.get("action", "")
    if action == "decline":
        row.answer, row.answered_at = "declined", timezone.now()
        row.save(update_fields={"answer", "answered_at"})
        offer_next(row.subject_id)
        return PublicLinkPage(OFFER_TEMPLATE, {**context, "done": "declined"})
    if action != "accept":
        error = gettext("Escolha aceitar ou recusar o horário.")
        return PublicLinkPage(OFFER_TEMPLATE, {**context, "error": error}, status=400)
    try:
        scheduling.book_from_waitlist_by_patient(
            actor=None,
            entry_id=row.waitlist_entry_id,
            schedule_id=notice.schedule_id,
            starts_at=row.subject_starts_at,
        )
    except Conflict as error:
        if error.code == "slot_taken":
            # A refused answer (4xx) changes nothing: the core rolls the visit back and keeps the link.
            taken = gettext("Este horário já foi ocupado por outro paciente. Você continua na lista de espera.")
            return PublicLinkPage(OFFER_TEMPLATE, {**context, "closed": taken}, status=409)
        return PublicLinkPage(OFFER_TEMPLATE, {**context, "closed": OFFER_GONE}, status=409)
    except (NotFound, Forbidden, InvalidInput):
        return PublicLinkPage(OFFER_TEMPLATE, {**context, "closed": OFFER_GONE}, status=409)
    row.answer, row.answered_at = "accepted", timezone.now()
    row.save(update_fields={"answer", "answered_at"})
    return PublicLinkPage(OFFER_TEMPLATE, {**context, "done": "accepted"})


SURVEY_TEMPLATE = "med_messages/public_survey.html"
SCORES = tuple(range(11))


def survey(visit: PublicLinkVisit) -> PublicLinkPage:
    """GET: the 0-10 score and the comment. POST: the answer, once (the link has one use)."""
    from django.db import IntegrityError, transaction

    from applications.med_scheduling.service_api import SchedulingService

    from .models import SurveyResponse

    row = Message.objects.filter(pk=visit.record_id, link_id=visit.link_id, kind="med_messages.survey").first()
    notice = None
    if row is not None and row.subject_id:
        try:
            notice = SchedulingService().appointment_notice(actor=None, appointment_id=row.subject_id)
        except NotFound:
            notice = None
    if notice is None:
        return PublicLinkPage(SURVEY_TEMPLATE, {"closed": gettext("Este link não pode ser usado.")}, status=404)
    values = services.notice_values(notice)
    context: dict[str, Any] = {"data": values["data"], "profissional": values["profissional"], "scores": SCORES}
    if row.answer:
        return PublicLinkPage(SURVEY_TEMPLATE, {**context, "closed": gettext("Esta pesquisa já foi respondida.")}, 409)
    if visit.method != "POST":
        return PublicLinkPage(SURVEY_TEMPLATE, context)
    score_text = visit.form.get("score", "")
    comment = visit.form.get("comment", "").strip()
    errors = []
    if score_text not in {str(value) for value in SCORES}:
        errors.append(gettext("Escolha uma nota de 0 a 10."))
    if len(comment) > 1000:
        errors.append(gettext("Escreva um comentário de até 1000 caracteres."))
    if errors:
        return PublicLinkPage(SURVEY_TEMPLATE, {**context, "error": " ".join(errors), "comment": comment}, 400)
    try:
        with transaction.atomic():
            SurveyResponse(
                organization_id=row.organization_id,
                center_id=row.center_id,
                message=row,
                schedule_id=notice.schedule_id,
                professional_name=notice.professional_name[:200],
                score=int(score_text),
                comment=comment,
            ).save()
    except IntegrityError:
        return PublicLinkPage(SURVEY_TEMPLATE, {**context, "closed": gettext("Esta pesquisa já foi respondida.")}, 409)
    row.answer, row.answered_at = "answered", timezone.now()
    row.save(update_fields={"answer", "answered_at"})
    return PublicLinkPage(SURVEY_TEMPLATE, {**context, "done": True})


UNSUBSCRIBE_TEMPLATE = "med_messages/public_unsubscribe.html"


def unsubscribe(visit: PublicLinkVisit) -> PublicLinkPage:
    """GET: one button to stop the campaigns. POST: the marketing consent revoked, at once (#129).

    The GET changes nothing, since a message app may open the link to preview it; the patient's one
    tap is the button. The page names only the clinic, never the patient or the campaign.
    """
    from applications.med_patients.service_api import PatientService

    row = (
        Message.objects.select_related("campaign")
        .filter(pk=visit.record_id, link_id=visit.link_id, kind=services.CAMPAIGN_KIND)
        .first()
    )
    if row is None or row.campaign is None:
        return PublicLinkPage(UNSUBSCRIBE_TEMPLATE, {"closed": gettext("Este link não pode ser usado.")}, status=404)
    context: dict[str, Any] = {"clinic": row.campaign.clinic_name}
    if visit.method != "POST":
        return PublicLinkPage(UNSUBSCRIBE_TEMPLATE, context)
    try:
        PatientService().revoke_consent_by_patient(
            actor=None, patient_id=row.patient_id, purpose=services.MARKETING_PURPOSE
        )
    except Conflict as error:
        if error.code != "not_granted":
            return PublicLinkPage(
                UNSUBSCRIBE_TEMPLATE, {"closed": gettext("Este link não pode ser usado.")}, status=409
            )
        # Already without the consent (revoked at the clinic, or by another message): the answer is the same.
    except (NotFound, Forbidden, InvalidInput):
        return PublicLinkPage(UNSUBSCRIBE_TEMPLATE, {"closed": gettext("Este link não pode ser usado.")}, status=404)
    row.answer, row.answered_at = "unsubscribed", timezone.now()
    row.save(update_fields={"answer", "answered_at"})
    return PublicLinkPage(UNSUBSCRIBE_TEMPLATE, {**context, "done": True})
