"""The freed time offered to the waitlist (#90): in the list's order, one at a time, the first to accept wins.

The scenario is ``scenario.ready`` with the schedule's option "offer cancelled times to the waitlist"
on and the WhatsApp double; each offer's link is the last variable of its message.
"""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import urlsplit

import pytest
from django.test import Client

from applications.med_scheduling.service_api import SchedulingService
from skeleton.testing.jobs import run_pending_jobs

from .. import waitlist
from . import scenario

ready = scenario.ready
whatsapp = scenario.whatsapp
OFFER = "med_messages.waitlist_offer"


def offer_waitlist(ready, on=True):
    with ready.clinic.as_user(ready.side.reception) as actor:
        schedule = SchedulingService().schedule(actor=actor, schedule_id=ready.schedule.sysid)
        SchedulingService().set_online_booking(
            actor=actor,
            schedule_id=schedule.sysid,
            enabled=False,
            expected_revision=schedule.revision,
            offer_waitlist=on,
        )


def waiting(ready, name, phone, *, priority="normal", consent=True):
    patient = ready.patient(full_name=name, phone=phone, email=f"{phone}@example.test", consent=consent)
    with ready.clinic.as_user(ready.side.reception) as actor:
        entry = SchedulingService().add_to_waitlist(
            actor=actor,
            patient_id=patient.sysid,
            earliest_date=scenario.next_monday() - timedelta(days=3),
            appointment_type_id=ready.kind.sysid,
            schedule_id=ready.schedule.sysid,
            priority=priority,
            idempotency_key=f"wait-{phone}",
        )
    return patient, entry


def cancel(ready, appointment):
    with ready.clinic.as_user(ready.side.reception) as actor:
        SchedulingService().cancel(
            actor=actor, appointment_id=appointment.sysid, reason="patient", expected_revision=appointment.revision
        )
    run_pending_jobs()
    run_pending_jobs()


def offers(ready, patient):
    return [row for row in ready.messages(patient) if row.kind == OFFER]


def link_of(message):
    return urlsplit(message.variables[-1]).path


@pytest.fixture
def freed(ready, whatsapp):
    """A booked appointment and two waiting patients (Ana first, Bruno second), the option on."""
    offer_waitlist(ready)
    holder = ready.patient(full_name="Carla Dias", phone="61988880000", email="carla@example.test")
    booked = ready.book(holder)
    ana = waiting(ready, "Ana Lima", "61977770001")
    bruno = waiting(ready, "Bruno Melo", "61977770002")
    whatsapp.sent.clear()
    return booked, ana, bruno


def later(ready, hours=2):
    """Run the jobs as if ``hours`` had passed: the window of the open offer closes."""
    from django.utils import timezone

    now = timezone.now() + timedelta(hours=hours, minutes=1)
    ready.at(now)
    ready.at(now)


def test_the_order_is_the_lists_high_priority_first(ready, whatsapp):
    """Unit (#90): the offers follow Medvita Core's order, high priority before the oldest."""
    offer_waitlist(ready)
    booked = ready.book(ready.patient(full_name="Carla Dias", phone="61988880000"))
    first, _ = waiting(ready, "Ana Lima", "61977770001")
    urgent, _ = waiting(ready, "Davi Rocha", "61977770003", priority="high")
    with ready.clinic.as_user(ready.side.reception) as actor:
        SchedulingService().cancel(
            actor=actor, appointment_id=booked.sysid, reason="patient", expected_revision=booked.revision
        )
    with ready.clinic.as_system():
        listed = waitlist.candidates(booked.sysid)
    assert [item.patient_id for item in listed] == [urgent.sysid, first.sysid]
    run_pending_jobs()
    run_pending_jobs()
    assert len(offers(ready, urgent)) == 1 and offers(ready, first) == []


def test_a_cancellation_offers_the_time_to_the_first_and_the_accept_books_it(ready, whatsapp, freed):
    """Acceptance and integration (#90): cancel -> offer to the first of the list -> accept -> booked."""
    booked, (ana, ana_entry), (bruno, _) = freed
    cancel(ready, booked)
    (offer,) = offers(ready, ana)
    assert (offer.status, offer.subject_id) == ("sent", booked.sysid)
    assert offers(ready, bruno) == []
    (sent,) = whatsapp.sent
    assert sent.template == "medvita_vaga_liberada" and "Lima" not in sent.text
    path = link_of(sent)
    page = Client().get(path)
    assert page.status_code == 200 and "Quero este horário" in page.content.decode()
    done = Client().post(path, {"action": "accept"})
    assert done.status_code == 200 and "Consulta marcada" in done.content.decode()
    with ready.clinic.as_user(ready.side.reception) as actor:
        entry = next(row for row in SchedulingService().waitlist(actor=actor, status="booked").items)
    assert entry.sysid == ana_entry.sysid
    assert offers(ready, ana)[0].answer == "accepted"
    later(ready)
    assert offers(ready, bruno) == []


def test_without_an_answer_the_next_gets_the_offer_and_a_late_accept_finds_it_taken(ready, whatsapp, freed):
    """Negative (#90): two accepts, the first wins; the late one gets "horário já ocupado"."""
    booked, (ana, _), (bruno, _) = freed
    cancel(ready, booked)
    ana_link = link_of(whatsapp.sent[0])
    later(ready)
    (bruno_offer,) = offers(ready, bruno)
    assert bruno_offer.status == "sent"
    bruno_link = link_of(whatsapp.sent[1])
    assert Client().post(bruno_link, {"action": "accept"}).status_code == 200
    late = Client().post(ana_link, {"action": "accept"})
    assert late.status_code == 409 and "já foi ocupado" in late.content.decode()
    assert offers(ready, ana)[0].answer == ""
    assert offers(ready, bruno)[0].answer == "accepted"


def test_declining_passes_the_offer_on_at_once(ready, whatsapp, freed):
    booked, (ana, _), (bruno, _) = freed
    cancel(ready, booked)
    done = Client().post(link_of(whatsapp.sent[0]), {"action": "decline"})
    assert done.status_code == 200 and "continua na lista" in done.content.decode()
    run_pending_jobs()
    assert offers(ready, ana)[0].answer == "declined"
    assert [row.status for row in offers(ready, bruno)] == ["sent"]
    later(ready)
    assert len(offers(ready, bruno)) == 1


def test_a_patient_without_consent_is_skipped(ready, whatsapp):
    offer_waitlist(ready)
    booked = ready.book(ready.patient(full_name="Carla Dias", phone="61988880000"))
    silent, _ = waiting(ready, "Ana Lima", "61977770001", consent=False)
    next_one, _ = waiting(ready, "Bruno Melo", "61977770002")
    cancel(ready, booked)
    assert [(row.status, row.reason) for row in offers(ready, silent)] == [("blocked", "no_consent")]
    assert [row.status for row in offers(ready, next_one)] == ["sent"]


def test_with_the_option_off_nothing_is_offered(ready, whatsapp):
    offer_waitlist(ready, on=False)
    booked = ready.book(ready.patient(full_name="Carla Dias", phone="61988880000"))
    patient, _ = waiting(ready, "Ana Lima", "61977770001")
    whatsapp.sent.clear()
    cancel(ready, booked)
    assert offers(ready, patient) == [] and whatsapp.sent == []


def test_a_time_booked_again_before_the_event_is_not_offered(ready, whatsapp, freed):
    booked, (ana, _), _ = freed
    other = ready.patient(full_name="Elisa Prado", phone="61966660000", email="elisa@example.test")
    with ready.clinic.as_user(ready.side.reception) as actor:
        SchedulingService().cancel(
            actor=actor, appointment_id=booked.sysid, reason="patient", expected_revision=booked.revision
        )
        SchedulingService().book(
            actor=actor,
            schedule_id=ready.schedule.sysid,
            patient_id=other.sysid,
            appointment_type_id=ready.kind.sysid,
            starts_at=booked.starts_at,
            idempotency_key="rebook",
        )
    run_pending_jobs()
    run_pending_jobs()
    assert offers(ready, ana) == [] and whatsapp.sent == []


def test_an_offer_whose_time_was_taken_closes_at_the_send(ready, whatsapp, freed):
    """The send reads the list again: a time taken after the offer was queued does not go."""
    from ..reminders import send

    booked, (ana, _), _ = freed
    with ready.clinic.as_user(ready.side.reception) as actor:
        SchedulingService().cancel(
            actor=actor, appointment_id=booked.sysid, reason="patient", expected_revision=booked.revision
        )
    with ready.clinic.as_system():
        offer = waitlist.offer_next(booked.sysid)
    other = ready.patient(full_name="Elisa Prado", phone="61966660000", email="elisa@example.test")
    with ready.clinic.as_user(ready.side.reception) as actor:
        SchedulingService().book(
            actor=actor,
            schedule_id=ready.schedule.sysid,
            patient_id=other.sysid,
            appointment_type_id=ready.kind.sysid,
            starts_at=booked.starts_at,
            idempotency_key="rebook",
        )
    with ready.clinic.as_system():
        assert send(offer.pk) == "cancelled"
    assert [(row.status, row.reason) for row in offers(ready, ana)] == [("cancelled", "offer_closed")]
    assert whatsapp.sent == []
