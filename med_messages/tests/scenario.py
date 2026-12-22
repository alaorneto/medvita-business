"""The scenario of the reminder and link tests: one clinic, one schedule with a reminder 48 hours before.

A test module takes the fixtures by name (``ready = scenario.ready``): the app's tests are imported
as ``applications.med_messages.tests``, which a ``conftest.py`` here would not be.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from unittest import mock
from zoneinfo import ZoneInfo

import pytest

from applications.med_patients.service_api import PatientInput, PatientService
from applications.med_scheduling.service_api import AvailabilityRuleInput, SchedulingService
from skeleton.testing.jobs import run_pending_jobs

from .. import backends
from ..backends import MediaFile, OutgoingMessage, SendResult, SessionMessage
from ..service_api import MessagesService

SP = ZoneInfo("America/Sao_Paulo")
PURPOSE = "med_patients.contact"
PHONE = "61999990000"
EMAIL = "cida@example.test"


def next_monday() -> date:
    day = date.today() + timedelta(days=7)
    return day + timedelta(days=(7 - day.weekday()) % 7)


@dataclass
class FakeBackend:
    channel: str = "whatsapp"
    results: list[SendResult] = field(default_factory=list)
    sent: list[OutgoingMessage] = field(default_factory=list)

    sessions: list[SessionMessage] = field(default_factory=list)
    # The provider's ids of the free messages keep counting when a test clears ``sessions``.
    session_count: int = 0
    # The files the patient sent (#211): the next answers of ``fetch_media``, and the ids asked.
    media: list[MediaFile] = field(default_factory=list)
    fetched: list[str] = field(default_factory=list)

    def send(self, *, message: OutgoingMessage) -> SendResult:
        self.sent.append(message)
        return self.results.pop(0) if self.results else SendResult(provider_id=f"wamid.{len(self.sent)}")

    def send_session(self, *, message: SessionMessage) -> SendResult:
        """A free message of the inbox (#126): recorded apart from the templates."""
        self.sessions.append(message)
        self.session_count += 1
        return self.results.pop(0) if self.results else SendResult(provider_id=f"wamid.session.{self.session_count}")

    def fetch_media(self, *, media_id: str, max_bytes: int) -> MediaFile:
        self.fetched.append(media_id)
        return self.media.pop(0) if self.media else MediaFile(error="provider_error")


@dataclass
class Clinic:
    """Organization A with a schedule of Dra. Ana, a reminder 48 hours before and one patient."""

    clinic: Any
    schedule: Any
    kind: Any
    discreet: Any
    rule: Any
    hour: int = 8

    @property
    def side(self) -> Any:
        return self.clinic.a

    def patient(self, *, consent: bool = True, **values: Any) -> Any:
        values.setdefault("full_name", "Maria Aparecida da Silva")
        values.setdefault("phone", PHONE)
        values.setdefault("email", EMAIL)
        values.setdefault("contact_preference", "whatsapp")
        with self.clinic.as_user(self.side.reception) as actor:
            patient = PatientService().create(actor=actor, data=PatientInput(**values))
            if consent:
                PatientService().grant_consent(
                    actor=actor,
                    patient_id=patient.sysid,
                    purpose=PURPOSE,
                    collected_via="paper",
                    idempotency_key=f"grant-{patient.sysid}",
                )
        return patient

    def book(self, patient: Any, *, kind: Any = None, day: date | None = None) -> Any:
        day = day or next_monday()
        starts = datetime(day.year, day.month, day.day, self.hour, 0, tzinfo=SP)
        self.hour += 1
        with self.clinic.as_user(self.side.reception) as actor:
            booked = SchedulingService().book(
                actor=actor,
                schedule_id=self.schedule.sysid,
                patient_id=patient.sysid,
                appointment_type_id=(kind or self.kind).sysid,
                starts_at=starts,
                idempotency_key=f"book-{starts.isoformat()}",
            )
        run_pending_jobs()
        return booked

    def messages(self, patient: Any) -> tuple[Any, ...]:
        with self.clinic.as_user(self.side.reception) as actor:
            return MessagesService().patient_messages(actor=actor, patient_id=patient.sysid)

    def at(self, when: datetime) -> Any:
        """Run the due jobs with the clock at ``when``."""
        with mock.patch("django.utils.timezone.now", return_value=when):
            return run_pending_jobs()


# The instance's public address that the root conftest.py sets in every test: the reminder's link (#89).
PUBLIC_URL = "https://medvita.example.test"


@pytest.fixture
def ready(clinic):
    side = clinic.a
    groups = side.groups
    clinic.activate("med_messages")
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
        professional = scheduling.register_professional(
            actor=admin,
            display_name="Dra. Ana",
            council_number="123456",
            council_state="SP",
            membership_user_id=side.doctor.pk,
            idempotency_key="doctor",
        )
        kind = scheduling.add_appointment_type(actor=admin, code="consulta", name="Consulta", idempotency_key="kind")
        discreet = scheduling.add_appointment_type(
            actor=admin, code="psiq", name="Psiquiatria", discreet=True, idempotency_key="psiq"
        )
        schedule = scheduling.create_schedule(
            actor=admin,
            name="Agenda da Dra. Ana",
            professional_id=professional.sysid,
            writer_group_ids=(groups["reception"],),
            reader_group_ids=tuple(groups.values()),
            idempotency_key="schedule",
        )
        MessagesService().setup(
            actor=admin, reader_group_ids=(groups["reception"], groups["professionals"]), idempotency_key="center"
        )
        template = next(row for row in MessagesService().templates(actor=admin) if row.kind == "med_messages.reminder")
        rule = MessagesService().add_reminder_rule(
            actor=admin, schedule_id=schedule.sysid, hours_before=48, template_id=template.sysid, idempotency_key="48h"
        )
    with clinic.as_user(side.reception) as actor:
        scheduling.set_availability(
            actor=actor,
            schedule_id=schedule.sysid,
            rules=(AvailabilityRuleInput(0, 8 * 60, 18 * 60, date(2026, 1, 1)),),
            expected_revision=schedule.revision,
        )
    return Clinic(clinic, schedule, kind, discreet, rule)


@pytest.fixture
def whatsapp():
    with backends.override("whatsapp", FakeBackend()) as fake:
        yield fake
