"""The pages of the assistant: the encounter's page and its recorder, the drafts, the summary, the setup, the terms."""

from __future__ import annotations

import io
import json

import pytest
from django.test import Client
from django.urls import reverse

from skeleton.testing.slots import resolve_slot_for

from ..service_api import AssistantService
from . import scenario as setup

scenario = setup.scenario


def client_for(user):
    client = Client()
    client.force_login(user)
    return client


def encounter_url(scenario, name="encounter", *extra):
    args = (scenario.clinic.org_a.pk, scenario.patient.sysid, scenario.chart.sysid, scenario.encounter.header.sysid)
    return reverse(f"med_assistant:{name}", args=(*args, *extra))


def test_the_encounter_page_has_the_recorder_and_the_reception_does_not_reach_it(scenario):
    page = client_for(scenario.side.doctor).get(encounter_url(scenario))
    html = page.content.decode()
    assert page.status_code == 200 and "Gravar a consulta" in html and "data-recorder" in html
    assert "med_assistant/recorder.js" in html and "<script>" not in html
    assert "não sugere diagnóstico" in html and "Nenhuma consulta gravada neste atendimento." in html
    assert client_for(scenario.side.reception).get(encounter_url(scenario)).status_code == 404
    assert client_for(scenario.clinic.b.doctor).get(encounter_url(scenario)).status_code == 404


def test_the_page_says_why_it_does_not_record_without_consent(scenario):
    from applications.med_patients.service_api import PatientService

    with scenario.clinic.as_user(scenario.side.reception) as actor:
        patients = PatientService()
        (consent,) = [item for item in patients.consents(actor=actor, patient_id=scenario.patient.sysid)]
        patients.revoke_consent(actor=actor, consent_id=consent.sysid, expected_revision=consent.revision)
    html = client_for(scenario.side.doctor).get(encounter_url(scenario)).content.decode()
    assert "não consentiu com a gravação" in html and "data-recorder" not in html
    audio = io.BytesIO(setup.WEBM)
    audio.name = "consulta.webm"
    sent = client_for(scenario.side.doctor).post(encounter_url(scenario, "record"), {"key": "k", "audio": audio})
    assert sent.status_code == 303
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        assert AssistantService().recordings(actor=doctor) == ()


def test_the_audio_is_sent_followed_and_its_drafts_reviewed_on_the_page(scenario):
    client = client_for(scenario.side.doctor)
    audio = io.BytesIO(setup.WEBM)
    audio.name = "consulta.webm"
    sent = client.post(encounter_url(scenario, "record"), {"key": "gravacao", "audio": audio})
    assert sent.status_code == 303 and sent["Location"] == encounter_url(scenario)
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        (recording,) = AssistantService().recordings(actor=doctor)
    status = client.get(encounter_url(scenario, "recording_status", recording.sysid))
    assert json.loads(status.content)["state"] == "running"
    html = client.get(encounter_url(scenario)).content.decode()
    assert "Transcrevendo" in html
    scenario.work()
    status = json.loads(client.get(encounter_url(scenario, "recording_status", recording.sysid)).content)
    assert status["state"] == "done" and status["next_url"] == encounter_url(scenario)
    html = client.get(encounter_url(scenario)).content.decode()
    assert "Cefaleia há três dias." in html and "Levar ao atendimento" in html and "Fonte na consulta:" in html
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        draft = AssistantService().recording(actor=doctor, recording_id=recording.sysid).drafts[0]
    accepted = client.post(
        encounter_url(scenario, "accept", draft.sysid), {"text": "Cefaleia.", "expected_revision": draft.revision}
    )
    assert accepted.status_code == 303
    encounter = scenario.current()
    assert any("Cefaleia." in item.data_json for item in encounter.sections)
    assert not encounter.header.signed
    assert (
        client_for(scenario.side.reception)
        .get(encounter_url(scenario, "recording_status", recording.sysid))
        .status_code
        == 404
    )


def test_the_summary_is_asked_followed_shown_once_and_never_cached(scenario):
    client = client_for(scenario.side.doctor)
    form = client.get(encounter_url(scenario, "encounter_summary"))
    assert form.status_code == 200 and "Resumir o histórico" in form.content.decode()
    asked = client.post(encounter_url(scenario, "encounter_summary"), {"key": "resumo"})
    assert asked.status_code == 303
    waiting = client.get(asked["Location"]).content.decode()
    assert "Lendo o histórico" in waiting
    scenario.work(1)
    shown = client.get(asked["Location"])
    html = shown.content.decode()
    assert "Dor lombar" in html and "apoio de inteligência artificial" in html
    assert "no-store" in shown["Cache-Control"]
    again = client.get(asked["Location"]).content.decode()
    assert "Dor lombar" not in again and "já foi mostrado" in again
    assert client_for(scenario.side.reception).get(asked["Location"]).status_code == 404


def test_the_summary_page_of_an_encounter_not_read_is_not_found(scenario):
    other = scenario.clinic.add_member(scenario.side, "medica.fora@example.test", "physicians")
    refused = client_for(other).post(encounter_url(scenario, "encounter_summary"), {"key": "x"})
    assert refused.status_code == 404 and scenario.language.calls == []


def test_the_home_lists_the_physicians_own_requests(scenario):
    scenario.record()
    html = client_for(scenario.side.doctor).get(reverse("med_assistant:home", args=(scenario.clinic.org_a.pk,)))
    assert "Maria Aparecida da Silva" in html.content.decode() and "Na fila" in html.content.decode()
    other = client_for(scenario.side.reception).get(reverse("med_assistant:home", args=(scenario.clinic.org_a.pk,)))
    assert "Maria Aparecida da Silva" not in other.content.decode()


def test_the_settings_show_the_acceptance_and_take_it_again(scenario):
    client = client_for(scenario.side.admin)
    org = scenario.clinic.org_a.pk
    assert client.get(reverse("med_assistant:settings", args=(org,)))["Location"].endswith("/settings/terms/")
    page = client.get(reverse("med_assistant:settings_terms", args=(org,))).content.decode()
    assert "Dr. Carlos Diretor" in page and "Médio" in page and "Transferência internacional" in page
    # A tab of Configurações › Medvita › Prontuário, never a loose screen of "Apps" (#262).
    assert "Medvita · Prontuário" in page
    row = page.split('<nav class="link-tabs" aria-label="Prontuário">')[1].split("</nav>")[0]
    assert "Prontuário" in row and row.count('aria-current="page"') == 1 and row.rstrip().endswith("Assistente</a>")
    with scenario.clinic.as_user(scenario.side.admin) as admin:
        current = AssistantService().assistant(actor=admin)
    answer = client.post(
        reverse("med_assistant:settings_terms", args=(org,)),
        {
            "technical_director_name": "Dra. Beatriz Nova",
            "technical_director_council": "CRM 111222/SP",
            "accepted": "on",
            "expected_revision": current.revision,
        },
    )
    assert answer.status_code == 302
    with scenario.clinic.as_user(scenario.side.admin) as admin:
        assert AssistantService().assistant(actor=admin).technical_director_name == "Dra. Beatriz Nova"
    assert (
        client_for(scenario.side.doctor).post(reverse("med_assistant:settings_terms", args=(org,)), {}).status_code
        == 404
    )


def test_the_setup_step_takes_the_terms(clinic, settings):
    clinic.activate("med_assistant")
    client = client_for(clinic.a.admin)
    url = reverse("med_assistant:setup", args=(clinic.org_a.pk,))
    page = client.get(url).content.decode()
    assert "Termo de uso do assistente" in page and "Diretor técnico da clínica" in page
    refused = client.post(url, {"technical_director_name": "Dr. Carlos", "technical_director_council": "CRM 1/SP"})
    assert refused.status_code == 400  # Without the acceptance.
    done = client.post(
        url, {"technical_director_name": "Dr. Carlos", "technical_director_council": "CRM 1/SP", "accepted": "on"}
    )
    assert done.status_code == 302
    with clinic.as_user(clinic.a.admin) as admin:
        found = AssistantService().assistant(actor=admin)
    assert (found.risk_class, found.current, found.accepted_by_name) != ("", False, "")
    assert "foi aceito" in client.get(url).content.decode()


def names(actor, organization, subject):
    found = resolve_slot_for("med_records.encounter_draft_actions", actor=actor, organization=organization, **subject)
    return {item.contribution.name for item in found if item.contribution.owner_app == "med_assistant"}


def test_the_actions_of_the_draft_show_only_where_the_assistant_is(scenario):
    clinic = scenario.clinic
    subject = {
        "patient_id": scenario.patient.sysid,
        "chart_id": scenario.chart.sysid,
        "encounter_id": scenario.encounter.header.sysid,
    }
    assert names(scenario.side.doctor, clinic.org_a, subject) == {"med_assistant.record", "med_assistant.summary"}
    assert names(scenario.side.reception, clinic.org_a, subject) == set()
    assert names(clinic.b.doctor, clinic.org_b, subject) == set()  # B has no assistant.
    clinic.deactivate("med_assistant", clinic.org_a)
    assert names(scenario.side.doctor, clinic.org_a, subject) == set()


@pytest.mark.parametrize("person", ["reception", "doctor", "finance", "admin"])
def test_no_page_of_the_app_breaks(scenario, person):
    client = client_for(getattr(scenario.side, person))
    org = scenario.clinic.org_a.pk
    for name in ("home", "setup", "settings_terms"):
        assert client.get(reverse(f"med_assistant:{name}", args=(org,))).status_code in (200, 302, 403, 404)
