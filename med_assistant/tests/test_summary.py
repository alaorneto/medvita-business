"""The summary of the patient's history (#53): read as the physician, in the trail, refused without access, not kept."""

from __future__ import annotations

from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone

from applications.med_records.service_api import RecordsService
from skeleton.service_api import Conflict, Forbidden, NotFound

from .. import jobs
from ..backends import ProviderRefused
from ..models import Summary
from ..service_api import AssistantService
from . import scenario as setup

scenario = setup.scenario


def ask(scenario, user=None, key="resumo"):
    with scenario.clinic.as_user(user or scenario.side.doctor) as actor:
        return AssistantService().request_summary(actor=actor, patient_id=scenario.patient.sysid, idempotency_key=key)


def show(scenario, summary_id, user=None):
    with scenario.clinic.as_user(user or scenario.side.doctor) as actor:
        return AssistantService().show_summary(actor=actor, summary_id=summary_id)


def read_trail(scenario):
    """The chart's trail, read by the administrator once she grants herself the reading of the archive."""
    from skeleton.service_api.access import AccessService

    records = RecordsService()
    with scenario.clinic.as_user(scenario.side.admin) as admin:
        for archive in records.managed_archives(actor=admin):
            AccessService().grant_record_access(
                actor=admin,
                table_key="med_records.archive",
                record_id=archive.sysid,
                action="read",
                membership_user_id=admin.pk,
            )
        return records.access_log(actor=admin, chart_id=scenario.chart.sysid).items


def test_the_summary_reads_the_record_as_the_physician_and_lands_in_the_trail(scenario):
    """Acceptance (#53): the read is the physician's, through the RecordsService, and the trail has it."""
    asked = ask(scenario)
    assert (asked.status, asked.encounters, asked.text) == ("queued", 1, "")
    trail = read_trail(scenario)
    reads = {item.action for item in trail if item.actor_id == scenario.side.doctor.pk}
    assert {"view_chart", "view_encounter"} <= reads
    (call,) = [item for item in [*scenario.language.calls] if "<prontuario>" in item["prompt"]] or [None]
    assert call is None  # Nothing goes to the provider in the request.
    scenario.work(1)
    (call,) = scenario.language.calls
    assert "Dor lombar; orientações e retorno em 7 dias." in call["prompt"] and "Dra. Ana" in call["prompt"]
    assert "Alergias ativas: nenhuma registrada." in call["prompt"] and "Nunca sugira" in call["system"]


def test_the_summary_is_shown_once_and_not_kept(scenario):
    """Acceptance (#53): the text goes in one answer; the request keeps only its situation."""
    asked = ask(scenario)
    with pytest.raises(Conflict):
        show(scenario, asked.sysid)  # The job has not run yet.
    scenario.work(1)
    with scenario.clinic.as_system():
        row = Summary.objects.get()
        assert row.status == "ready" and row.excerpt == "" and row.summary
    shown = show(scenario, asked.sysid)
    assert shown.status == "shown" and shown.text == scenario.language.summary
    trail = read_trail(scenario)
    assert any(item.target_app == "med_assistant" and item.target_id == asked.sysid for item in trail)
    again = show(scenario, asked.sysid)
    assert (again.status, again.text) == ("shown", "")
    with scenario.clinic.as_system():
        row = Summary.objects.get()
        assert (row.excerpt, row.summary) == ("", "") and row.redacted_at is not None


def test_without_access_to_the_record_the_summary_is_refused(scenario):
    """Acceptance (#53): no access is a refusal, never a summary of part of the record."""
    clinic = scenario.clinic
    with pytest.raises(NotFound):  # The reception reads the patient but not the assistant.
        ask(scenario, clinic.a.reception)
    other = clinic.add_member(scenario.side, "medico.sem.prontuario@example.test", "reception", "physicians")
    with pytest.raises(Forbidden) as refused:  # Reads the patient and the assistant, not the records.
        ask(scenario, other)
    assert refused.value.code == "no_access"
    with clinic.as_user(clinic.b.doctor, clinic.org_b) as doctor, pytest.raises(NotFound):
        AssistantService().request_summary(actor=doctor, patient_id=scenario.patient.sysid, idempotency_key="b")
    with clinic.as_system():
        assert not Summary.objects.exists()
    assert scenario.language.calls == []


def test_a_restricted_patient_is_refused(scenario):
    from applications.med_patients.service_api import PatientService

    with scenario.clinic.as_user(scenario.side.admin) as admin:
        header = PatientService().header(actor=admin, patient_id=scenario.patient.sysid)
        PatientService().restrict_processing(
            actor=admin, patient_id=scenario.patient.sysid, restricted=True, expected_revision=header.revision
        )
    with pytest.raises(Conflict) as refused:
        ask(scenario)
    assert refused.value.code == "restricted"


def test_only_the_physician_who_asked_sees_the_summary(scenario):
    asked = ask(scenario)
    scenario.work(1)
    other = scenario.clinic.add_member(scenario.side, "outra@example.test", "professionals", "physicians")
    with pytest.raises(NotFound):
        show(scenario, asked.sysid, other)
    assert show(scenario, asked.sysid).text


def test_a_summary_not_shown_in_15_minutes_is_emptied(scenario):
    asked = ask(scenario)
    scenario.work(1)
    with scenario.clinic.as_system():
        with mock.patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(minutes=16)):
            jobs.retention()
        row = Summary.objects.get()
        assert (row.status, row.summary, row.excerpt) == ("expired", "", "")
    assert show(scenario, asked.sysid).text == ""


def test_a_refusal_of_the_model_fails_the_summary(scenario):
    scenario.language.errors.append(ProviderRefused("model_refused"))
    asked = ask(scenario)
    scenario.work(1)
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        found = AssistantService().summary(actor=doctor, summary_id=asked.sysid)
    assert (found.status, found.failure) == ("failed", "model_refused")
    with scenario.clinic.as_system():
        assert Summary.objects.get().excerpt == ""
