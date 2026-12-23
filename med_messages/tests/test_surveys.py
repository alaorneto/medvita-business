"""The satisfaction survey (#91): queued when an appointment is completed, answered once by its link.

The scenario is ``scenario.ready`` (the WhatsApp double, the clock moved to the send time); the
appointment is checked in and completed with the clock at its time, as the schedule requires.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest import mock
from urllib.parse import urlsplit

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from applications.med_scheduling.service_api import SchedulingService
from skeleton.service_api import Conflict, InvalidInput

from .. import services
from ..models import SurveyResponse
from ..service_api import MessagesService
from . import scenario

ready = scenario.ready
whatsapp = scenario.whatsapp
SURVEY = "med_messages.survey"


def survey_template(ready):
    with ready.clinic.as_user(ready.side.admin) as admin:
        return next(row for row in MessagesService().templates(actor=admin) if row.kind == SURVEY)


def turn_on(ready, hours=2):
    template = survey_template(ready)
    with ready.clinic.as_user(ready.side.admin) as admin:
        return MessagesService().add_survey_rule(
            actor=admin,
            schedule_id=ready.schedule.sysid,
            hours_after=hours,
            template_id=template.sysid,
            idempotency_key="survey",
        )


def complete(ready, booked):
    scheduling = SchedulingService()
    with ready.clinic.as_user(ready.side.reception) as actor:
        with mock.patch("django.utils.timezone.now", return_value=booked.starts_at - timedelta(minutes=10)):
            arrived = scheduling.check_in(actor=actor, appointment_id=booked.sysid, expected_revision=booked.revision)
        with mock.patch("django.utils.timezone.now", return_value=booked.starts_at + timedelta(minutes=20)):
            scheduling.complete(actor=actor, appointment_id=booked.sysid, expected_revision=arrived.revision)
    # The completion's event is stamped with the clock of the completion: it is delivered from then on.
    ready.at(booked.starts_at + timedelta(minutes=21))


def surveys(ready, patient):
    return [row for row in ready.messages(patient) if row.kind == SURVEY]


def test_nps(subtests):
    """Unit (#91): promoters 9-10 minus detractors 0-6, in percent, rounded half away from zero."""
    for scores, expected in (
        ([10, 9, 8, 7, 6, 0], (6, 2, 2, 2, 0)),
        ([10, 10, 9], (3, 3, 0, 0, 100)),
        ([0], (1, 0, 0, 1, -100)),
        ([], (0, 0, 0, 0, 0)),
        ([9, 9, 6], (3, 2, 0, 1, 33)),
        ([9, 8, 8, 8, 8, 8, 8, 8], (8, 1, 7, 0, 13)),
        ([6, 8, 8, 8, 8, 8, 8, 8], (8, 0, 7, 1, -13)),
    ):
        with subtests.test(scores=scores):
            result = services.nps(scores)
            assert (
                result["answers"],
                result["promoters"],
                result["passives"],
                result["detractors"],
                result["score"],
            ) == expected


def test_a_completed_appointment_gets_the_survey_and_one_answer(ready, whatsapp):
    """Integration (#91): completion -> queue -> send -> answer by the link -> report by professional."""
    turn_on(ready)
    patient = ready.patient()
    booked = ready.book(patient)
    whatsapp.sent.clear()
    complete(ready, booked)
    (survey,) = surveys(ready, patient)
    assert survey.status == "queued" and survey.send_at > timezone.now() + timedelta(hours=1)
    ready.at(survey.send_at + timedelta(seconds=30))
    (sent,) = whatsapp.sent
    assert sent.template == "medvita_pesquisa_satisfacao" and "Dra. Ana" in sent.text
    path = urlsplit(sent.variables[-1]).path
    client = Client()
    page = client.get(path)
    assert page.status_code == 200 and "Dra. Ana" in page.content.decode() and "Maria" not in page.content.decode()
    assert client.post(path, {"score": "11"}).status_code == 400
    done = client.post(path, {"score": "9", "comment": "Atendimento pontual."})
    assert done.status_code == 200 and "Resposta registrada" in done.content.decode()
    assert surveys(ready, patient)[0].answer == "answered"
    # The report's days are the clinic's (#179), whatever the active zone.
    today = timezone.now().astimezone(scenario.SP).date()
    with ready.clinic.as_user(ready.side.admin) as admin:
        (row,) = MessagesService().survey_report(actor=admin, date_from=today, date_to=today)
    assert (row.professional_name, row.answers, row.nps, row.average) == ("Dra. Ana", 1, 100, Decimal("9.0"))
    assert row.comments == ("Atendimento pontual.",)


def test_answering_twice_is_refused(ready, whatsapp):
    """Negative (#91): the link takes one answer; a second one gets the neutral page and changes nothing."""
    turn_on(ready)
    patient = ready.patient()
    booked = ready.book(patient)
    whatsapp.sent.clear()
    complete(ready, booked)
    (survey,) = surveys(ready, patient)
    ready.at(survey.send_at + timedelta(seconds=30))
    path = urlsplit(whatsapp.sent[0].variables[-1]).path
    assert Client().post(path, {"score": "3"}).status_code == 200
    assert Client().post(path, {"score": "10"}).status_code == 404
    with ready.clinic.as_system():
        assert [answer.score for answer in SurveyResponse.objects.all()] == [3]


def test_a_survey_turned_off_is_not_sent(ready, whatsapp):
    """Acceptance (#91): off before the completion, nothing is queued; off after, the queued one does not go."""
    rule = turn_on(ready)
    first = ready.patient()
    booked = ready.book(first)
    complete(ready, booked)
    (queued,) = surveys(ready, first)
    with ready.clinic.as_user(ready.side.admin) as admin:
        MessagesService().set_survey_rule(
            actor=admin, rule_id=rule.sysid, is_active=False, expected_revision=rule.revision
        )
    second = ready.patient(full_name="Bruno Melo", phone="61977770002", email="bruno@example.test")
    complete(ready, ready.book(second))
    assert surveys(ready, second) == []
    whatsapp.sent.clear()
    ready.at(queued.send_at + timedelta(seconds=30))
    assert whatsapp.sent == []
    assert [(row.status, row.reason) for row in surveys(ready, first)] == [("cancelled", "survey_off")]


def test_without_a_survey_or_consent_nothing_goes(ready, whatsapp):
    patient = ready.patient()
    complete(ready, ready.book(patient))
    assert surveys(ready, patient) == []
    turn_on(ready)
    silent = ready.patient(full_name="Ana Lima", phone="61977770001", email="ana@example.test", consent=False)
    complete(ready, ready.book(silent))
    assert [(row.status, row.reason) for row in surveys(ready, silent)] == [("blocked", "no_consent")]


def test_survey_rules_refuse_bad_hours_and_a_second_one(ready, subtests):
    template = survey_template(ready)
    with ready.clinic.as_user(ready.side.admin) as admin:
        for hours in (0, 73, "2"):
            with subtests.test(hours=hours), pytest.raises(InvalidInput):
                MessagesService().add_survey_rule(
                    actor=admin,
                    schedule_id=ready.schedule.sysid,
                    hours_after=hours,
                    template_id=template.sysid,
                    idempotency_key=f"h{hours}",
                )
        with pytest.raises(InvalidInput):
            MessagesService().add_survey_rule(
                actor=admin,
                schedule_id=ready.schedule.sysid,
                hours_after=2,
                template_id=ready.rule.template_id,
                idempotency_key="reminder-template",
            )
    turn_on(ready)
    with ready.clinic.as_user(ready.side.admin) as admin, pytest.raises(Conflict) as twice:
        MessagesService().add_survey_rule(
            actor=admin,
            schedule_id=ready.schedule.sysid,
            hours_after=5,
            template_id=template.sysid,
            idempotency_key="again",
        )
    assert twice.value.code == "survey_exists"


def test_the_settings_turn_the_survey_on_and_only_the_admin_sees_the_report(ready):
    org = ready.clinic.org_a.pk
    admin = Client()
    admin.force_login(ready.side.admin)
    created = admin.post(
        reverse("med_messages:settings_survey_add", args=(org,)),
        {"schedule": str(ready.schedule.sysid), "hours_after": "4", "template": str(survey_template(ready).sysid)},
    )
    assert created.status_code == 302
    with ready.clinic.as_user(ready.side.admin) as actor:
        assert [row.hours_after for row in MessagesService().survey_rules(actor=actor)] == [4]
    report = admin.get(reverse("med_messages:settings_surveys", args=(org,)))
    assert report.status_code == 200 and "Nenhuma resposta no período." in report.content.decode()
    assert "Agenda da Dra. Ana" in report.content.decode()
    old = admin.get(reverse("med_messages:survey_report", args=(org,)))
    assert old.url == reverse("med_messages:settings_surveys", args=(org,))
    reception = Client()
    reception.force_login(ready.side.reception)
    assert reception.get(reverse("med_messages:settings_surveys", args=(org,))).status_code in (403, 404)
