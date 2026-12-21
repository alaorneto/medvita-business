"""The RIA-R document (Registro de Imunobiológico Administrado em Rotina) as the RNDS takes it.

A pure function: ``bundle(dose)`` gives the FHIR R4 ``Bundle`` of type ``document`` with the
``Composition`` and the ``Immunization`` of one dose, on the profiles active on 21/12/2026
(``COMPOSITION_PROFILE`` and ``IMMUNIZATION_PROFILE``; ADR 1). A change of profile is an issue: the
RNDS gives 15 days for each technical revision. The JSON is built with the standard library only.

The patient goes only by the identifier (CPF or CNS), never by name; the establishment by its CNES;
the professional who applied by the CNS. A correction is a new document with the same
``identifier.value`` that ``relatesTo`` the one it replaces (``replaces``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

BASE = "http://www.saude.gov.br/fhir/r4"
COMPOSITION_PROFILE = f"{BASE}/StructureDefinition/BRRegistroImunobiologicoAdministradoRotina-2.0"
IMMUNIZATION_PROFILE = f"{BASE}/StructureDefinition/BRImunobiologicoAdministrado-3.0"
DOCUMENT_TYPE = f"{BASE}/CodeSystem/BRTipoDocumento"
INDIVIDUAL = f"{BASE}/StructureDefinition/BRIndividuo-1.0"
ESTABLISHMENT = f"{BASE}/StructureDefinition/BREstabelecimentoSaude-1.0"
IMMUNOBIOLOGICAL = f"{BASE}/CodeSystem/BRImunobiologico"
MANUFACTURER = f"{BASE}/CodeSystem/BRFabricantePNI"
SITE = f"{BASE}/CodeSystem/BRLocalAplicacao"
ROUTE = f"{BASE}/CodeSystem/BRViaAdministracao"
STRATEGY_EXTENSION = f"{BASE}/StructureDefinition/BREstrategiaVacinacao-1.0"
STRATEGY = f"{BASE}/CodeSystem/BREstrategiaVacinacao"
GROUP_EXTENSION = f"{BASE}/StructureDefinition/BRGrupoAtendimento"
GROUP = f"{BASE}/CodeSystem/BRGrupoAtendimento"
MATERNAL_EXTENSION = f"{BASE}/StructureDefinition/BRCondicaoMaternal"
MATERNAL = f"{BASE}/CodeSystem/BRCondicaoMaternal"
LEPROSY_EXTENSION = f"{BASE}/StructureDefinition/BRContatoHanseniase"
TITLE = "Registro de Imunobiologico Administrado na Rotina"
COMPOSITION_URL = "urn:uuid:transient-0"
IMMUNIZATION_URL = "urn:uuid:transient-1"


def requester_system(requester_id: str) -> str:
    """The ``identifier.system`` of the establishment's documents: ``BRRNDS-{id do solicitante}``."""
    return f"{BASE}/NamingSystem/BRRNDS-{requester_id}"


@dataclass(frozen=True, slots=True)
class Dose:
    """What one RIA-R carries, already checked by the service (codes of ``codes.py``)."""

    requester_id: str
    cnes: str
    identifier: str
    patient: str
    professional_cns: str
    vaccine_code: str
    manufacturer_code: str
    lot: str
    dose: str
    route: str
    site: str
    strategy: str
    group: str
    maternal: str
    applied_at: datetime
    timestamp: datetime
    expiry: date | None = None
    leprosy_contact: bool | None = None
    replaces: str = ""


def _coding(system: str, code: str) -> dict[str, Any]:
    return {"coding": [{"system": system, "code": code}]}


def _moment(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("A moment of the RIA-R needs its offset.")
    return value.replace(microsecond=0).isoformat()


def composition(dose: Dose) -> dict[str, Any]:
    resource: dict[str, Any] = {
        "resourceType": "Composition",
        "meta": {"profile": [COMPOSITION_PROFILE]},
        "status": "final",
        "type": _coding(DOCUMENT_TYPE, "RIA"),
        "subject": {"identifier": {"system": INDIVIDUAL, "value": dose.patient}},
        "date": _moment(dose.timestamp),
        "author": [{"identifier": {"system": ESTABLISHMENT, "value": dose.cnes}}],
        "title": TITLE,
        "section": [{"entry": [{"reference": IMMUNIZATION_URL}]}],
    }
    if dose.replaces:
        resource["relatesTo"] = [{"code": "replaces", "targetReference": {"reference": f"Composition/{dose.replaces}"}}]
    return resource


def immunization(dose: Dose) -> dict[str, Any]:
    extensions: list[dict[str, Any]] = [
        {"url": GROUP_EXTENSION, "valueCodeableConcept": _coding(GROUP, dose.group)},
        {"url": MATERNAL_EXTENSION, "valueCodeableConcept": _coding(MATERNAL, dose.maternal)},
    ]
    if dose.leprosy_contact is not None:
        extensions.append({"url": LEPROSY_EXTENSION, "valueBoolean": dose.leprosy_contact})
    resource: dict[str, Any] = {
        "resourceType": "Immunization",
        "meta": {"profile": [IMMUNIZATION_PROFILE]},
        "extension": extensions,
        "status": "completed",
        "vaccineCode": _coding(IMMUNOBIOLOGICAL, dose.vaccine_code),
        "patient": {"identifier": {"system": INDIVIDUAL, "value": dose.patient}},
        "occurrenceDateTime": _moment(dose.applied_at),
        "manufacturer": {"identifier": {"system": MANUFACTURER, "value": dose.manufacturer_code}},
        "lotNumber": dose.lot,
    }
    if dose.expiry is not None:
        resource["expirationDate"] = dose.expiry.isoformat()
    resource.update(
        {
            "site": _coding(SITE, dose.site),
            "route": _coding(ROUTE, dose.route),
            "performer": [{"actor": {"reference": f"Practitioner/{dose.professional_cns}"}}],
            "protocolApplied": [
                {
                    "extension": [
                        {"url": STRATEGY_EXTENSION, "valueCodeableConcept": _coding(STRATEGY, dose.strategy)}
                    ],
                    # The dose goes as its BRDose code, as a string (``doseNumberString``).
                    "doseNumberString": dose.dose,
                }
            ],
        }
    )
    return resource


def bundle(dose: Dose) -> dict[str, Any]:
    """The ``Bundle`` (``document``) of one dose: the Composition first, then the Immunization."""
    return {
        "resourceType": "Bundle",
        "identifier": {"system": requester_system(dose.requester_id), "value": dose.identifier},
        "type": "document",
        "timestamp": _moment(dose.timestamp),
        "entry": [
            {"fullUrl": COMPOSITION_URL, "resource": composition(dose)},
            {"fullUrl": IMMUNIZATION_URL, "resource": immunization(dose)},
        ],
    }
