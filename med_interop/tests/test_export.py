"""The FHIR export of a chart (#41): what goes, what never goes, who may export and the trail."""

from __future__ import annotations

import base64
import json
from datetime import date

import pytest
from django.test import Client
from django.urls import reverse

from applications.med_records.service_api import RecordsService
from skeleton.service_api import NotFound
from skeleton.service_api.access import AccessService

from ..fhir import chart as fhir
from ..service_api import InteropService
from . import r4
from . import scenario as setup

scenario = setup.scenario
BODY = "Dipirona 500 mg, 1 comprimido de 6/6 h se dor."


def full_chart(scenario):
    """A chart with a signed encounter (with an ICD-10), a draft one, an allergy, a medication,
    an issued and a draft document, a confirmed lab result with LOINC and a dose."""
    records = RecordsService()
    patient = scenario.patient()
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        chart = records.open_chart(actor=doctor, patient_id=patient.sysid)
        draft = records.start_encounter(actor=doctor, chart_id=chart.sysid, idempotency_key="signed")
        draft = records.save_section(
            actor=doctor,
            encounter_id=draft.header.sysid,
            section_type="med_records.assessment",
            data=(
                ("diagnoses", [{"code": "J45.0", "description": "Asma predominantemente alérgica", "primary": True}]),
            ),
            text="",
            expected_revision=draft.header.revision,
        )
        draft = records.save_section(
            actor=doctor,
            encounter_id=draft.header.sysid,
            section_type="med_records.vitals",
            data=(("systolic", "120"), ("diastolic", "80"), ("temperature", "36,5")),
            text="",
            expected_revision=draft.header.revision,
        )
        draft = records.save_section(
            actor=doctor,
            encounter_id=draft.header.sysid,
            section_type="med_records.free_text",
            data=(),
            text="Chiado há 3 dias <sem febre>.",
            expected_revision=draft.header.revision,
        )
        signed = records.sign_encounter(
            actor=doctor, encounter_id=draft.header.sysid, expected_revision=draft.header.revision
        )
        other = records.start_encounter(actor=doctor, chart_id=chart.sysid, idempotency_key="draft")
        records.add_allergy(
            actor=doctor,
            chart_id=chart.sysid,
            substance="Penicilina",
            category="drug",
            reaction="Urticária",
            severity="severe",
            idempotency_key="allergy",
        )
        records.add_medication(
            actor=doctor,
            chart_id=chart.sysid,
            name="Salbutamol",
            dose="100 mcg",
            frequency="se crise",
            idempotency_key="medication",
        )
        document = records.draft_document(
            actor=doctor, chart_id=chart.sysid, kind="med_records.simple_prescription", idempotency_key="rx"
        )
        document = records.update_document(
            actor=doctor,
            document_id=document.header.sysid,
            title="Receita simples",
            body=BODY,
            expected_revision=document.header.revision,
        )
        issued = records.issue_document(
            actor=doctor, document_id=document.header.sysid, expected_revision=document.header.revision
        )
        unsent = records.draft_document(
            actor=doctor, chart_id=chart.sysid, kind="med_records.referral", idempotency_key="draft-doc"
        )
        marker = records.create_lab_marker(
            actor=doctor,
            archive_id=chart.archive_id,
            code="glicx",
            name="Glicose de jejum",
            unit="mg/dL",
            loinc="1558-6",
            idempotency_key="glucose",
        )
        results = records.draft_lab_results(
            actor=doctor, chart_id=chart.sysid, collected_on=date(2026, 12, 1), idempotency_key="lab"
        )
        results = records.set_lab_result(
            actor=doctor,
            result_set_id=results.header.sysid,
            marker_ref=marker.ref,
            value="99",
            expected_revision=results.header.revision,
        )
        confirmed = records.confirm_lab_results(
            actor=doctor, result_set_id=results.header.sysid, expected_revision=results.header.revision
        )
    dose = scenario.dose(patient, run=False)
    return {
        "patient": patient,
        "chart": chart,
        "signed": signed,
        "draft": other,
        "document": issued,
        "draft_document": unsent,
        "results": confirmed,
        "dose": dose,
    }


def export(scenario, chart_id, user=None):
    with scenario.clinic.as_user(user or scenario.side.doctor) as actor:
        return InteropService().export_chart(actor=actor, chart_id=chart_id)


def _by_type(bundle):
    found = {}
    for entry in bundle["entry"]:
        found.setdefault(entry["resource"]["resourceType"], []).append(entry["resource"])
    return found


def _export_rows(scenario, chart_id):
    """The export rows of the chart's trail, read by the administrator, who grants herself the archive."""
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
    with scenario.clinic.as_user(scenario.side.admin) as admin:
        entries = records.access_log(actor=admin, chart_id=chart_id).items
    return [entry for entry in entries if entry.action == "export" and entry.target_app == "med_interop"]


def test_the_chart_goes_as_a_fhir_collection(scenario):
    made = full_chart(scenario)
    found = export(scenario, made["chart"].sysid)
    assert found.filename == f"prontuario-fhir-{made['chart'].sysid}.json"
    assert "Maria" not in found.filename
    bundle = json.loads(found.content)
    assert bundle["resourceType"] == "Bundle" and bundle["type"] == "collection"
    assert found.resource_count == len(bundle["entry"])
    assert r4.check(bundle) == []
    types = _by_type(bundle)

    (patient,) = types["Patient"]
    assert patient["id"] == str(made["patient"].sysid)
    assert {"type": {"text": "CPF"}, "system": fhir.ria.INDIVIDUAL, "value": setup.PATIENT_CPF} in patient["identifier"]

    (encounter,) = types["Encounter"]
    assert encounter["id"] == str(made["signed"].header.sysid)
    assert encounter["status"] == "finished"
    assert "Chiado há 3 dias &lt;sem febre&gt;." in encounter["text"]["div"]
    assert str(made["draft"].header.sysid) not in found.content.decode()
    # The Prontuário's labels and units, never the internal name of a field.
    for expected in ("Consulta", "<h4>Sinais vitais</h4>", "Pressão arterial: 120/80 mmHg", "Temperatura: 36,5 °C"):
        assert expected in encounter["text"]["div"]
    assert "systolic" not in found.content.decode()

    (condition,) = types["Condition"]
    assert condition["code"]["coding"][0] == {
        "system": fhir.ICD10,
        "code": "J45.0",
        "display": "Asma predominantemente alérgica",
    }
    assert condition["encounter"] == {"reference": f"urn:uuid:{made['signed'].header.sysid}"}

    (allergy,) = types["AllergyIntolerance"]
    assert allergy["code"] == {"text": "Penicilina"} and allergy["category"] == ["medication"]
    assert allergy["criticality"] == "high"
    (medication,) = types["MedicationStatement"]
    assert medication["status"] == "active" and medication["medicationCodeableConcept"] == {"text": "Salbutamol"}

    (observation,) = types["Observation"]
    assert observation["code"]["coding"][0]["system"] == fhir.LOINC
    assert observation["code"]["coding"][0]["code"] == "1558-6"
    assert observation["valueQuantity"] == {"value": 99, "unit": "mg/dL"}
    assert observation["effectiveDateTime"] == "2026-12-01"

    (document,) = types["DocumentReference"]
    assert document["id"] == str(made["document"].header.sysid)
    assert base64.b64decode(document["content"][0]["attachment"]["data"]).decode() == BODY
    assert str(made["draft_document"].header.sysid) not in found.content.decode()

    (immunization,) = types["Immunization"]
    assert immunization["id"] == str(made["dose"].sysid) and immunization["lotNumber"] == "LOTE123"
    assert types["Practitioner"]

    urls = {entry["fullUrl"] for entry in bundle["entry"]}
    assert all(reference in urls for reference in fhir.references(bundle["entry"]))


def test_the_export_goes_to_the_chart_trail(scenario):
    made = full_chart(scenario)
    export(scenario, made["chart"].sysid)
    (row,) = _export_rows(scenario, made["chart"].sysid)
    assert row.actor_id == scenario.side.doctor.pk and row.via == "med_interop.fhir_export"


def test_who_does_not_read_the_chart_gets_not_found_and_no_trail(scenario, clinic):
    made = full_chart(scenario)
    with pytest.raises(NotFound):
        export(scenario, made["chart"].sysid, user=scenario.side.reception)
    setup.prepare(clinic, clinic.b)
    with clinic.as_user(clinic.b.doctor, clinic.b.organization) as doctor:
        with pytest.raises(NotFound):
            InteropService().export_chart(actor=doctor, chart_id=made["chart"].sysid)
    assert _export_rows(scenario, made["chart"].sysid) == []


def test_the_download_is_a_post_with_no_personal_name(scenario):
    made = full_chart(scenario)
    url = reverse("med_interop:export", args=(scenario.clinic.org_a.pk, made["chart"].sysid))
    client = Client()
    client.force_login(scenario.side.doctor)
    assert client.get(url).status_code == 405
    response = client.post(url)
    assert response.status_code == 200
    assert response["Content-Type"].startswith("application/fhir+json")
    assert response["Content-Disposition"] == f'attachment; filename="prontuario-fhir-{made["chart"].sysid}.json"'
    assert "no-store" in response["Cache-Control"]
    assert json.loads(response.content)["type"] == "collection"
    reception = Client()
    reception.force_login(scenario.side.reception)
    assert reception.post(url).status_code == 404
    tab = client.get(reverse("med_interop:patient", args=(scenario.clinic.org_a.pk, made["patient"].sysid)))
    assert "Exportar o prontuário" in tab.content.decode()
