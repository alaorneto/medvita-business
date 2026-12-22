"""A clinic with the AI assistant, made through the public services of Medvita Core and of this app.

Organization A gets the patients, the shared records with Dra. Ana (the doctor of ``clinic.a``, a
physician), a patient who consented to the recording, a signed encounter of earlier and the
encounter draft of today, and the assistant with its terms accepted by the administrator. The
platform's credential is written as instance secrets. The providers are doubles of the backends
(``FakeTranscription`` and ``FakeLanguage``): the CI never calls AWS.
"""

from __future__ import annotations

import io
import json
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from unittest import mock

import pytest
from django.utils import timezone

from applications.med_patients.service_api import PatientInput, PatientService
from applications.med_records.service_api import RecordsService
from applications.med_scheduling.service_api import SchedulingService
from skeleton.testing.jobs import run_pending_jobs

from .. import backends
from ..backends import Completion
from ..service_api import PURPOSE, AssistantService

# The first bytes of a WebM file (its EBML header), as the browser's MediaRecorder writes it.
WEBM = b"\x1a\x45\xdf\xa3" + b"\x9f\x42\x86\x81\x01" + b"\x00" * 2048
TRANSCRIPT = (
    "Falante 1: Bom dia, o que a senhora está sentindo?\n"
    "Falante 2: Dor de cabeça há três dias, pior à tarde.\n"
    "Falante 1: Toma algum remédio? Fuma?\n"
    "Falante 2: Só dipirona quando dói. Não fumo."
)
DRAFTS = {
    "drafts": [
        {
            "target": "med_records.anamnesis.chief_complaint",
            "text": "Cefaleia há três dias.",
            "source": "Falante 2: dor de cabeça há três dias",
        },
        {
            "target": "med_records.anamnesis.history",
            "text": "Cefaleia há três dias, com piora à tarde. Usa dipirona quando tem dor.",
            "source": "Falante 2: pior à tarde / Falante 2: só dipirona quando dói",
        },
        {"target": "med_records.anamnesis.habits", "text": "Nega tabagismo.", "source": "Falante 2: não fumo"},
        # Never a field of the physician's judgment: the app keeps only the fields of its targets.
        {"target": "med_records.assessment", "text": "Enxaqueca.", "source": "-"},
    ]
}


class FakeTranscription:
    """The transcription provider's double: started once per key, ready after ``pending`` checks."""

    label = "Transcrição de teste"

    def __init__(self) -> None:
        self.started: list[dict[str, Any]] = []
        self.checked: list[str] = []
        self.discarded: list[str] = []
        self.pending = 0
        self.text = TRANSCRIPT
        self.error: Exception | None = None

    def start(self, *, settings, key, audio, media_format) -> None:
        if self.error is not None:
            raise self.error
        self.started.append({"settings": settings, "key": key, "audio": audio, "media_format": media_format})

    def result(self, *, settings, key) -> str | None:
        self.checked.append(key)
        if self.pending:
            self.pending -= 1
            return None
        return self.text

    def discard(self, *, settings, key) -> None:
        self.discarded.append(key)


class FakeLanguage:
    """The language model's double: the drafts of ``DRAFTS``, or the summary, as the model would answer."""

    label = "Modelo de teste"

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.drafts = json.dumps(DRAFTS, ensure_ascii=False)
        self.summary = "Queixas e problemas registrados\n- Dor lombar [Observações, 01/12/2026]"
        self.errors: list[Exception] = []

    def complete(self, *, settings, system, prompt, max_tokens) -> Completion:
        self.calls.append({"settings": settings, "system": system, "prompt": prompt, "max_tokens": max_tokens})
        if self.errors:
            raise self.errors.pop(0)
        return Completion(self.drafts if "<transcricao>" in prompt else self.summary, 100, 50)


@dataclass
class Scenario:
    clinic: Any
    patient: Any
    chart: Any
    encounter: Any
    transcription: FakeTranscription
    language: FakeLanguage
    keys: int = 0
    clock: Any = field(default=None)

    @property
    def side(self) -> Any:
        return self.clinic.a

    def key(self, prefix: str) -> str:
        self.keys += 1
        return f"{prefix}-{self.keys}"

    def record(self, user: Any = None, *, encounter: Any = None, key: str | None = None) -> Any:
        encounter = encounter or self.encounter
        with self.clinic.as_user(user or self.side.doctor) as actor:
            return AssistantService().record(
                actor=actor,
                patient_id=self.patient.sysid,
                chart_id=self.chart.sysid,
                encounter_id=encounter.header.sysid,
                filename="consulta.webm",
                stream=io.BytesIO(WEBM),
                idempotency_key=key or self.key("recording"),
            )

    def work(self, rounds: int = 4, *, after: timedelta = timedelta(minutes=1)) -> None:
        """The due jobs, with the clock moved on each round (the checks of the transcription wait 20 s)."""
        moment = timezone.now()
        for _ in range(rounds):
            moment = moment + after
            with mock.patch("django.utils.timezone.now", return_value=moment):
                run_pending_jobs()

    def recording(self, recording_id: Any, user: Any = None) -> Any:
        with self.clinic.as_user(user or self.side.doctor) as actor:
            return AssistantService().recording(actor=actor, recording_id=recording_id)

    def current(self) -> Any:
        """The encounter draft as Dra. Ana reads it now."""
        with self.clinic.as_user(self.side.doctor) as actor:
            return RecordsService().encounter(actor=actor, encounter_id=self.encounter.header.sysid)


def build(clinic: Any) -> Scenario:
    """Organization A ready to record and summarize: the patient, the chart, the drafts and the assistant."""
    side = clinic.a
    groups = side.groups
    clinic.activate("med_assistant")
    records = RecordsService()
    with clinic.as_user(side.admin) as admin:
        PatientService().setup(
            actor=admin,
            name="Pacientes",
            writer_group_ids=(groups["reception"], groups["professionals"]),
            idempotency_key="patients",
        )
        records.setup(
            actor=admin, mode="shared", member_group_ids=(groups["professionals"],), idempotency_key="records"
        )
        # The professional with a council signs the encounters.
        scheduling = SchedulingService()
        scheduling.setup(
            actor=admin,
            practice_name="Consultório Central",
            reader_group_ids=tuple(groups.values()),
            manager_group_ids=(groups["reception"],),
            idempotency_key="practice",
        )
        scheduling.register_professional(
            actor=admin,
            membership_user_id=side.doctor.pk,
            display_name="Dra. Ana",
            council_number="123456",
            council_state="SP",
            idempotency_key="doctor",
        )
        AssistantService().setup(
            actor=admin,
            technical_director_name="Dr. Carlos Diretor",
            technical_director_council="CRM 654321/SP",
            accepted=True,
            idempotency_key="assistant",
        )
    with clinic.as_user(side.reception) as actor:
        patients = PatientService()
        patient = patients.create(actor=actor, data=PatientInput(full_name="Maria Aparecida da Silva"))
        patients.grant_consent(
            actor=actor, patient_id=patient.sysid, purpose=PURPOSE, collected_via="paper", idempotency_key="consent"
        )
    with clinic.as_user(side.doctor) as doctor:
        chart = records.open_chart(actor=doctor, patient_id=patient.sysid)
        earlier = records.start_encounter(actor=doctor, chart_id=chart.sysid, idempotency_key="earlier")
        earlier = records.save_section(
            actor=doctor,
            encounter_id=earlier.header.sysid,
            section_type="med_records.free_text",
            text="Dor lombar; orientações e retorno em 7 dias.",
            expected_revision=earlier.header.revision,
        )
        records.sign_encounter(
            actor=doctor, encounter_id=earlier.header.sysid, expected_revision=earlier.header.revision
        )
        encounter = records.start_encounter(actor=doctor, chart_id=chart.sysid, idempotency_key="today")
    clinic.write_instance_secret("med_assistant", "aws_access_key_id", "AKIDEXAMPLE")
    clinic.write_instance_secret("med_assistant", "aws_secret_access_key", "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY")
    clinic.write_instance_secret("med_assistant", "aws_s3_bucket", "medvita-assistant-test")
    return Scenario(clinic, patient, chart, encounter, FakeTranscription(), FakeLanguage())


@pytest.fixture
def scenario(clinic, settings):
    from cryptography.fernet import Fernet

    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]  # The deployment's keyring of the secrets.
    found = build(clinic)
    with backends.override(transcription=found.transcription, language=found.language):
        yield found
