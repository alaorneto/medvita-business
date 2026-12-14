"""The reminder's link (#89): the patient confirms or cancels on the core's public page, once.

The scenario is the one of ``test_reminders``: a schedule with a reminder 48 hours before, the
WhatsApp double, and the clock moved to the send time. The link is the last variable of the message.
"""

from __future__ import annotations

import re
from datetime import timedelta
from unittest import mock
from urllib.parse import urlsplit

import pytest
from django.test import Client

from applications.med_scheduling.service_api import SchedulingService
from skeleton.service_api.public_links import PublicLinkVisit
from skeleton.testing.jobs import run_pending_jobs

from ..models import Message
from . import scenario
from .scenario import PHONE, PUBLIC_URL

ready = scenario.ready
whatsapp = scenario.whatsapp

LINK = re.compile(r"^/l/[0-9a-f-]{36}/[A-Za-z0-9_-]+/$")


@pytest.fixture
def sent(ready, whatsapp):
    """A reminder sent with its link: (scenario, appointment, message, path of the link)."""
    patient = ready.patient()
    booked = ready.book(patient)
    (message,) = ready.messages(patient)
    ready.at(message.send_at + timedelta(seconds=30))
    (outgoing,) = whatsapp.sent
    url = outgoing.variables[-1]
    assert url.startswith(PUBLIC_URL)
    return ready, booked, patient, urlsplit(url).path


def message_row(ready, **lookup):
    with ready.clinic.as_system():
        return Message.objects.get(**lookup)


def status_of(ready, appointment_id):
    with ready.clinic.as_system():
        return SchedulingService().appointment_notice(actor=None, appointment_id=appointment_id).status


def test_the_link_carries_no_personal_data(sent):
    """Unit (#89): the path is the organization and an opaque token; the message keeps only the link id."""
    ready, booked, patient, path = sent
    assert LINK.match(path)
    token = path.rstrip("/").rsplit("/", 1)[-1]
    assert str(patient.sysid) not in path and str(booked.sysid) not in path and PHONE not in path
    row = message_row(ready, subject_id=booked.sysid)
    assert row.link_id is not None
    assert all(token not in str(getattr(row, field.attname)) for field in Message._meta.concrete_fields)


def test_confirming_by_the_link_confirms_the_appointment_once(sent):
    """Acceptance (#89): the link confirms, shows only date, time and place, and is not used twice."""
    ready, booked, patient, path = sent
    client = Client()
    page = client.get(path)
    html = page.content.decode()
    assert page.status_code == 200 and "Confirmar consulta" in html and "Consultório Central" in html
    assert "Dra. Ana" not in html and "Maria" not in html and "Consulta" not in html.replace("consulta", "")
    done = client.post(path, {"action": "confirm"})
    assert done.status_code == 200 and "Consulta confirmada" in done.content.decode()
    assert status_of(ready, booked.sysid) == "confirmed"
    (message,) = ready.messages(patient)
    assert (message.answer, message.answered_at is not None) == ("confirmed", True)
    assert client.post(path, {"action": "cancel"}).status_code == 404
    assert client.get(path).status_code == 404
    assert status_of(ready, booked.sysid) == "confirmed"


def test_cancelling_by_the_link_cancels_the_appointment_and_its_other_reminders(sent):
    ready, booked, patient, path = sent
    with ready.clinic.as_user(ready.side.admin) as admin:
        from ..service_api import MessagesService

        MessagesService().add_reminder_rule(
            actor=admin,
            schedule_id=ready.schedule.sysid,
            hours_before=3,
            template_id=ready.rule.template_id,
            idempotency_key="3h",
        )
    with ready.clinic.as_system():
        from ..reminders import plan

        plan(booked.sysid)
    done = Client().post(path, {"action": "cancel"})
    assert done.status_code == 200 and "Consulta cancelada" in done.content.decode()
    run_pending_jobs()
    assert status_of(ready, booked.sysid) == "cancelled"
    rows = {row.status: row for row in ready.messages(patient)}
    assert rows["sent"].answer == "cancelled"
    assert (rows["cancelled"].reason, len(rows)) == ("appointment_cancelled", 2)


def test_an_unknown_action_spends_nothing(sent):
    ready, booked, patient, path = sent
    client = Client()
    assert client.post(path, {"action": "delete"}).status_code == 400
    assert client.post(path, {"action": "confirm"}).status_code == 200


def test_an_altered_or_expired_link_is_refused(sent):
    """Negatives (#89): a changed token and a link past the start get the core's neutral page."""
    ready, booked, patient, path = sent
    altered = path[:-3] + ("A" if path[-3] != "A" else "B") + path[-2:]
    assert Client().get(altered).status_code == 404
    assert Client().post(altered, {"action": "confirm"}).status_code == 404
    with mock.patch("django.utils.timezone.now", return_value=booked.starts_at + timedelta(minutes=1)):
        assert Client().post(path, {"action": "cancel"}).status_code == 404
    assert status_of(ready, booked.sysid) == "scheduled"


def test_an_appointment_already_started_is_not_cancelled_by_the_link(sent):
    """Acceptance (#89): even inside the link's validity, the schedule refuses a started appointment."""
    from ..answers import answer

    ready, booked, patient, path = sent
    row = message_row(ready, subject_id=booked.sysid)
    visit = PublicLinkVisit(
        organization_id=ready.clinic.org_a.pk,
        link_id=row.link_id,
        scope="med_messages.answer",
        table_key="med_messages.message",
        record_id=row.pk,
        method="POST",
        form={"action": "cancel"},
    )
    with (
        ready.clinic.as_system(),
        mock.patch("django.utils.timezone.now", return_value=booked.starts_at + timedelta(minutes=5)),
    ):
        page = answer(visit)
    assert page.status == 409 and "já começou" in str(page.context["closed"])
    assert status_of(ready, booked.sysid) == "scheduled"
    assert message_row(ready, pk=row.pk).answer == ""


def test_a_rescheduled_appointment_is_not_answered_by_the_old_link(sent):
    ready, booked, patient, path = sent
    with ready.clinic.as_user(ready.side.reception) as actor:
        SchedulingService().reschedule(
            actor=actor,
            appointment_id=booked.sysid,
            starts_at=booked.starts_at + timedelta(days=7),
            expected_revision=booked.revision,
        )
    run_pending_jobs()
    page = Client().get(path)
    assert page.status_code == 409 and "mudou" in page.content.decode()
    assert Client().post(path, {"action": "confirm"}).status_code == 409
    assert status_of(ready, booked.sysid) == "scheduled"


def test_without_a_public_address_the_reminder_with_a_link_fails(ready, whatsapp, settings):
    settings.SKELETON_PUBLIC_URL = ""
    patient = ready.patient()
    ready.book(patient)
    (message,) = ready.messages(patient)
    ready.at(message.send_at + timedelta(seconds=30))
    assert whatsapp.sent == []
    (after,) = ready.messages(patient)
    assert (after.status, after.reason) == ("failed", "link_unavailable")
