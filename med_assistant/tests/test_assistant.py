"""The recorded consultation into drafts of the encounter (#52): terms, consent, the job, the draft, the retention."""

from __future__ import annotations

import io
from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone

from applications.med_patients.service_api import PatientInput, PatientService
from applications.med_records.service_api import RecordsService
from skeleton.service_api import Conflict, InvalidInput, NotFound
from skeleton.service_api.files import FileService

from .. import jobs, service_api
from ..backends import ProviderRefused, ProviderUnavailable
from ..models import Draft, Recording
from ..service_api import AI_LINE, AI_SECTION, RECORDING_TABLE, AssistantService
from . import scenario as setup

scenario = setup.scenario


def drafted(scenario):
    """A recording of Dra. Ana, transcribed and drafted by the jobs."""
    found = scenario.record()
    scenario.work()
    return scenario.recording(found.sysid)


def section(encounter, section_type):
    return next((item for item in encounter.sections if item.section_type == section_type), None)


def test_without_the_terms_nothing_records_nor_summarizes(scenario, monkeypatch):
    """Acceptance (#52, #53): the terms of this version, accepted, are the condition."""
    clinic = scenario.clinic
    with clinic.as_user(clinic.b.doctor, clinic.org_b) as doctor:  # B never accepted the terms.
        with pytest.raises(NotFound):
            AssistantService().request_summary(actor=doctor, patient_id=scenario.patient.sysid, idempotency_key="b")
    monkeypatch.setattr(service_api, "TERMS_VERSION", "2")  # A new text of the terms, not accepted yet.
    with pytest.raises(Conflict) as refused:
        scenario.record()
    assert refused.value.code == "terms_outdated"
    with clinic.as_user(scenario.side.doctor) as doctor, pytest.raises(Conflict) as refused:
        AssistantService().request_summary(actor=doctor, patient_id=scenario.patient.sysid, idempotency_key="a")
    assert refused.value.code == "terms_outdated"
    with clinic.as_system():
        assert not Recording.objects.exists()
    assert scenario.transcription.started == [] and scenario.language.calls == []


def test_without_the_patients_consent_the_panel_says_why_and_the_audio_is_refused(scenario):
    clinic, records, service = scenario.clinic, RecordsService(), AssistantService()
    with clinic.as_user(scenario.side.reception) as actor:
        other = PatientService().create(actor=actor, data=PatientInput(full_name="João sem consentimento"))
    with clinic.as_user(scenario.side.doctor) as doctor:
        chart = records.open_chart(actor=doctor, patient_id=other.sysid)
        encounter = records.start_encounter(actor=doctor, chart_id=chart.sysid, idempotency_key="other")
        panel = service.encounter_panel(
            actor=doctor, patient_id=other.sysid, chart_id=chart.sysid, encounter_id=encounter.header.sysid
        )
        assert (panel.terms_current, panel.consent, panel.can_record) == (True, False, False)
        with pytest.raises(Conflict) as refused:
            service.record(
                actor=doctor,
                patient_id=other.sysid,
                chart_id=chart.sysid,
                encounter_id=encounter.header.sysid,
                filename="consulta.webm",
                stream=io.BytesIO(setup.WEBM),
                idempotency_key="no-consent",
            )
    assert refused.value.code == "no_consent"
    with clinic.as_system():
        assert not Recording.objects.exists()


def test_only_the_author_records_in_an_unsigned_draft_and_only_audio(scenario):
    other = scenario.clinic.add_member(scenario.side, "outra.medica@example.test", "professionals", "physicians")
    with pytest.raises(Exception) as refused:  # noqa: PT011 - Forbidden for who is not the author
        scenario.record(other)
    assert type(refused.value).__name__ == "Forbidden"
    with scenario.clinic.as_user(scenario.side.doctor) as doctor, pytest.raises(InvalidInput):
        AssistantService().record(
            actor=doctor,
            patient_id=scenario.patient.sysid,
            chart_id=scenario.chart.sysid,
            encounter_id=scenario.encounter.header.sysid,
            filename="consulta.pdf",
            stream=io.BytesIO(b"%PDF-1.4"),
            idempotency_key="pdf",
        )


def test_the_recording_is_transcribed_once_its_audio_removed_and_its_drafts_kept(scenario):
    """Acceptance (#52): one call to the provider even with the job run twice; the audio goes."""
    scenario.transcription.pending = 2  # Two checks before the transcript is ready.
    found = scenario.record()
    assert found.status == "queued"
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        (attachment,) = FileService().list(actor=doctor, table_key=RECORDING_TABLE, record_id=found.sysid).items
        assert attachment.content_type == "audio/webm"
    scenario.work(6)
    recording = scenario.recording(found.sysid)
    assert recording.status == "drafted" and recording.audio_removed
    assert [item.target for item in recording.drafts] == [
        "med_records.anamnesis.chief_complaint",
        "med_records.anamnesis.history",
        "med_records.anamnesis.habits",
    ]  # Never the assessment: the model's answer to it is dropped.
    assert recording.drafts[1].source.startswith("Falante 2")
    (started,) = scenario.transcription.started
    assert started["audio"] == setup.WEBM and started["media_format"] == "webm"
    assert started["key"] == found.sysid.hex and started["settings"].bucket == "medvita-assistant-test"
    assert len(scenario.transcription.checked) == 3 and scenario.transcription.discarded == [found.sysid.hex]
    (call,) = scenario.language.calls
    assert setup.TRANSCRIPT in call["prompt"] and "Nunca sugira" in call["system"]
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        assert FileService().list(actor=doctor, table_key=RECORDING_TABLE, record_id=found.sysid).items == ()
    with scenario.clinic.as_system():
        row = Recording.objects.get()
        assert row.transcript == setup.TRANSCRIPT and row.audio_removed_at is not None
        jobs.transcribe(recording_id=found.sysid)  # The job again: nothing more.
    scenario.work()
    assert len(scenario.transcription.started) == 1 and len(scenario.language.calls) == 1
    again = scenario.record(key="recording-1")  # The same key: the same recording, no new job.
    assert again.sysid == found.sysid


def test_the_accepted_draft_goes_into_the_encounter_with_the_ai_line_and_nothing_is_signed(scenario):
    """Acceptance (#52): the physician's text, by the RecordsService, with the line of the AI's support."""
    recording = drafted(scenario)
    complaint, history, habits = recording.drafts
    service = AssistantService()
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        service.accept_draft(
            actor=doctor, draft_id=complaint.sysid, text="Cefaleia há 3 dias.", expected_revision=complaint.revision
        )
        service.accept_draft(
            actor=doctor, draft_id=history.sysid, text=history.text, expected_revision=history.revision
        )
        service.discard_draft(actor=doctor, draft_id=habits.sysid, expected_revision=habits.revision)
        with pytest.raises(Conflict):
            service.discard_draft(actor=doctor, draft_id=habits.sysid, expected_revision=habits.revision + 1)
    encounter = scenario.current()
    assert not encounter.header.signed
    anamnesis = section(encounter, "med_records.anamnesis")
    assert (
        '"chief_complaint": "Cefaleia h\\u00e1 3 dias."' in anamnesis.data_json
        or "Cefaleia há 3 dias." in anamnesis.data_json
    )
    assert "habits" not in anamnesis.data_json
    assert section(encounter, AI_SECTION).text == str(AI_LINE)
    assert len([item for item in encounter.sections if item.section_type == AI_SECTION]) == 1
    closed = scenario.recording(recording.sysid)
    assert closed.status == "closed" and closed.redacted
    assert [item.status for item in closed.drafts] == ["accepted", "accepted", "discarded"]
    assert all(item.text == "" and item.source == "" for item in closed.drafts)
    with scenario.clinic.as_system():
        assert Recording.objects.get().transcript == ""


def test_the_draft_goes_after_what_the_field_already_has(scenario):
    recording = drafted(scenario)
    history = recording.drafts[1]
    records = RecordsService()
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        current = records.encounter(actor=doctor, encounter_id=scenario.encounter.header.sysid)
        records.save_section(
            actor=doctor,
            encounter_id=scenario.encounter.header.sysid,
            section_type="med_records.anamnesis",
            data=(("history", "Digitado pelo médico."),),
            expected_revision=current.header.revision,
        )
        AssistantService().accept_draft(
            actor=doctor, draft_id=history.sysid, text="Do rascunho.", expected_revision=history.revision
        )
    data = section(scenario.current(), "med_records.anamnesis").data_json
    assert "Digitado pelo m" in data and "Do rascunho." in data
    assert data.index("Digitado") < data.index("Do rascunho")


def test_another_professional_the_reception_and_organization_b_do_not_see_the_recording(scenario):
    """Acceptance (#52): the request and its drafts are the physician's alone."""
    recording = drafted(scenario)
    draft = recording.drafts[0]
    clinic = scenario.clinic
    other = clinic.add_member(scenario.side, "outro.medico@example.test", "professionals", "physicians")
    service = AssistantService()
    for user, organization in (
        (other, clinic.org_a),
        (scenario.side.reception, clinic.org_a),
        (scenario.side.admin, clinic.org_a),
        (clinic.b.doctor, clinic.org_b),
    ):
        with clinic.as_user(user, organization) as actor:
            assert service.recordings(actor=actor) == ()
            with pytest.raises(NotFound):
                service.recording(actor=actor, recording_id=recording.sysid)
            with pytest.raises((NotFound, Conflict)):
                service.discard_draft(actor=actor, draft_id=draft.sysid, expected_revision=draft.revision)
    assert scenario.recording(recording.sysid).drafts[0].status == "proposed"


def test_the_retention_empties_the_transcript_and_the_drafts_after_7_days(scenario):
    """Acceptance (#52): 7 days, then only the situation stays."""
    recording = drafted(scenario)
    with scenario.clinic.as_system():
        jobs.retention()
        assert Draft.objects.filter(redacted_at__isnull=True).count() == 3  # Not yet.
        later = timezone.now() + timedelta(days=8)
        with mock.patch("django.utils.timezone.now", return_value=later):
            jobs.retention()
        row = Recording.objects.get()
        assert (row.status, row.transcript) == ("closed", "") and row.redacted_at is not None
        assert {(item.status, item.text, item.source) for item in Draft.objects.all()} == {("expired", "", "")}
    assert scenario.recording(recording.sysid).redacted


def test_a_failure_of_the_provider_is_tried_again(scenario):
    """Acceptance (#52): network or throttling, the core tries again; the request goes on afterwards."""
    scenario.transcription.error = ProviderUnavailable("network_error")
    found = scenario.record()
    scenario.work(1)
    assert scenario.recording(found.sysid).status == "queued"
    scenario.transcription.error = None
    scenario.work(5)
    assert scenario.recording(found.sysid).status == "drafted"
    assert len(scenario.transcription.started) == 1


def test_a_refusal_of_the_provider_fails_the_request_and_removes_the_audio(scenario):
    """Acceptance (#52): a 4xx is final: failed, the audio removed, the usage given back."""
    scenario.transcription.error = ProviderRefused("credential_refused")
    found = scenario.record()
    scenario.work()
    recording = scenario.recording(found.sysid)
    assert (recording.status, recording.failure, recording.audio_removed) == ("failed", "credential_refused", True)
    assert scenario.language.calls == []
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        assert FileService().list(actor=doctor, table_key=RECORDING_TABLE, record_id=found.sysid).items == ()


def test_an_unreadable_answer_of_the_model_fails_the_request(scenario):
    scenario.language.drafts = "Não sei responder."
    found = scenario.record()
    scenario.work()
    recording = scenario.recording(found.sysid)
    assert (recording.status, recording.failure) == ("failed", "answer_unreadable")
    with scenario.clinic.as_system():
        assert Recording.objects.get().transcript == ""


def test_a_request_stuck_for_a_day_fails_without_its_audio(scenario):
    scenario.transcription.pending = 10_000
    found = scenario.record()
    scenario.work(2)
    with scenario.clinic.as_system():
        with mock.patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(hours=25)):
            jobs.retention()
        row = Recording.objects.get()
        assert (row.status, row.failure) == ("failed", "timeout") and row.audio_removed_at is not None
    assert scenario.recording(found.sysid).status == "failed"
