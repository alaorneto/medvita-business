"""The reminder's link (#89, #228): the patient confirms, moves or cancels on the core's public page.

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


def inputs(html):
    """The hidden fields of the page's form, as a browser would send them."""
    return dict(re.findall(r'<input type="hidden" name="(acao|inicio|de|quando)" value="([^"]*)"', html))


def ask(client, path, action, query=None):
    """Open the page of ``action`` and send its form: what a person does."""
    page = client.get(path, {"acao": action, **(query or {})} if action != "confirmar" else {})
    assert page.status_code == 200
    return client.post(path, {**inputs(page.content.decode()), "acao": action})


def publish(ready, enabled=True):
    """The schedule and its kind in the online booking, as the portal needs too."""
    scheduling = SchedulingService()
    with ready.clinic.as_user(ready.side.admin) as admin:
        kind = next(row for row in scheduling.appointment_types(actor=admin) if row.sysid == ready.kind.sysid)
        if not kind.online_booking:
            scheduling.update_appointment_type(
                actor=admin, type_id=kind.sysid, changes=(("online_booking", True),), expected_revision=kind.revision
            )
    with ready.clinic.as_user(ready.side.reception) as actor:
        schedule = scheduling.schedule(actor=actor, schedule_id=ready.schedule.sysid)
        scheduling.set_online_booking(
            actor=actor,
            schedule_id=schedule.sysid,
            enabled=enabled,
            min_notice_hours=0,
            horizon_days=60,
            expected_revision=schedule.revision,
        )


def ask_closed(path, booked):
    return Client().post(path, {"acao": "cancelar", "inicio": booked.starts_at.isoformat()}).status_code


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


def test_confirming_by_the_link_and_opening_it_again(sent):
    """Acceptance (#228): it confirms, says so, and the link still shows the answer until the appointment."""
    ready, booked, patient, path = sent
    client = Client()
    page = client.get(path)
    html = page.content.decode()
    assert page.status_code == 200 and "Responda até a hora da consulta." in html and "Com Dra. Ana." in html
    assert html.index("Confirmar consulta") < html.index("Cancelar consulta")
    assert "Maria" not in html and "Psiquiatria" not in html and str(booked.sysid) not in html
    done = ask(client, path, "confirmar")
    assert done.status_code == 200 and "Presença confirmada. Esperamos você." in done.content.decode()
    assert status_of(ready, booked.sysid) == "confirmed"
    (message,) = ready.messages(patient)
    assert (message.answer, message.answered_at is not None) == ("confirmed", True)
    again = client.get(path)
    html = again.content.decode()
    assert again.status_code == 200 and "Você já confirmou. Não precisa fazer mais nada." in html
    assert "Se não puder ir, avise por aqui." in html and "Confirmar consulta" not in html
    assert ask(client, path, "cancelar").status_code == 200
    assert status_of(ready, booked.sysid) == "cancelled"


def test_the_clinic_is_at_the_foot_with_its_phone_and_the_way_there(sent):
    ready, booked, patient, path = sent
    assert "Falar com a clínica" not in Client().get(path).content.decode()  # No phone in the agenda.
    with ready.clinic.as_user(ready.side.admin) as admin:
        practice = SchedulingService().practice(actor=admin)
        SchedulingService().update_practice(
            actor=admin,
            changes=(("phone", "(61) 3333-0000"), ("address", "Rua A, 10"), ("city", "Brasília"), ("state", "DF")),
            expected_revision=practice.revision,
        )
    html = Client().get(path).content.decode()
    assert "Falar com a clínica" in html and 'href="tel:6133330000"' in html and "Rua A, 10, Brasília/DF" in html
    # Not published online: the clinic moves it, by phone.
    assert "Ligar para remarcar" in html and "?acao=remarcar" not in html
    assert "maps/search" in html and "(61) 3333-0000" in html
    # Also on the way to an answer: the pages that cancel and move (#227).
    for action in ("cancelar", "remarcar"):
        assert "Falar com a clínica" in Client().get(path, {"acao": action}).content.decode()
    done = ask(Client(), path, "confirmar").content.decode()
    assert "Como chegar" in done and "query=Consult%C3%B3rio+Central%2C+Rua+A" in done


def test_cancelling_says_what_happens_first_and_cancels_the_other_reminders(sent):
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
    client = Client()
    question = client.get(path, {"acao": "cancelar"}).content.decode()
    assert "Cancelar sua consulta?" in question and "O horário fica livre para outra pessoa." in question
    assert "Se você já pagou, fale com a clínica sobre o valor." in question
    assert status_of(ready, booked.sysid) == "scheduled"  # Looking at it changes nothing.
    done = ask(client, path, "cancelar")
    html = done.content.decode()
    assert done.status_code == 200 and "Consulta cancelada" in html and "fale com a clínica" in html
    assert "Marcar outra consulta" not in html  # Nothing published online.
    run_pending_jobs()
    assert status_of(ready, booked.sysid) == "cancelled"
    rows = {row.status: row for row in ready.messages(patient)}
    assert rows["sent"].answer == "cancelled"
    assert (rows["cancelled"].reason, len(rows)) == ("appointment_cancelled", 2)
    # The link says it is cancelled, and takes nothing more.
    again = client.get(path)
    assert again.status_code == 200 and "Consulta cancelada" in again.content.decode()
    assert client.post(path, {"acao": "confirmar", "inicio": booked.starts_at.isoformat()}).status_code == 409
    assert status_of(ready, booked.sysid) == "cancelled"


def test_moving_by_the_link_as_the_portal_does(sent):
    """Acceptance (#228): the week of free times, what changes, and the appointment at the new time."""
    ready, booked, patient, path = sent
    publish(ready)
    client = Client()
    assert "?acao=remarcar" in client.get(path).content.decode()
    monday = (booked.starts_at + timedelta(days=7)).astimezone(scenario.SP)
    week = {"de": monday.date().isoformat()}
    page = client.get(path, {"acao": "remarcar", **week}).content.decode()
    assert "Nada muda até você tocar em Mudar." in page and "Voltar sem mudar" in page and "Mudar para" not in page
    chosen = monday.replace(hour=10, minute=0)
    query = {**week, "quando": chosen.isoformat()}
    page = client.get(path, {"acao": "remarcar", **query}).content.decode()
    assert "O que muda" in page and "Horário de antes" in page
    assert f"Mudar para {chosen.strftime('%d/%m')}, às 10:00" in page
    assert status_of(ready, booked.sysid) == "scheduled"
    done = ask(client, path, "remarcar", query)
    html = done.content.decode()
    assert done.status_code == 200 and "Consulta remarcada." in html and "Mandaremos um lembrete" in html
    with ready.clinic.as_system():
        notice = SchedulingService().appointment_notice(actor=None, appointment_id=booked.sysid)
    assert notice.starts_at == chosen
    answered = [row.answer for row in ready.messages(patient) if row.answer]
    assert answered == ["rescheduled"]


def test_a_time_taken_meanwhile_or_not_offered_moves_nothing(sent):
    ready, booked, patient, path = sent
    client = Client()
    post = {"acao": "remarcar", "inicio": booked.starts_at.isoformat()}
    target = (booked.starts_at + timedelta(days=7)).astimezone(scenario.SP).replace(hour=9)
    refused = client.post(path, {**post, "quando": target.isoformat()})
    assert refused.status_code == 409 and "fale com a clínica" in refused.content.decode()
    publish(ready)
    assert client.post(path, post).status_code == 400
    ready.hour = 9
    ready.book(ready.patient(full_name="Outra Pessoa", phone="61988880000", email=""), day=target.date())
    taken = client.post(path, {**post, "de": target.date().isoformat(), "quando": target.isoformat()})
    assert taken.status_code == 409 and "Este horário acabou de ser ocupado" in taken.content.decode()
    with ready.clinic.as_system():
        notice = SchedulingService().appointment_notice(actor=None, appointment_id=booked.sysid)
    assert notice.starts_at == booked.starts_at


def test_an_unknown_action_or_a_page_without_the_time_changes_nothing(sent):
    ready, booked, patient, path = sent
    client = Client()
    assert client.post(path, {"acao": "delete"}).status_code == 400
    for seen in ({}, {"inicio": "amanhã"}, {"inicio": (booked.starts_at + timedelta(hours=1)).isoformat()}):
        assert client.post(path, {"acao": "cancelar", **seen}).status_code == 409
    assert status_of(ready, booked.sysid) == "scheduled"
    assert client.post(path, {"acao": "confirmar", "inicio": booked.starts_at.isoformat()}).status_code == 200


def test_an_altered_or_expired_link_is_refused(sent):
    """Negatives (#89): a changed token and a link past the start get the core's neutral page."""
    ready, booked, patient, path = sent
    altered = path[:-3] + ("A" if path[-3] != "A" else "B") + path[-2:]
    assert Client().get(altered).status_code == 404
    assert Client().post(altered, {"acao": "confirmar"}).status_code == 404
    with mock.patch("django.utils.timezone.now", return_value=booked.starts_at + timedelta(minutes=1)):
        assert ask_closed(path, booked) == 404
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
        form={"acao": "cancelar", "inicio": booked.starts_at.isoformat()},
    )
    with (
        ready.clinic.as_system(),
        mock.patch("django.utils.timezone.now", return_value=booked.starts_at + timedelta(minutes=5)),
    ):
        page = answer(visit)
    assert page.status == 409 and "já começou" in str(page.context["closed"])
    assert status_of(ready, booked.sysid) == "scheduled"
    assert message_row(ready, pk=row.pk).answer == ""


def test_the_clinic_moving_it_meanwhile_wins_over_the_page_the_patient_had_open(sent):
    """Acceptance (#228): the page open shows the old time; the answer takes nothing and shows the new one."""
    ready, booked, patient, path = sent
    client = Client()
    old = inputs(client.get(path).content.decode())
    moved_to = booked.starts_at + timedelta(days=7)
    with ready.clinic.as_user(ready.side.reception) as actor:
        SchedulingService().reschedule(
            actor=actor, appointment_id=booked.sysid, starts_at=moved_to, expected_revision=booked.revision
        )
    run_pending_jobs()
    for action in ("confirmar", "cancelar"):
        page = client.post(path, {**old, "acao": action})
        assert page.status_code == 409 and "O horário desta consulta mudou." in page.content.decode()
        assert moved_to.astimezone(scenario.SP).strftime("%d/%m") in page.content.decode()
    assert status_of(ready, booked.sysid) == "scheduled"
    assert ask(client, path, "confirmar").status_code == 200  # With the new time in front of them, it counts.
    assert status_of(ready, booked.sysid) == "confirmed"


def test_without_a_public_address_the_reminder_with_a_link_fails(ready, whatsapp, settings):
    settings.SKELETON_PUBLIC_URL = ""
    patient = ready.patient()
    ready.book(patient)
    (message,) = ready.messages(patient)
    ready.at(message.send_at + timedelta(seconds=30))
    assert whatsapp.sent == []
    (after,) = ready.messages(patient)
    assert (after.status, after.reason) == ("failed", "link_unavailable")
