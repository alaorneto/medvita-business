"""A clinic with a reception, made through the public services of Medvita Core and of this app.

Organization A gets the patients, the practice with the room "Consultório 2", Dra. Ana's schedule
in that room (Mondays from 8:00 to 12:00) and the desk, written by the reception and the
professionals. The appointments are on the coming Monday; ``on_monday`` puts the clock there, as
the arrival is registered only on the day of the appointment.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from unittest import mock
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pytest

from applications.med_patients.service_api import PatientInput, PatientService
from applications.med_scheduling.service_api import AvailabilityRuleInput, SchedulingService
from skeleton.testing.jobs import run_pending_jobs

from ..service_api import ReceptionService

SP = ZoneInfo("America/Sao_Paulo")
NAME = "Maria Aparecida da Silva"
CPF = "529.982.247-25"
BIRTH = date(1980, 12, 31)


def next_monday() -> date:
    day = date.today() + timedelta(days=7)
    return day + timedelta(days=(7 - day.weekday()) % 7)


@dataclass
class Scenario:
    clinic: Any
    schedule: Any
    kind: Any
    room: Any
    patient: Any
    monday: date
    keys: int = 0

    @property
    def side(self) -> Any:
        return self.clinic.a

    def key(self, prefix: str) -> str:
        self.keys += 1
        return f"{prefix}-{self.keys}"

    def at(self, hour: int, minute: int = 0) -> datetime:
        return datetime(self.monday.year, self.monday.month, self.monday.day, hour, minute, tzinfo=SP)

    @contextmanager
    def on_monday(self, hour: int = 8, minute: int = 50):
        moment = self.at(hour, minute)
        with mock.patch("django.utils.timezone.now", return_value=moment):
            yield moment

    def new_patient(self, **values: Any) -> Any:
        values.setdefault("full_name", "Outro Paciente")
        with self.clinic.as_user(self.side.reception) as actor:
            return PatientService().create(actor=actor, data=PatientInput(**values))

    def walk_in_mondays(self) -> None:
        """From now on the Mondays are in the order of arrival, with no time for each patient."""
        scheduling = SchedulingService()
        with self.clinic.as_user(self.side.reception) as actor:
            schedule = scheduling.schedule(actor=actor, schedule_id=self.schedule.sysid)
            scheduling.set_availability(
                actor=actor,
                schedule_id=schedule.sysid,
                rules=(AvailabilityRuleInput(0, 8 * 60, 12 * 60, date(2026, 1, 1), mode="walk_in"),),
                expected_revision=schedule.revision,
            )

    def book(self, hour: int, patient: Any = None, **values: Any) -> Any:
        with self.clinic.as_user(self.side.reception) as actor:
            booked = SchedulingService().book(
                actor=actor,
                schedule_id=self.schedule.sysid,
                patient_id=(patient or self.patient).sysid,
                appointment_type_id=self.kind.sysid,
                starts_at=self.at(hour),
                idempotency_key=self.key("book"),
                **values,
            )
        run_pending_jobs()
        return booked

    def arrive(self, appointment: Any) -> Any:
        """The reception registers the arrival, on Monday."""
        with self.on_monday(), self.clinic.as_user(self.side.reception) as actor:
            return SchedulingService().check_in(
                actor=actor, appointment_id=appointment.sysid, expected_revision=appointment.revision
            )

    def call(self, appointment: Any, user: Any = None) -> Any:
        with self.on_monday(9), self.clinic.as_user(user or self.side.reception) as actor:
            return ReceptionService().call(actor=actor, appointment_id=appointment.sysid)

    def status(self, appointment: Any) -> str:
        with self.clinic.as_user(self.side.reception) as actor:
            return SchedulingService().appointment(actor=actor, appointment_id=appointment.sysid).appointment.status

    def add_device(self, kind: str, name: str = "Dispositivo", room_id: Any = None) -> tuple[Any, str]:
        """The device and the path of its address (``/l/<org>/<token>/``)."""
        with self.clinic.as_user(self.side.admin) as admin:
            issued = ReceptionService().add_device(
                actor=admin, kind=kind, name=name, room_id=room_id, idempotency_key=self.key("device")
            )
        return issued.device, urlsplit(issued.url).path


def build(clinic: Any) -> Scenario:
    """Organization A ready to call its patients, with the app active and its desk."""
    side = clinic.a
    groups = side.groups
    clinic.activate("med_reception")
    scheduling = SchedulingService()
    with clinic.as_user(side.admin) as admin:
        PatientService().setup(
            actor=admin,
            name="Pacientes",
            writer_group_ids=(groups["reception"], groups["professionals"]),
            idempotency_key="patients",
        )
        scheduling.setup(
            actor=admin,
            practice_name="Consultório Central",
            reader_group_ids=tuple(groups.values()),
            manager_group_ids=(groups["reception"],),
            idempotency_key="practice",
        )
    with clinic.as_user(side.reception) as actor:
        room = scheduling.add_room(actor=actor, name="Consultório 2", idempotency_key="room")
    with clinic.as_user(side.admin) as admin:
        professional = scheduling.register_professional(
            actor=admin,
            display_name="Dra. Ana",
            council_number="123456",
            council_state="SP",
            membership_user_id=side.doctor.pk,
            idempotency_key="doctor",
        )
        kind = scheduling.add_appointment_type(actor=admin, code="consulta", name="Consulta", idempotency_key="kind")
        schedule = scheduling.create_schedule(
            actor=admin,
            name="Agenda da Dra. Ana",
            professional_id=professional.sysid,
            room_id=room.sysid,
            writer_group_ids=(groups["reception"],),
            reader_group_ids=tuple(groups.values()),
            idempotency_key="schedule",
        )
        ReceptionService().setup(
            actor=admin,
            writer_group_ids=(groups["reception"], groups["professionals"]),
            reader_group_ids=(groups["finance"],),
            idempotency_key="desk",
        )
    with clinic.as_user(side.reception) as actor:
        scheduling.set_availability(
            actor=actor,
            schedule_id=schedule.sysid,
            rules=(AvailabilityRuleInput(0, 8 * 60, 12 * 60, date(2026, 1, 1)),),
            expected_revision=schedule.revision,
        )
        patient = PatientService().create(actor=actor, data=PatientInput(full_name=NAME, cpf=CPF, birth_date=BIRTH))
    return Scenario(clinic, schedule, kind, room, patient, next_monday())


@pytest.fixture
def scenario(clinic):
    return build(clinic)
