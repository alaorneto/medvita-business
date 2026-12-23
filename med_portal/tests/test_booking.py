"""Online booking from the portal (#46): the schedules the clinic published, a week of free slots and the booking.

The pages are the app's (``/portal/<org>/apps/med_portal/marcar/``) over the agenda's portal
services of the Medvita Core (``public_schedules``, ``public_slots`` and ``book_external``). The
practice is in Manaus (UTC−4) so that an hour shown in another zone would show.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import quote
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from applications.med_scheduling.service_api import AvailabilityRuleInput, SchedulingService

from . import scenario

ZONE = ZoneInfo("America/Manaus")


@dataclass
class Booking:
    ready: Any
    schedule: Any
    kind: Any
    unpublished: Any
    monday: date

    @property
    def clinic(self) -> Any:
        return self.ready.clinic

    def enter(self, patient: Any = None, recipient: str = "patient", email: str = scenario.ADULT) -> Any:
        """The client of the person who accepted the invitation for ``patient``."""
        self.ready.invite(patient or self.ready.adult, recipient)
        _address, path = self.ready.sent_link()
        client, response = self.ready.accept(self.ready.person(email), path)
        assert response.status_code == 200, response.status_code
        return client

    def url(self, suffix: str = "") -> str:
        return f"/portal/{self.clinic.org_a.pk}/apps/med_portal/{suffix}"

    def slots_url(self, kind: Any = None) -> str:
        return self.url(f"marcar/{self.schedule.sysid}/{(kind or self.kind).sysid}/")

    def at(self, hour: int, day: date | None = None) -> datetime:
        return datetime.combine(day or self.monday, datetime.min.time(), tzinfo=ZONE).replace(hour=hour)

    def book(self, client: Any, patient: Any, hour: int, *, key: str | None = None) -> Any:
        return client.post(
            self.slots_url(),
            # As the page's form does: the week shown goes with it (#213).
            {
                "patient": str(patient.sysid),
                "starts_at": self.at(hour).isoformat(),
                "key": key or str(uuid4()),
                "de": self.monday.isoformat(),
            },
        )

    def booked(self) -> tuple[Any, ...]:
        with self.clinic.as_user(self.clinic.a.reception) as actor:
            return SchedulingService().appointments(actor=actor, schedule_id=self.schedule.sysid).items


@pytest.fixture
def booking(clinic):
    ready = scenario.build(clinic)
    side = clinic.a
    groups = side.groups
    scheduling = SchedulingService()
    with clinic.as_user(side.admin) as admin:
        scheduling.setup(
            actor=admin,
            practice_name="Consultório Central",
            timezone="America/Manaus",
            reader_group_ids=tuple(groups.values()),
            manager_group_ids=(groups["reception"],),
            idempotency_key="practice",
        )
        professional = scheduling.register_professional(
            actor=admin,
            display_name="Dra. Ana",
            council_number="123456",
            council_state="AM",
            membership_user_id=side.doctor.pk,
            idempotency_key="doctor",
        )
        kind = scheduling.add_appointment_type(actor=admin, code="consulta", name="Consulta", idempotency_key="kind")
        kind = scheduling.update_appointment_type(
            actor=admin, type_id=kind.sysid, changes=(("online_booking", True),), expected_revision=kind.revision
        )
        unpublished = scheduling.add_appointment_type(
            actor=admin, code="retorno", name="Retorno", idempotency_key="return"
        )
        schedule = scheduling.create_schedule(
            actor=admin,
            name="Agenda da Dra. Ana",
            professional_id=professional.sysid,
            writer_group_ids=(groups["reception"],),
            reader_group_ids=tuple(groups.values()),
            idempotency_key="schedule",
        )
    with clinic.as_user(side.reception) as actor:
        scheduling.set_availability(
            actor=actor,
            schedule_id=schedule.sysid,
            rules=(AvailabilityRuleInput(0, 8 * 60, 10 * 60, date(2026, 1, 1)),),
            expected_revision=schedule.revision,
        )
        schedule = scheduling.schedule(actor=actor, schedule_id=schedule.sysid)
        schedule = scheduling.set_online_booking(
            actor=actor,
            schedule_id=schedule.sysid,
            enabled=True,
            min_notice_hours=0,
            horizon_days=30,
            expected_revision=schedule.revision,
        )
    today = timezone.now().astimezone(ZONE).date()
    monday = today + timedelta(days=7 - today.weekday())
    return Booking(ready, schedule, kind, unpublished, monday)


def slot_query(booking: Any, hour: int) -> str:
    """The slot as the page's link carries it."""
    return f"quando={quote(booking.at(hour).isoformat())}"


def test_the_patient_books_a_published_slot_and_the_reception_sees_it(booking):
    client = booking.enter()
    home = client.get(booking.url())
    assert "Marcar consulta" in home.content.decode()
    listing = client.get(booking.url("marcar/")).content.decode()
    assert "Dra. Ana" in listing and "Consulta" in listing and "Retorno" not in listing
    week = client.get(booking.slots_url(), {"de": booking.monday.isoformat()})
    page = week.content.decode()
    # The clinic's clock: 08:00 in Manaus, not 09:00 (Brasília) nor 12:00 (UTC).
    hours = re.findall(r"</span>(\d\d:\d\d)</a>", page)
    assert week.status_code == 200 and hours == ["08:00", "08:30", "09:00", "09:30"], hours
    assert slot_query(booking, 8) in page and "Marcar para" not in page
    # The hour chosen comes back in the button: for whom, the day and the hour (#227).
    chosen = client.get(
        booking.slots_url(), {"de": booking.monday.isoformat(), "quando": booking.at(8).isoformat()}
    ).content.decode()
    assert f"Marcar para Maria: {booking.monday:%d/%m}, às 08:00" in chosen
    response = booking.book(client, booking.ready.adult, 8)
    (appointment,) = booking.booked()
    assert response.status_code == 302 and response.url == f"{booking.url()}?marcada={appointment.sysid}"
    shown = client.get(response.url).content.decode()
    assert appointment.booked_online and appointment.patient_id == booking.ready.adult.sysid
    assert appointment.starts_at == booking.at(8)
    assert "Horário reservado:" in shown and "às 08:00, com Dra. Ana" in shown and "Sua próxima consulta" in shown
    again = client.get(booking.slots_url(), {"de": booking.monday.isoformat()}).content.decode()
    assert slot_query(booking, 8) not in again


def test_the_same_form_sent_twice_books_once(booking):
    client = booking.enter()
    key = str(uuid4())
    assert booking.book(client, booking.ready.adult, 8, key=key).status_code == 302
    assert booking.book(client, booking.ready.adult, 8, key=key).status_code == 302
    assert len(booking.booked()) == 1


def test_a_slot_taken_while_the_person_chose_is_refused_with_a_clear_message(booking):
    client = booking.enter()
    other = booking.enter(booking.ready.child, str(booking.ready.mother.sysid), scenario.MOTHER)
    assert booking.book(other, booking.ready.child, 8).status_code == 302
    response = booking.book(client, booking.ready.adult, 8)
    page = response.content.decode()
    assert response.status_code == 409 and "Este horário acabou de ser ocupado. Escolha outro." in page
    assert "08:30" in page  # The week comes back with the slots still free.
    assert [row.patient_id for row in booking.booked()] == [booking.ready.child.sysid]


def test_only_a_linked_patient_is_booked(booking):
    client = booking.enter()
    response = booking.book(client, booking.ready.child, 8)
    assert response.status_code == 409 and "Escolha o paciente e um horário." in response.content.decode()
    assert booking.booked() == ()


def test_a_schedule_or_kind_not_published_is_not_there(booking):
    client = booking.enter()
    assert client.get(booking.slots_url(booking.unpublished)).status_code == 404
    scheduling = SchedulingService()
    with booking.clinic.as_user(booking.clinic.a.reception) as actor:
        schedule = scheduling.schedule(actor=actor, schedule_id=booking.schedule.sysid)
        scheduling.set_online_booking(
            actor=actor, schedule_id=schedule.sysid, enabled=False, expected_revision=schedule.revision
        )
    home = client.get(booking.url()).content.decode()
    assert "Marcar consulta" not in home and "Para marcar, fale com a clínica." in home
    assert "A clínica ainda não abriu agendas" in client.get(booking.url("marcar/")).content.decode()
    assert client.get(booking.slots_url()).status_code == 404
    assert booking.book(client, booking.ready.adult, 8).status_code == 404
    assert booking.booked() == ()


def test_a_member_does_not_reach_the_booking_pages(booking):
    from django.test import Client

    member = Client()
    member.force_login(booking.clinic.a.reception)
    assert member.get(booking.url("marcar/")).status_code == 404
    assert member.get(booking.slots_url()).status_code == 404
