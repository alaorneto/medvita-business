"""A clinic that sees patients by video, made through the public services of Medvita Core and of this app.

Organization A gets the patients, the shared records, the practice with Dra. Ana's schedule
(Mondays from 8:00 to 12:00, the doctor of ``clinic.a``) and the teleconsultation, written by the
reception and the professionals. The appointments are on the coming Monday; ``on_monday`` puts the
clock there. The notice to the patient is a double of ``PatientService.send_notice`` (``sent``) and
the video provider a double of the backend (``FakeVideo``): the CI never opens a video server.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from unittest import mock
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pytest
from django.test import Client

from applications.med_patients.service_api import NoticeResult, PatientInput, PatientService
from applications.med_records.service_api import RecordsService
from applications.med_scheduling.service_api import AvailabilityRuleInput, SchedulingService
from skeleton.testing.jobs import run_pending_jobs

from .. import backends
from ..service_api import TelehealthService

SP = ZoneInfo("America/Sao_Paulo")
EMAIL = "maria@example.test"
LINK = re.compile(r"https?://\S+/l/\S+/")


def next_monday() -> date:
    day = date.today() + timedelta(days=7)
    return day + timedelta(days=(7 - day.weekday()) % 7)


class FakeVideo:
    """The provider's double: the address says who enters which room, as the platform's server would sign."""

    label = "Vídeo de teste"

    def __init__(self) -> None:
        self.joined: list[dict[str, Any]] = []

    def join_url(self, *, settings, room, participant, not_before, expires_at) -> str:
        self.joined.append(
            {
                "settings": settings,
                "room": room,
                "participant": participant,
                "not_before": not_before,
                "expires_at": expires_at,
            }
        )
        return f"https://{settings.domain}/{room}?as={participant.role}"


@dataclass
class Scenario:
    clinic: Any
    schedule: Any
    kind: Any
    patient: Any
    monday: date
    video: FakeVideo
    sent: list[dict[str, Any]] = field(default_factory=list)
    keys: int = 0

    @property
    def side(self) -> Any:
        return self.clinic.a

    def key(self, prefix: str) -> str:
        self.keys += 1
        return f"{prefix}-{self.keys}"

    def at(self, hour: int, minute: int = 0, day: date | None = None) -> datetime:
        day = day or self.monday
        return datetime(day.year, day.month, day.day, hour, minute, tzinfo=SP)

    @contextmanager
    def on_monday(self, hour: int = 8, minute: int = 50):
        moment = self.at(hour, minute)
        with mock.patch("django.utils.timezone.now", return_value=moment):
            yield moment

    def jobs(self, hour: int = 7, minute: int = 0) -> None:
        """The jobs, with the clock on Monday (the events were published in the past)."""
        with self.on_monday(hour, minute):
            run_pending_jobs()

    def book(self, hour: int, *, modality: str = "telehealth", patient: Any = None) -> Any:
        with self.clinic.as_user(self.side.reception) as actor:
            booked = SchedulingService().book(
                actor=actor,
                schedule_id=self.schedule.sysid,
                patient_id=(patient or self.patient).sysid,
                appointment_type_id=self.kind.sysid,
                starts_at=self.at(hour),
                modality=modality,
                idempotency_key=self.key("book"),
            )
        run_pending_jobs()
        return booked

    def appointment(self, booked: Any) -> Any:
        with self.clinic.as_user(self.side.reception) as actor:
            return SchedulingService().appointment(actor=actor, appointment_id=booked.sysid).appointment

    def room(self, booked: Any, user: Any = None) -> Any:
        with self.clinic.as_user(user or self.side.reception) as actor:
            return TelehealthService().room(actor=actor, appointment_id=booked.sysid)

    def send_links(self, hour: int = 7, minute: int = 0) -> None:
        from .. import integration

        with self.on_monday(hour, minute), self.clinic.as_system():
            integration.send_links()

    def sent_path(self) -> str:
        """The path (``/l/<org>/<token>/``) of the last link the patient was sent."""
        found = LINK.search(self.sent[-1]["text"])
        assert found is not None, self.sent[-1]["text"]
        return urlsplit(found.group(0)).path


def visit(path: str, data: dict | None = None) -> Any:
    """A browser without a session: the page of the link and, with ``data``, its form posted."""
    client = Client()
    page = client.get(path)
    if data is None:
        return page
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode())
    fields = {**data, **({"csrfmiddlewaretoken": token.group(1)} if token else {})}
    return client.post(path, fields, HTTP_ORIGIN="http://testserver")


def build(clinic: Any, monkeypatch: Any) -> Scenario:
    """Organization A ready to see its patients by video, with the app active, its secrets and its teleconsultation."""
    side = clinic.a
    groups = side.groups
    clinic.activate("med_telehealth")
    scheduling = SchedulingService()
    with clinic.as_user(side.admin) as admin:
        PatientService().setup(
            actor=admin,
            name="Pacientes",
            writer_group_ids=(groups["reception"], groups["professionals"]),
            idempotency_key="patients",
        )
        RecordsService().setup(
            actor=admin, mode="shared", member_group_ids=(groups["professionals"],), idempotency_key="records"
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
            reader_group_ids=(groups["professionals"],),
            idempotency_key="schedule",
        )
        TelehealthService().setup(
            actor=admin,
            writer_group_ids=(groups["reception"], groups["professionals"]),
            idempotency_key="telehealth",
        )
    with clinic.as_user(side.reception) as actor:
        scheduling.set_availability(
            actor=actor,
            schedule_id=schedule.sysid,
            rules=(AvailabilityRuleInput(0, 8 * 60, 12 * 60, date(2026, 1, 1)),),
            expected_revision=schedule.revision,
        )
        patients = PatientService()
        patient = patients.create(
            actor=actor,
            data=PatientInput(full_name="Maria Aparecida da Silva", email=EMAIL, contact_preference="email"),
        )
        patients.grant_consent(
            actor=actor,
            patient_id=patient.sysid,
            purpose="med_patients.contact",
            collected_via="paper",
            idempotency_key="contact",
        )
    with clinic.as_user(side.doctor) as doctor:
        RecordsService().open_chart(actor=doctor, patient_id=patient.sysid)
    clinic.write_instance_secret("med_telehealth", "jitsi_domain", "video.example.test")
    clinic.write_instance_secret("med_telehealth", "jitsi_app_id", "medvita")
    clinic.write_instance_secret("med_telehealth", "jitsi_app_secret", "s3cr3t-of-the-video-server")
    video = FakeVideo()
    found = Scenario(clinic, schedule, kind, patient, next_monday(), video)

    def send_notice(self, **kwargs):
        found.sent.append(kwargs)
        return NoticeResult(True)

    monkeypatch.setattr(PatientService, "send_notice", send_notice)
    return found


@pytest.fixture
def scenario(clinic, monkeypatch, settings):
    from cryptography.fernet import Fernet

    settings.SKELETON_PUBLIC_URL = "http://testserver"
    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]  # The deployment's keyring of the secrets.
    found = build(clinic, monkeypatch)
    with backends.override(found.video):
        yield found
