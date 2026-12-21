"""The booking assistant of the inbox (#127): the patient books or moves in the conversation, through the schedule."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from applications.med_scheduling.service_api import SchedulingService

from ..service_api import InboxService
from . import scenario
from .test_inbox import WA_PATIENT, WA_STRANGER, box, choice, conversations, deliver, received, text, thread

ready = scenario.ready
whatsapp = scenario.whatsapp
assert box  # the fixture, imported by name


@pytest.fixture
def assistant(box):
    """The inbox with the assistant on, and Dra. Ana's schedule and kind published for online booking."""
    scheduling = SchedulingService()
    with box.clinic.as_user(box.side.admin) as admin:
        current = InboxService().inbox(actor=admin)
        InboxService().configure(
            actor=admin, booking_assistant=True, reopen_template="", expected_revision=current.revision
        )
        scheduling.update_appointment_type(
            actor=admin,
            type_id=box.kind.sysid,
            changes=(("online_booking", True),),
            expected_revision=box.kind.revision,
        )
    with box.clinic.as_user(box.side.reception) as actor:
        schedule = scheduling.schedule(actor=actor, schedule_id=box.schedule.sysid)
        scheduling.set_online_booking(
            actor=actor,
            schedule_id=schedule.sysid,
            enabled=True,
            min_notice_hours=0,
            horizon_days=60,
            expected_revision=schedule.revision,
        )
    return box


def said(ready, whatsapp):
    """Run the send jobs; returns the messages the assistant sent since the last call."""
    ready.at(timezone.now() + timedelta(seconds=5))
    sent = list(whatsapp.sessions)
    whatsapp.sessions.clear()
    return sent


def appointments(ready, patient):
    with ready.clinic.as_system():
        return SchedulingService().patient_appointments(actor=None, patient_id=patient.sysid)


def test_the_patient_books_a_published_slot(assistant, whatsapp):
    """Acceptance: the patient chooses among the offered slots and the schedule books it."""
    patient = assistant.patient()
    deliver(assistant, received(text("wamid.1", WA_PATIENT, "Oi")))
    (menu,) = said(assistant, whatsapp)
    assert [key for key, _title in menu.buttons] == ["a:book", "a:move", "a:human"]
    deliver(assistant, received(choice("wamid.2", WA_PATIENT, "a:book", "Marcar consulta")))
    (offer,) = said(assistant, whatsapp)  # One schedule and kind published: the slots at once.
    assert offer.rows and offer.rows[0][0] == "o:0" and len(offer.rows) <= 10
    deliver(assistant, received(choice("wamid.3", WA_PATIENT, "o:0", offer.rows[0][1])))
    (done,) = said(assistant, whatsapp)
    assert done.text.startswith("Consulta marcada para")
    (booked,) = appointments(assistant, patient)
    assert booked.booked_online and booked.schedule_id == assistant.schedule.sysid
    # The same choice again (an old button) books nothing more: it is not in an offer any more.
    deliver(assistant, received(choice("wamid.4", WA_PATIENT, "o:0", offer.rows[0][1])))
    said(assistant, whatsapp)
    assert len(appointments(assistant, patient)) == 1


def test_a_slot_taken_between_the_offer_and_the_choice_is_offered_again(assistant, whatsapp):
    patient = assistant.patient()
    other = assistant.patient(full_name="Outra Paciente", phone="61988887777", email="outra@example.test")
    deliver(assistant, received(text("wamid.1", WA_PATIENT, "Oi")))
    deliver(assistant, received(choice("wamid.2", WA_PATIENT, "a:book")))
    said(assistant, whatsapp)
    with assistant.clinic.as_system():
        (conversation,) = [row for row in _rows(assistant)]
        first = conversation.assistant_offer[0]
    with assistant.clinic.as_user(assistant.side.reception) as actor:
        from datetime import datetime

        SchedulingService().book(
            actor=actor,
            schedule_id=assistant.schedule.sysid,
            patient_id=other.sysid,
            appointment_type_id=assistant.kind.sysid,
            starts_at=datetime.fromisoformat(first["at"]),
            idempotency_key="taken",
        )
    deliver(assistant, received(choice("wamid.3", WA_PATIENT, "o:0")))
    taken, again = said(assistant, whatsapp)
    assert taken.text == "Esse horário acabou de ser ocupado." and again.rows
    assert appointments(assistant, patient) == ()


def _rows(ready):
    from ..models import Conversation

    return Conversation.objects.all()


def test_the_patient_moves_an_appointment(assistant, whatsapp):
    patient = assistant.patient()
    booked = assistant.book(patient)
    deliver(assistant, received(text("wamid.1", WA_PATIENT, "Oi")))
    deliver(assistant, received(choice("wamid.2", WA_PATIENT, "a:move")))
    said(assistant, whatsapp)
    deliver(assistant, received(choice("wamid.3", WA_PATIENT, "o:0")))
    (slots,) = said(assistant, whatsapp)
    chosen = next(index for index, row in enumerate(slots.rows) if row[1] != _label(assistant, booked.starts_at))
    deliver(assistant, received(choice("wamid.4", WA_PATIENT, f"o:{chosen}")))
    (done,) = said(assistant, whatsapp)
    assert done.text.startswith("Consulta remarcada para")
    (moved,) = appointments(assistant, patient)
    assert moved.sysid == booked.sysid and moved.starts_at != booked.starts_at


def _label(ready, moment):
    from ..booking import _when

    with ready.clinic.as_system():
        return _when(moment)


def test_without_a_patient_or_in_doubt_an_attendant_takes_over(assistant, whatsapp):
    """Acceptance: a number without a patient books nothing; a text in the middle of a step goes to the reception."""
    deliver(assistant, received(text("wamid.1", WA_STRANGER, "Oi")))
    deliver(assistant, received(choice("wamid.2", WA_STRANGER, "a:book")))
    menu, refused = said(assistant, whatsapp)
    assert "Não encontramos seu cadastro" in refused.text
    stranger = next(item for item in conversations(assistant) if item.phone == WA_STRANGER)
    assert stranger.handed_off
    deliver(assistant, received(text("wamid.3", WA_STRANGER, "Alô?")))
    assert said(assistant, whatsapp) == []  # Handed off: the assistant stays quiet.

    patient = assistant.patient()
    deliver(assistant, received(text("wamid.4", WA_PATIENT, "Oi")))
    deliver(assistant, received(text("wamid.5", WA_PATIENT, "quero falar sobre um exame")))
    _menu, passed = said(assistant, whatsapp)
    assert "recepção" in passed.text
    mine = next(item for item in conversations(assistant) if item.phone == WA_PATIENT)
    assert mine.handed_off and appointments(assistant, patient) == ()
    kinds = [row.kind for row in thread(assistant, mine.sysid)]
    assert kinds == ["text", "assistant", "text", "assistant"]


def test_a_taken_conversation_has_no_assistant(assistant, whatsapp):
    deliver(assistant, received(text("wamid.1", WA_STRANGER, "Oi")))
    said(assistant, whatsapp)
    (item,) = conversations(assistant)
    with assistant.clinic.as_user(assistant.side.reception) as actor:
        InboxService().take(actor=actor, conversation_id=item.sysid, expected_revision=item.revision)
    deliver(assistant, received(choice("wamid.2", WA_STRANGER, "a:book")))
    assert said(assistant, whatsapp) == []
