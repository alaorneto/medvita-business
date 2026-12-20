"""The scenario of the request tests (#173): organizations A and B with a schedule, the Pré-consulta and a short form.

A test module takes the fixture by name (``ready = scenario.ready``): the app's tests are imported
as ``applications.med_intake.tests``, which a ``conftest.py`` here would not be.

The form "Curta" has two sections: "Hábitos" (``Você fuma?``, required, and ``Cigarros por dia``,
shown only for "Sim") and the ready-made "Alergias" block.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from applications.med_patients.service_api import PatientInput, PatientService
from applications.med_scheduling.service_api import AvailabilityRuleInput, SchedulingService
from skeleton.testing.jobs import run_pending_jobs

from ..service_api import IntakeService, QuestionInput

SP = ZoneInfo("America/Sao_Paulo")
BIRTH = date(1980, 12, 31)
TYPED = "31/12/1980"
NAME = "Maria Aparecida da Silva"


def next_monday() -> date:
    day = date.today() + timedelta(days=7)
    return day + timedelta(days=(7 - day.weekday()) % 7)


@dataclass
class Place:
    """What one organization holds: the schedule, the appointment type and the form "Curta"."""

    side: Any
    schedule: Any
    kind: Any
    form: Any
    keys: dict[str, str] = field(default_factory=dict)


@dataclass
class Ready:
    clinic: Any
    places: dict[str, Place]
    hour: int = 8

    @property
    def a(self) -> Place:
        return self.places["a"]

    @property
    def b(self) -> Place:
        return self.places["b"]

    def patient(self, place: Place | None = None, **values: Any) -> Any:
        place = place or self.a
        values.setdefault("full_name", NAME)
        values.setdefault("birth_date", BIRTH)
        with self.clinic.as_user(place.side.reception, place.side.organization) as actor:
            return PatientService().create(actor=actor, data=PatientInput(**values))

    def book(self, patient: Any, place: Place | None = None, day: date | None = None) -> Any:
        place = place or self.a
        day = day or next_monday()
        starts = datetime(day.year, day.month, day.day, self.hour, 0, tzinfo=SP)
        self.hour += 1
        with self.clinic.as_user(place.side.reception, place.side.organization) as actor:
            booked = SchedulingService().book(
                actor=actor,
                schedule_id=place.schedule.sysid,
                patient_id=patient.sysid,
                appointment_type_id=place.kind.sysid,
                starts_at=starts,
                idempotency_key=f"book-{place.side.pk}-{starts.isoformat()}",
            )
        run_pending_jobs()
        return booked

    def request(self, appointment: Any, place: Place | None = None, *, key: str = "first", user: Any = None) -> Any:
        place = place or self.a
        with self.clinic.as_user(user or place.side.reception, place.side.organization) as actor:
            return IntakeService().request_form(
                actor=actor, appointment_id=appointment.sysid, form_id=place.form.sysid, idempotency_key=key
            )


def _prepare(clinic: Any, side: Any) -> Place:
    groups = side.groups
    scheduling, intake = SchedulingService(), IntakeService()
    with clinic.as_user(side.admin, side.organization) as admin:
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
            writer_group_ids=(groups["reception"],),
            reader_group_ids=tuple(groups.values()),
            idempotency_key="schedule",
        )
        intake.setup(
            actor=admin, reader_group_ids=(groups["reception"], groups["professionals"]), idempotency_key="intake"
        )
        form = intake.create_form(actor=admin, name="Curta", idempotency_key="short")
        form = intake.add_section(actor=admin, form_id=form.sysid, title="Hábitos", expected_revision=form.revision)
        habits = intake.form(actor=admin, form_id=form.sysid).sections[0].key
        form = intake.add_question(
            actor=admin,
            form_id=form.sysid,
            section_key=habits,
            question=QuestionInput(type="yes_no", label="Você fuma?", required=True),
            expected_revision=form.revision,
        )
        smokes = intake.form(actor=admin, form_id=form.sysid).sections[0].questions[0].key
        form = intake.add_question(
            actor=admin,
            form_id=form.sysid,
            section_key=habits,
            question=QuestionInput(
                type="number",
                label="Cigarros por dia",
                required=True,
                min_value=1,
                max_value=100,
                condition_question=smokes,
                condition_value="yes",
            ),
            expected_revision=form.revision,
        )
        form = intake.add_block(actor=admin, form_id=form.sysid, block="allergies", expected_revision=form.revision)
        intake.publish_form(actor=admin, form_id=form.sysid, expected_revision=form.revision)
        detail = intake.form(actor=admin, form_id=form.sysid)
    with clinic.as_user(side.reception, side.organization) as actor:
        scheduling.set_availability(
            actor=actor,
            schedule_id=schedule.sysid,
            rules=(AvailabilityRuleInput(0, 8 * 60, 18 * 60, date(2026, 1, 1)),),
            expected_revision=schedule.revision,
        )
    habits_section, allergies = detail.sections
    keys = {
        "habits": habits_section.key,
        "smokes": habits_section.questions[0].key,
        "count": habits_section.questions[1].key,
        "allergies_section": allergies.key,
        "allergies": allergies.questions[0].key,
    }
    return Place(side, schedule, kind, detail.form, keys)


@pytest.fixture
def ready(clinic):
    clinic.activate("med_intake")
    return Ready(clinic, {"a": _prepare(clinic, clinic.a), "b": _prepare(clinic, clinic.b)})
