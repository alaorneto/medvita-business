"""What the lists of the agenda say of a message (#228): the reminder at the reception, the offer at the waitlist."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from applications.med_scheduling.service_api import SchedulingService
from skeleton.service_api import InvalidInput, NotFound

from .. import marks
from ..models import Message
from ..service_api import MessagesService, MessageState
from . import scenario
from .test_waitlist import cancel, later, offer_waitlist, waiting

ready = scenario.ready
whatsapp = scenario.whatsapp


def said(ready, rows, *ids, who="reception"):
    with ready.clinic.as_user(getattr(ready.side, who)) as actor:
        found = SchedulingService().row_marks(actor=actor, rows=rows, ids=ids)
    return {item.row_id: (item.kind, item.text, item.tone) for item in found if item.code.startswith("med_messages.")}


def update(ready, message, **values):
    with ready.clinic.as_system():
        row = Message.objects.get(pk=message.sysid)
        for name, value in values.items():
            setattr(row, name, value)
        row.save(update_fields=set(values))


def test_the_words_of_each_state(subtests):
    row, now = uuid.uuid4(), timezone.now()
    for values, words in (
        ({"status": "queued"}, ("Ainda não saiu", "neutral")),
        ({"status": "delivered"}, ("Entregue", "neutral")),
        ({"status": "read"}, ("Lido, sem resposta", "warning")),
        ({"status": "read", "answer": "confirmed"}, ("Respondido", "success")),
        ({"status": "failed", "reason": "invalid_recipient"}, ("Não entregue", "danger")),
        ({"status": "blocked", "reason": "no_consent"}, ("Não aceita mensagem", "neutral")),
        ({"status": "blocked", "reason": "no_channel"}, ("Não enviado", "danger")),
    ):
        with subtests.test(reminder=values):
            assert marks.reminder_words(MessageState(row_id=row, **values)) == words
    for values, words in (
        ({"status": "queued"}, ("Oferta na fila", "neutral")),
        ({"status": "failed"}, ("Oferta não entregue", "danger")),
        ({"status": "read", "answer": "declined"}, ("Não quis o horário", "neutral")),
        ({"status": "read", "answer": "accepted"}, None),
    ):
        with subtests.test(offer=values):
            assert marks.offer_words(MessageState(row_id=row, **values)) == words
    sent = marks.offer_words(MessageState(row_id=row, status="sent", at=now - timedelta(days=3)))
    assert sent[0] == f"Recebeu a oferta em {timezone.localtime(now - timedelta(days=3)):%d/%m}"


def test_the_reminder_of_the_time_the_appointment_has_now(ready, whatsapp, subtests):
    patient = ready.patient()
    booked = ready.book(patient)
    (message,) = ready.messages(patient)
    assert said(ready, "appointment", booked.sysid) == {booked.sysid: ("reminder", "Ainda não saiu", "neutral")}
    ready.at(message.send_at + timedelta(seconds=30))
    assert said(ready, "appointment", booked.sysid)[booked.sysid][1] == "Enviado"
    update(ready, message, status="failed", last_error="invalid_recipient")
    assert said(ready, "appointment", booked.sysid)[booked.sysid][1:] == ("Não entregue", "danger")
    with subtests.test("the desk of the day shows it"):
        client = Client()
        client.force_login(ready.side.reception)
        day = timezone.localtime(booked.starts_at).date().isoformat()
        page = client.get(reverse("med_scheduling:reception", args=(ready.clinic.org_a.pk,)), {"date": day})
        assert page.status_code == 200 and "Não entregue" in page.content.decode()
    with subtests.test("moved, the old reminder is not told of the new time"):
        with ready.clinic.as_user(ready.side.reception) as actor:
            current = SchedulingService().appointment(actor=actor, appointment_id=booked.sysid).appointment
            SchedulingService().reschedule(
                actor=actor,
                appointment_id=booked.sysid,
                starts_at=booked.starts_at + timedelta(hours=2),
                expected_revision=current.revision,
            )
        found = said(ready, "appointment", booked.sysid)
        assert found.get(booked.sysid, ("", "", ""))[1] != "Não entregue"


def test_the_offer_already_sent_is_told_on_the_waitlist(ready, whatsapp):
    offer_waitlist(ready)
    booked = ready.book(ready.patient(full_name="Carla Dias", phone="61988880000"))
    _, ana = waiting(ready, "Ana Lima", "61977770001")
    _, bruno = waiting(ready, "Bruno Melo", "61977770002")
    assert said(ready, "waitlist", ana.sysid, bruno.sysid) == {}
    cancel(ready, booked)
    found = said(ready, "waitlist", ana.sysid, bruno.sysid)
    assert set(found) == {ana.sysid}
    assert found[ana.sysid][0] == "info" and found[ana.sysid][1].startswith("Recebeu a oferta às ")
    later(ready)
    assert set(said(ready, "waitlist", ana.sysid, bruno.sysid)) == {ana.sysid, bruno.sysid}
    client = Client()
    client.force_login(ready.side.reception)
    page = client.get(reverse("med_scheduling:waitlist", args=(ready.clinic.org_a.pk,)))
    assert page.status_code == 200 and "Recebeu a oferta às" in page.content.decode()


def test_who_does_not_read_the_center_or_the_rows_gets_nothing(ready, whatsapp):
    patient = ready.patient()
    booked = ready.book(patient)
    service = MessagesService()
    with ready.clinic.as_user(ready.side.reception) as actor:
        assert [item.row_id for item in service.reminder_states(actor=actor, appointment_ids=(booked.sysid,))] == [
            booked.sysid
        ]
        assert service.reminder_states(actor=actor, appointment_ids=(uuid.uuid4(),)) == ()
        assert service.offer_states(actor=actor, entry_ids=(uuid.uuid4(),)) == ()
        for call in (
            lambda: service.reminder_states(actor=actor, appointment_ids=(booked.sysid,) * 201),
            lambda: service.offer_states(actor=actor, entry_ids=("x",)),
        ):
            with pytest.raises(InvalidInput):
                call()
    with ready.clinic.as_user(ready.clinic.b.reception, ready.clinic.org_b) as actor, pytest.raises(NotFound):
        service.reminder_states(actor=actor, appointment_ids=(booked.sysid,))
