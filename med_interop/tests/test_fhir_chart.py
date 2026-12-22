"""The mapping of a chart to FHIR R4 (``fhir/chart.py``): pure functions, no database."""

from __future__ import annotations

import base64
import datetime as dt
import json
import uuid
from types import SimpleNamespace as Row

import pytest

from ..fhir import chart as fhir
from . import r4

UTC = dt.UTC
WHEN = dt.datetime(2026, 12, 20, 13, 30, tzinfo=UTC)
PATIENT = uuid.uuid4()
DOCTOR = uuid.uuid4()
NURSE = uuid.uuid4()


def _patient(**values):
    base = {
        "full_name": "Maria Paciente",
        "social_name": "",
        "birth_date": dt.date(1990, 5, 1),
        "sex": "female",
        "cpf": "11144477735",
        "national_health_card": "",
        "phone": "11999990000",
        "phone_secondary": "",
        "email": "",
        "postal_code": "01310-100",
        "street": "Avenida Paulista",
        "number": "1000",
        "complement": "",
        "district": "Bela Vista",
        "city": "São Paulo",
        "state": "SP",
        "status": "active",
        "deceased_on": None,
    }
    base.update(values)
    return Row(**base)


def _header(**values):
    base = {
        "sysid": uuid.uuid4(),
        "code": "AT-1",
        "kind": "consultation",
        "occurred_at": WHEN,
        "author_id": DOCTOR,
        "author_name": "Dra. Ana",
        "author_council": "CRM-SP 123456",
        "amends_id": None,
        "signed": True,
        "signed_at": WHEN,
    }
    base.update(values)
    return Row(**base)


def _section(section_type, text="", data=None):
    return Row(sysid=uuid.uuid4(), section_type=section_type, data_json=json.dumps(data or {}), text=text)


def _encounter(*sections, **values):
    return Row(header=_header(**values), sections=sections)


def _result(**values):
    base = {
        "sysid": uuid.uuid4(),
        "marker_ref": "a:1",
        "marker_code": "glic",
        "marker_name": "Glicose",
        "unit": "mg/dL",
        "value": "99",
        "value_text": "",
        "range_low": "70",
        "range_high": "99",
        "range_label": "Jejum",
        "flag": "normal",
    }
    base.update(values)
    return Row(**base)


def _lab_set(*results, supersedes=None):
    header = Row(
        sysid=uuid.uuid4(),
        code="EX-1",
        collected_on=dt.date(2026, 12, 1),
        confirmed_at=WHEN,
        author_id=DOCTOR,
        supersedes_id=supersedes,
    )
    return Row(header=header, results=results)


def _document(**values):
    base = {
        "sysid": uuid.uuid4(),
        "code": "DOC-1",
        "kind": "med_records.simple_prescription",
        "title": "Receita simples",
        "issued_at": WHEN,
        "author_id": DOCTOR,
        "author_name": "Dra. Ana",
        "author_council": "CRM-SP 123456",
        "encounter_id": None,
        "replaces_id": None,
        "replaced_by_code": "",
    }
    base.update(values)
    return Row(**base)


def _dose(**values):
    base = {
        "sysid": uuid.uuid4(),
        "vaccine_code": "9",
        "vaccine_name": "Hepatite B",
        "applied_at": WHEN,
        "lot": "L1",
        "expiry": dt.date(2027, 1, 1),
        "site": "2",
        "route": "10890",
        "dose": "1",
        "professional_id": NURSE,
        "status": "sent",
    }
    base.update(values)
    return Row(**base)


def _record(**values):
    base = {
        "export_id": uuid.uuid4(),
        "chart_id": uuid.uuid4(),
        "patient_id": PATIENT,
        "exported_at": WHEN,
        "patient": _patient(),
        "read_section": lambda section: ("Observações adicionais", section.text),
        "kind_label": lambda kind: {"consultation": "Consulta"}.get(kind, kind),
    }
    base.update(values)
    return fhir.ChartRecord(**base)


def _full():
    encounter = _encounter(
        _section("med_records.free_text", "Dor <forte> & febre"),
        _section(
            fhir.ASSESSMENT,
            data={"diagnoses": [{"code": "J45.0", "description": "Asma", "primary": True}, {"code": "R05"}]},
        ),
    )
    addendum = _encounter(
        _section("med_records.free_text", "Adendo"), kind="addendum", amends_id=encounter.header.sysid
    )
    return _record(
        encounters=(encounter, addendum),
        allergies=(
            Row(
                sysid=uuid.uuid4(),
                substance="Penicilina",
                category="drug",
                reaction="Urticária",
                severity="severe",
                status="active",
                noted_on=dt.date(2020, 1, 1),
            ),
            Row(
                sysid=uuid.uuid4(),
                substance="Látex",
                category="other",
                reaction="",
                severity="unknown",
                status="refuted",
                noted_on=None,
            ),
        ),
        medications=(
            Row(
                sysid=uuid.uuid4(),
                name="Salbutamol",
                dose="100 mcg",
                route="inalatória",
                frequency="se crise",
                started_on=dt.date(2026, 1, 1),
                ended_on=None,
                status="suspended",
                note="",
            ),
        ),
        documents=((_document(encounter_id=encounter.header.sysid), "Dipirona 500 mg"),),
        lab_sets=(
            _lab_set(
                _result(),
                _result(
                    marker_ref="a:2",
                    marker_code="hb",
                    marker_name="HBsAg",
                    unit="",
                    value="",
                    value_text="Não reagente",
                    range_low="",
                    range_high="",
                    range_label="",
                    flag="unknown",
                ),
            ),
        ),
        loinc={"a:1": "1558-6"},
        doses=(_dose(), _dose(status="replaced")),
        professionals={NURSE: fhir.Practitioner(NURSE, "Enf. Bia", "COREN-SP 99")},
    )


def _types(bundle):
    found = {}
    for entry in bundle["entry"]:
        found.setdefault(entry["resource"]["resourceType"], []).append(entry["resource"])
    return found


def test_every_resource_passes_the_r4_checks_and_every_reference_resolves():
    bundle = fhir.bundle(_full())
    assert r4.check(bundle) == []
    urls = {entry["fullUrl"] for entry in bundle["entry"]}
    found = list(fhir.references(bundle["entry"]))
    assert found and all(reference in urls for reference in found)
    assert bundle["entry"][0]["resource"]["resourceType"] == "Patient"


def test_the_patient_carries_identifiers_name_gender_and_address():
    patient = fhir.patient(_record())
    assert patient["identifier"] == [{"type": {"text": "CPF"}, "system": fhir.ria.INDIVIDUAL, "value": "11144477735"}]
    assert patient["name"] == [{"use": "official", "text": "Maria Paciente"}]
    assert patient["gender"] == "female" and patient["birthDate"] == "1990-05-01"
    assert patient["address"][0]["city"] == "São Paulo" and patient["address"][0]["country"] == "BR"
    assert fhir.patient(_record(patient=_patient(sex="intersex")))["gender"] == "other"
    assert fhir.patient(_record(patient=None)) == {"resourceType": "Patient", "id": str(PATIENT)}


def test_encounter_sections_become_the_escaped_narrative_and_icd10_the_conditions():
    types = _types(fhir.bundle(_full()))
    encounter, addendum = types["Encounter"]
    assert "Dor &lt;forte&gt; &amp; febre" in encounter["text"]["div"]
    assert "<h4>Observações adicionais</h4>" in encounter["text"]["div"]
    assert (
        encounter["class"]["code"] == "AMB"
        and encounter["participant"][0]["individual"]["reference"] == f"urn:uuid:{DOCTOR}"
    )
    assert addendum["partOf"] == {"reference": f"urn:uuid:{encounter['id']}"}
    first, second = types["Condition"]
    assert first["code"]["coding"] == [{"system": fhir.ICD10, "code": "J45.0", "display": "Asma"}]
    assert second["code"] == {"coding": [{"system": fhir.ICD10, "code": "R05"}], "text": "R05"}
    assert first["verificationStatus"]["coding"][0]["code"] == "provisional"
    assert first["id"] != second["id"]


def test_allergies_and_medications_map_to_the_r4_value_sets():
    types = _types(fhir.bundle(_full()))
    active, refuted = types["AllergyIntolerance"]
    assert active["category"] == ["medication"] and active["criticality"] == "high"
    assert active["reaction"] == [{"manifestation": [{"text": "Urticária"}], "severity": "severe"}]
    assert refuted["verificationStatus"]["coding"][0]["code"] == "refuted"
    assert refuted["clinicalStatus"]["coding"][0]["code"] == "inactive"
    assert "category" not in refuted and refuted["criticality"] == "unable-to-assess"
    (medication,) = types["MedicationStatement"]
    assert medication["status"] == "on-hold" and medication["dosage"] == [{"text": "100 mcg · inalatória · se crise"}]


def test_lab_results_carry_loinc_when_known_and_the_value_as_number_or_text():
    quantity, text = _types(fhir.bundle(_full()))["Observation"]
    assert quantity["code"]["coding"] == [{"system": fhir.LOINC, "code": "1558-6", "display": "Glicose"}]
    assert quantity["valueQuantity"] == {"value": 99, "unit": "mg/dL"}
    assert quantity["referenceRange"] == [
        {"low": {"value": 70, "unit": "mg/dL"}, "high": {"value": 99, "unit": "mg/dL"}, "text": "Jejum"}
    ]
    assert quantity["interpretation"][0]["coding"][0]["code"] == "N"
    assert quantity["status"] == "final" and quantity["category"][0]["coding"][0]["code"] == "laboratory"
    assert text["code"] == {"text": "HBsAg"} and text["valueString"] == "Não reagente"
    assert "referenceRange" not in text and "interpretation" not in text
    corrected = fhir.observation(_record(), _lab_set(_result(), supersedes=uuid.uuid4()), _result())
    assert corrected["status"] == "amended"


@pytest.mark.parametrize(("value", "expected"), [("99", 99), ("5.25", 5.25), ("0.10", 0.1), ("abc", None), ("", None)])
def test_decimals_become_json_numbers(value, expected):
    assert fhir.number(value) == expected


def test_documents_carry_their_text_and_doses_their_codes():
    types = _types(fhir.bundle(_full()))
    (document,) = types["DocumentReference"]
    assert base64.b64decode(document["content"][0]["attachment"]["data"]).decode() == "Dipirona 500 mg"
    assert document["status"] == "current" and document["context"]["encounter"][0]["reference"].startswith("urn:uuid:")
    replaced = fhir.document(_record(), _document(replaced_by_code="DOC-2"), "x")
    assert replaced["status"] == "superseded"
    (immunization,) = types["Immunization"]
    assert immunization["vaccineCode"]["coding"] == [{"system": fhir.ria.IMMUNOBIOLOGICAL, "code": "9"}]
    assert immunization["protocolApplied"] == [{"doseNumberString": "1"}]
    assert immunization["performer"] == [{"actor": {"reference": f"urn:uuid:{NURSE}"}}]
    names = {item["id"]: item.get("name") for item in types["Practitioner"]}
    assert names[str(NURSE)] == [{"text": "Enf. Bia"}]


def test_a_moment_without_offset_is_refused():
    with pytest.raises(ValueError):
        fhir.bundle(_record(exported_at=dt.datetime(2026, 12, 20, 13, 30)))
