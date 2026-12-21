"""The RIA-R's ``Bundle`` and the codes' validators: pure functions, no database."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from .. import codes
from ..fhir import ria

ZONE = ZoneInfo("America/Sao_Paulo")


def _dose(**values) -> ria.Dose:
    base = {
        "requester_id": "98765",
        "cnes": "1234567",
        "identifier": "0d6c1c3e-8a2b-4cb4-9f55-0d0e2b7d8b11",
        "patient": "11144477735",
        "professional_cns": "898001160660060",
        "vaccine_code": "9",
        "manufacturer_code": "152",
        "lot": "LOTE123",
        "dose": "1",
        "route": "10890",
        "site": "2",
        "strategy": "1",
        "group": "000210",
        "maternal": "1",
        "applied_at": dt.datetime(2026, 12, 20, 9, 30, 15, 123456, tzinfo=ZONE),
        "timestamp": dt.datetime(2026, 12, 20, 10, 0, tzinfo=ZONE),
    }
    base.update(values)
    return ria.Dose(**base)


def _entries(bundle):
    composition, immunization = (entry["resource"] for entry in bundle["entry"])
    return composition, immunization


def _extension(resource, url):
    return next(item for item in resource["extension"] if item["url"] == url)


def test_bundle_carries_the_mandatory_elements_with_their_systems_and_profiles():
    bundle = ria.bundle(_dose(expiry=dt.date(2027, 6, 30)))
    assert bundle["resourceType"] == "Bundle"
    assert bundle["type"] == "document"
    assert bundle["identifier"] == {
        "system": "http://www.saude.gov.br/fhir/r4/NamingSystem/BRRNDS-98765",
        "value": "0d6c1c3e-8a2b-4cb4-9f55-0d0e2b7d8b11",
    }
    assert bundle["timestamp"] == "2026-12-20T10:00:00-03:00"
    assert [entry["fullUrl"] for entry in bundle["entry"]] == ["urn:uuid:transient-0", "urn:uuid:transient-1"]
    composition, immunization = _entries(bundle)

    assert composition["meta"]["profile"] == [ria.COMPOSITION_PROFILE]
    assert composition["status"] == "final"
    assert composition["type"] == {"coding": [{"system": ria.DOCUMENT_TYPE, "code": "RIA"}]}
    assert composition["subject"] == {"identifier": {"system": ria.INDIVIDUAL, "value": "11144477735"}}
    assert composition["author"] == [{"identifier": {"system": ria.ESTABLISHMENT, "value": "1234567"}}]
    assert composition["title"] == ria.TITLE
    assert composition["section"] == [{"entry": [{"reference": "urn:uuid:transient-1"}]}]
    assert "relatesTo" not in composition

    assert immunization["meta"]["profile"] == [ria.IMMUNIZATION_PROFILE]
    assert immunization["status"] == "completed"
    assert immunization["vaccineCode"]["coding"] == [{"system": ria.IMMUNOBIOLOGICAL, "code": "9"}]
    assert immunization["patient"]["identifier"]["value"] == "11144477735"
    assert immunization["occurrenceDateTime"] == "2026-12-20T09:30:15-03:00"
    assert immunization["manufacturer"] == {"identifier": {"system": ria.MANUFACTURER, "value": "152"}}
    assert immunization["lotNumber"] == "LOTE123"
    assert immunization["expirationDate"] == "2027-06-30"
    assert immunization["site"]["coding"] == [{"system": ria.SITE, "code": "2"}]
    assert immunization["route"]["coding"] == [{"system": ria.ROUTE, "code": "10890"}]
    assert immunization["performer"] == [{"actor": {"reference": "Practitioner/898001160660060"}}]
    protocol = immunization["protocolApplied"][0]
    assert protocol["doseNumberString"] == "1"
    assert protocol["extension"] == [
        {"url": ria.STRATEGY_EXTENSION, "valueCodeableConcept": {"coding": [{"system": ria.STRATEGY, "code": "1"}]}}
    ]
    assert _extension(immunization, ria.GROUP_EXTENSION)["valueCodeableConcept"]["coding"][0]["code"] == "000210"
    assert _extension(immunization, ria.MATERNAL_EXTENSION)["valueCodeableConcept"]["coding"][0]["code"] == "1"
    assert all(item["url"] != ria.LEPROSY_EXTENSION for item in immunization["extension"])


def test_bundle_without_expiry_leaves_it_out():
    _composition, immunization = _entries(ria.bundle(_dose()))
    assert "expirationDate" not in immunization


def test_correction_relates_to_the_replaced_composition_with_the_same_identifier():
    bundle = ria.bundle(_dose(replaces="abc-123"))
    composition, _immunization = _entries(bundle)
    assert composition["relatesTo"] == [{"code": "replaces", "targetReference": {"reference": "Composition/abc-123"}}]
    assert bundle["identifier"]["value"] == "0d6c1c3e-8a2b-4cb4-9f55-0d0e2b7d8b11"


@pytest.mark.parametrize("contact", [True, False])
def test_bcg_carries_the_leprosy_contact(contact):
    _composition, immunization = _entries(ria.bundle(_dose(vaccine_code=codes.BCG, leprosy_contact=contact)))
    assert _extension(immunization, ria.LEPROSY_EXTENSION) == {"url": ria.LEPROSY_EXTENSION, "valueBoolean": contact}


def test_a_moment_without_offset_is_refused():
    with pytest.raises(ValueError):
        ria.bundle(_dose(applied_at=dt.datetime(2026, 12, 20, 9, 30)))


@pytest.mark.parametrize(
    ("value", "valid"),
    [("1234567", True), ("0000000", False), ("123456", False), ("12345678", False), ("12a4567", False), ("", False)],
)
def test_cnes_validator(value, valid):
    assert codes.is_cnes(value) is valid


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        ("898001160660060", True),
        ("700000000000110", True),
        ("898 0011 6066 0060", True),
        ("898001160660061", False),
        ("398001160660060", False),
        ("89800116066006", False),
    ],
)
def test_cns_validator(value, valid):
    assert codes.is_cns(value) is valid


def test_citizen_prefers_the_cpf_then_the_cns():
    assert codes.citizen("111.444.777-35", "700000000000110") == "11144477735"
    assert codes.citizen("", "700000000000110") == "700000000000110"
    assert codes.citizen("12345678900", "") == ""
    assert codes.citizen("", "") == ""
