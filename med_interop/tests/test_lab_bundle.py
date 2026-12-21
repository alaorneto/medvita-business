"""Reading a laboratory's FHIR Bundle (``fhir/lab.py``, #42): pure functions, no database."""

from __future__ import annotations

import base64
import datetime as dt
import json
import uuid
from types import SimpleNamespace

import pytest

from .. import inbound
from ..fhir import lab
from . import labs


def read(found):
    return lab.read(labs.body(found))


def test_a_report_gives_the_patient_the_order_the_values_and_the_pdf():
    found = read(
        labs.bundle(
            cpf="111.444.777-35",
            order="X00000012",
            observations=(
                labs.observation(value=5.25),
                labs.observation(loinc="5196-1", value=None, valueString="Não reagente"),
                labs.observation(loinc="", value=12),
            ),
        )
    )
    assert found.cpf == labs.CPF and found.birth_date == dt.date(1990, 5, 1)
    assert found.order_code == "X00000012" and found.collected_on == dt.date(2026, 12, 1)
    assert found.patient_name == "Maria Paciente"
    assert found.pdf == labs.PDF
    first, second, third = found.results
    assert (first.loinc, first.value, first.unit, first.value_text) == ("1558-6", "5.25", "mg/dL", "")
    assert (second.loinc, second.value, second.value_text) == ("5196-1", "", "Não reagente")
    assert third.loinc == "" and third.value == "12"


def test_an_observation_without_loinc_system_keeps_its_name():
    observation = labs.observation()
    observation["code"] = {"coding": [{"system": "http://lab.example/codes", "code": "GLI"}], "text": "Glicemia"}
    (result,) = read(labs.bundle(observations=(observation,))).results
    assert (result.loinc, result.name) == ("", "Glicemia")


@pytest.mark.parametrize(
    ("value", "expected"),
    [(99, "99"), (99.0, "99"), (0.1, "0.1"), (12.3456, "12.3456"), (1000, "1000")],
)
def test_values_become_the_canonical_decimal_text(value, expected):
    (result,) = read(labs.bundle(observations=(labs.observation(value=value),))).results
    assert result.value == expected


def _broken(change):
    found = labs.bundle(order="X1")
    change(found)
    return found


def _resource(found, kind):
    return next(entry["resource"] for entry in found["entry"] if entry["resource"]["resourceType"] == kind)


@pytest.mark.parametrize(
    ("found", "code"),
    [
        (b"not json", "not_json"),
        (b'{"resourceType": "Patient"}', "not_bundle"),
        (_broken(lambda found: found["entry"].pop(0)), "no_patient"),
        (_broken(lambda found: _resource(found, "Patient").pop("birthDate")), "no_birth_date"),
        (_broken(lambda found: _resource(found, "Patient")["identifier"][0].update(value="11111111111")), "no_cpf"),
        (_broken(lambda found: _resource(found, "DiagnosticReport").update(status="preliminary")), "not_final"),
        (_broken(lambda found: _resource(found, "DiagnosticReport").pop("effectiveDateTime")), "no_collection_date"),
        (
            _broken(lambda found: _resource(found, "DiagnosticReport")["result"].append({"reference": "x"})),
            "unresolved_result",
        ),
        (_broken(lambda found: _resource(found, "Observation")["valueQuantity"].update(value=1.23456)), "bad_value"),
        (_broken(lambda found: _resource(found, "Observation")["valueQuantity"].update(value="9")), "bad_value"),
        (_broken(lambda found: _resource(found, "Observation").pop("valueQuantity")), "no_value"),
        (_broken(lambda found: _resource(found, "Observation")["code"]["coding"][0].update(code="x")), "bad_loinc"),
        (
            _broken(lambda found: _resource(found, "ServiceRequest")["identifier"][0].update(value="a b")),
            "bad_order_code",
        ),
        (
            _broken(
                lambda found: _resource(found, "DiagnosticReport")["presentedForm"][0].update(
                    data=base64.b64encode(b"<html>").decode()
                )
            ),
            "bad_pdf",
        ),
    ],
)
def test_a_bundle_that_cannot_be_read_says_why_without_its_values(found, code):
    raw = found if isinstance(found, bytes) else json.dumps(found).encode()
    with pytest.raises(lab.LabBundleError) as error:
        lab.read(raw)
    assert error.value.code == code
    assert labs.CPF not in str(error.value)


def test_a_bundle_without_order_or_pdf_is_still_read():
    found = read(labs.bundle(pdf=None))
    assert found.order_code == "" and found.pdf is None


def test_results_as_json_keep_the_lab_values():
    (result,) = read(labs.bundle()).results
    assert result.as_json() == {"loinc": "1558-6", "name": "Glicose", "value": "99", "unit": "mg/dL", "value_text": ""}


# ------------------------------------------------------------------------- matching (unit)

PATIENT = uuid.uuid4()
OTHER = uuid.uuid4()


@pytest.mark.parametrize(
    ("patient_id", "code", "order", "expected"),
    [
        (PATIENT, "X1", SimpleNamespace(patient_id=PATIENT), ()),
        (PATIENT, "", None, ()),
        (None, "", None, ("patient_unknown",)),
        (PATIENT, "X1", None, ("order_unknown",)),
        (PATIENT, "X1", SimpleNamespace(patient_id=OTHER), ("order_other_patient",)),
        (None, "X1", SimpleNamespace(patient_id=OTHER), ("patient_unknown",)),
    ],
)
def test_only_a_certain_patient_and_order_skip_the_review(patient_id, code, order, expected):
    assert inbound.reasons(patient_id, code, order) == expected


def test_the_signature_covers_the_timestamp_and_the_exact_body():
    raw = labs.body(labs.bundle())
    headers = labs.headers(raw, source="lab_0123456789abcdef", secret="segredo", at=1_800_000_000)
    expected = inbound.signature("segredo", "1800000000", raw)
    assert headers["X-Medvita-Signature"] == f"sha256={expected}"
    assert inbound.signature("segredo", "1800000001", raw) != expected
    assert inbound.signature("segredo", "1800000000", raw + b" ") != expected
