"""The chart of a patient as a FHIR R4 (4.0.1) ``Bundle`` of type ``collection``: a pure function (#41).

The base resources only, with no Brazilian profile claimed: Patient, Practitioner, Encounter (the
signed ones, with their sections as the narrative), Condition (the ICD-10 codes of the "Hipóteses
diagnósticas"), AllergyIntolerance, MedicationStatement, Observation (the confirmed lab results,
with the LOINC code when the marker has one), DocumentReference (the issued documents, with their
text) and Immunization (the doses of this app). Every resource has the ``sysid`` of its row as its
``id`` and the ``fullUrl`` ``urn:uuid:<sysid>``; every reference inside the Bundle is that URN, so it
resolves without a server. Nothing here reads the database: the service API gathers what the actor
may read and hands it in (``ChartRecord``).

Why ``collection`` and not ``document`` (``docs/adr.md``, ADR 2): a ``document`` is one attested
composition, with a ``Composition`` first that the clinic would be signing as a whole; the export is a
copy of what the chart holds, gathered at a moment, and each encounter and document keeps its own
seal in the Prontuário.
"""

from __future__ import annotations

import base64
import html
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID, uuid5

from . import ria

FHIR_VERSION = "4.0.1"
ICD10 = "http://hl7.org/fhir/sid/icd-10"
LOINC = "http://loinc.org"
ACT_CODE = "http://terminology.hl7.org/CodeSystem/v3-ActCode"
OBSERVATION_CATEGORY = "http://terminology.hl7.org/CodeSystem/observation-category"
INTERPRETATION = "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation"
CONDITION_CATEGORY = "http://terminology.hl7.org/CodeSystem/condition-category"
CONDITION_VERIFICATION = "http://terminology.hl7.org/CodeSystem/condition-ver-status"
ALLERGY_CLINICAL = "http://terminology.hl7.org/CodeSystem/allergyintolerance-clinical"
ALLERGY_VERIFICATION = "http://terminology.hl7.org/CodeSystem/allergyintolerance-verification"
XHTML = "http://www.w3.org/1999/xhtml"
# The section of the Prontuário whose structured data carries the ICD-10 diagnoses.
ASSESSMENT = "med_records.assessment"

GENDER = {"female": "female", "male": "male", "intersex": "other", "unknown": "unknown"}
ALLERGY_CATEGORY = {"drug": "medication", "food": "food", "environment": "environment"}
CRITICALITY = {"severe": "high", "moderate": "low", "mild": "low", "unknown": "unable-to-assess"}
REACTION_SEVERITY = {"mild": "mild", "moderate": "moderate", "severe": "severe"}
MEDICATION_STATUS = {"active": "active", "suspended": "on-hold", "ended": "completed"}
FLAG = {"low": "L", "normal": "N", "high": "H"}
# Doses whose RIA-R a correction replaced are left out: the correction is the dose.
DOSE_LEFT_OUT = frozenset({"replaced"})


@dataclass(frozen=True, slots=True)
class Practitioner:
    """Who signed, issued or applied: the name and the council line, never a document of the person."""

    sysid: UUID
    name: str
    council: str = ""


@dataclass(frozen=True, slots=True)
class ChartRecord:
    """What the actor reads of one chart, gathered by the service API from the services of Medvita Core.

    ``patient`` is ``PatientInfo`` (``None`` when the registry is not readable: the Patient then carries
    only its id); ``encounters`` are ``EncounterInfo`` of signed encounters; ``documents`` are pairs of
    an issued ``DocumentHeader`` and its text; ``lab_sets`` are confirmed ``LabResultSetInfo`` no
    correction replaced; ``loinc`` maps a marker's ``ref`` to its LOINC code; ``doses`` are this app's
    rows (``VaccineRecord``, with the RNDS codes); ``professionals`` are who applied the doses, by the Agenda's ``sysid``.
    """

    export_id: UUID
    chart_id: UUID
    patient_id: UUID
    exported_at: datetime
    patient: Any = None
    encounters: tuple[Any, ...] = ()
    allergies: tuple[Any, ...] = ()
    medications: tuple[Any, ...] = ()
    documents: tuple[tuple[Any, str], ...] = ()
    lab_sets: tuple[Any, ...] = ()
    loinc: Mapping[str, str] = field(default_factory=dict)
    doses: tuple[Any, ...] = ()
    professionals: Mapping[UUID, Practitioner] = field(default_factory=dict)
    section_labels: Mapping[str, str] = field(default_factory=dict)
    kind_labels: Mapping[str, str] = field(default_factory=dict)


def urn(sysid: UUID | str) -> str:
    return f"urn:uuid:{sysid}"


def _ref(sysid: UUID | str) -> dict[str, str]:
    return {"reference": urn(sysid)}


def _instant(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("A moment of the export needs its offset.")
    return value.replace(microsecond=0).isoformat()


def _date(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _coding(system: str, code: str, display: str = "") -> dict[str, str]:
    coding = {"system": system, "code": code}
    if display:
        coding["display"] = display
    return coding


def _concept(system: str, code: str, display: str = "") -> dict[str, Any]:
    return {"coding": [_coding(system, code, display)]}


def number(value: str) -> int | float | None:
    """A canonical decimal of the Prontuário as a JSON number (FHIR's ``decimal``), ``None`` if not one."""
    try:
        parsed = Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not parsed.is_finite():
        return None
    return int(parsed) if parsed == parsed.to_integral_value() and "." not in value else float(parsed)


def _clean(resource: dict[str, Any]) -> dict[str, Any]:
    """Drop the empty elements: FHIR refuses empty strings, lists and objects."""
    return {key: value for key, value in resource.items() if value not in (None, "", [], {})}


# ------------------------------------------------------------------------------------ resources


def patient(record: ChartRecord) -> dict[str, Any]:
    info = record.patient
    resource: dict[str, Any] = {"resourceType": "Patient", "id": str(record.patient_id)}
    if info is None:
        return resource
    identifiers = []
    if info.cpf:
        identifiers.append({"type": {"text": "CPF"}, "system": ria.INDIVIDUAL, "value": info.cpf})
    if info.national_health_card:
        identifiers.append({"type": {"text": "CNS"}, "system": ria.INDIVIDUAL, "value": info.national_health_card})
    names = [{"use": "official", "text": info.full_name}] if info.full_name else []
    if info.social_name:
        names.append({"use": "usual", "text": info.social_name})
    telecom = [
        {"system": system, "value": value}
        for system, value in (("phone", info.phone), ("phone", info.phone_secondary), ("email", info.email))
        if value
    ]
    line = [part for part in (info.street, info.number, info.complement, info.district) if part]
    address = _clean(
        {
            "line": line,
            "city": info.city,
            "state": info.state,
            "postalCode": info.postal_code,
            "country": "BR" if line or info.city else "",
        }
    )
    resource.update(
        _clean(
            {
                "identifier": identifiers,
                "active": info.status == "active",
                "name": names,
                "telecom": telecom,
                "gender": GENDER.get(info.sex, ""),
                "birthDate": _date(info.birth_date),
                "deceasedDateTime": _date(info.deceased_on),
                "address": [address] if address else [],
            }
        )
    )
    return resource


def practitioner(person: Practitioner) -> dict[str, Any]:
    return _clean(
        {
            "resourceType": "Practitioner",
            "id": str(person.sysid),
            "identifier": [{"type": {"text": "Conselho profissional"}, "value": person.council}]
            if person.council
            else [],
            "name": [{"text": person.name}] if person.name else [],
        }
    )


def _narrative(title: str, sections: Iterable[tuple[str, str]]) -> dict[str, str]:
    parts = [f"<h3>{html.escape(title)}</h3>"] if title else []
    for label, text in sections:
        parts.append(f"<h4>{html.escape(label)}</h4>")
        parts.extend(f"<p>{html.escape(line)}</p>" for line in text.splitlines() if line.strip())
    if not parts:
        parts = ["<p>-</p>"]
    return {"status": "generated", "div": f'<div xmlns="{XHTML}">{"".join(parts)}</div>'}


def _section_text(section: Any) -> str:
    """The text of a section and its structured fields, as a person reads them; the ICD-10 lines included."""
    lines = [section.text] if section.text else []
    try:
        data = json.loads(section.data_json or "{}")
    except ValueError:
        data = {}
    for name, value in data.items() if isinstance(data, dict) else ():
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict) and item.get("code"):
                    lines.append(f"{item.get('code')} {item.get('description', '')}".strip())
        elif value not in (None, "", [], {}):
            lines.append(f"{name}: {value}")
    return "\n".join(lines)


def encounter(record: ChartRecord, info: Any, encounter_ids: frozenset[UUID] = frozenset()) -> dict[str, Any]:
    header = info.header
    kind = record.kind_labels.get(header.kind, header.kind)
    sections = [
        (record.section_labels.get(item.section_type, item.section_type), _section_text(item)) for item in info.sections
    ]
    return _clean(
        {
            "resourceType": "Encounter",
            "id": str(header.sysid),
            "text": _narrative(f"{kind} {header.code}".strip(), sections),
            "identifier": [{"value": header.code}] if header.code else [],
            "status": "finished",
            "class": _coding(ACT_CODE, "VR", "virtual")
            if header.kind == "remote_contact"
            else _coding(ACT_CODE, "AMB", "ambulatory"),
            "type": [{"text": kind}],
            "subject": _ref(record.patient_id),
            "participant": [{"individual": _ref(header.author_id)}],
            "period": {"start": _instant(header.occurred_at)},
            # An addendum is part of the encounter it amends.
            "partOf": _ref(header.amends_id) if header.amends_id and header.amends_id in encounter_ids else None,
        }
    )


def conditions(record: ChartRecord, info: Any) -> list[dict[str, Any]]:
    """One Condition per ICD-10 code of the encounter's "Hipóteses diagnósticas" (provisional, of the encounter)."""
    header = info.header
    found = []
    for section in info.sections:
        if section.section_type != ASSESSMENT:
            continue
        try:
            data = json.loads(section.data_json or "{}")
        except ValueError:
            continue
        for position, item in enumerate(data.get("diagnoses") or () if isinstance(data, dict) else ()):
            code = str(item.get("code") or "") if isinstance(item, dict) else ""
            if not code:
                continue
            found.append(
                _clean(
                    {
                        "resourceType": "Condition",
                        # A stable UUID per line of the section: the ``fullUrl`` is a ``urn:uuid``.
                        "id": str(uuid5(section.sysid, str(position))),
                        "verificationStatus": _concept(CONDITION_VERIFICATION, "provisional"),
                        "category": [_concept(CONDITION_CATEGORY, "encounter-diagnosis")],
                        "code": {
                            "coding": [_coding(ICD10, code, str(item.get("description") or ""))],
                            "text": str(item.get("description") or code),
                        },
                        "subject": _ref(record.patient_id),
                        "encounter": _ref(header.sysid),
                        "recordedDate": _instant(header.signed_at or header.occurred_at),
                        "recorder": _ref(header.author_id),
                    }
                )
            )
    return found


def allergy(record: ChartRecord, info: Any) -> dict[str, Any]:
    refuted = info.status == "refuted"
    clinical = {"active": "active", "resolved": "resolved"}.get(info.status, "inactive")
    reaction = []
    if info.reaction:
        reaction = [
            _clean(
                {
                    "manifestation": [{"text": info.reaction}],
                    "severity": REACTION_SEVERITY.get(info.severity, ""),
                }
            )
        ]
    category = ALLERGY_CATEGORY.get(info.category)
    return _clean(
        {
            "resourceType": "AllergyIntolerance",
            "id": str(info.sysid),
            "clinicalStatus": _concept(ALLERGY_CLINICAL, clinical),
            "verificationStatus": _concept(ALLERGY_VERIFICATION, "refuted" if refuted else "confirmed"),
            "category": [category] if category else [],
            "criticality": CRITICALITY.get(info.severity, ""),
            "code": {"text": info.substance},
            "patient": _ref(record.patient_id),
            "recordedDate": _date(info.noted_on),
            "reaction": reaction,
        }
    )


def medication(record: ChartRecord, info: Any) -> dict[str, Any]:
    dosage = " · ".join(part for part in (info.dose, info.route, info.frequency) if part)
    return _clean(
        {
            "resourceType": "MedicationStatement",
            "id": str(info.sysid),
            "status": MEDICATION_STATUS.get(info.status, "unknown"),
            "medicationCodeableConcept": {"text": info.name},
            "subject": _ref(record.patient_id),
            "effectivePeriod": _clean({"start": _date(info.started_on), "end": _date(info.ended_on)}),
            "dosage": [{"text": dosage}] if dosage else [],
            "note": [{"text": info.note}] if info.note else [],
        }
    )


def _quantity(value: str, unit: str) -> dict[str, Any] | None:
    found = number(value) if value else None
    if found is None:
        return None
    return _clean({"value": found, "unit": unit})


def observation(record: ChartRecord, result_set: Any, result: Any) -> dict[str, Any]:
    header = result_set.header
    code: dict[str, Any] = {"text": result.marker_name}
    loinc = record.loinc.get(result.marker_ref, "")
    if loinc:
        code = {"coding": [_coding(LOINC, loinc, result.marker_name)], "text": result.marker_name}
    quantity = _quantity(result.value, result.unit)
    value: dict[str, Any] = {}
    if quantity is not None:
        value["valueQuantity"] = quantity
    elif result.value_text:
        value["valueString"] = result.value_text
    reference = _clean(
        {
            "low": _quantity(result.range_low, result.unit),
            "high": _quantity(result.range_high, result.unit),
            "text": result.range_label,
        }
    )
    flag = FLAG.get(result.flag)
    return _clean(
        {
            "resourceType": "Observation",
            "id": str(result.sysid),
            "identifier": [{"value": f"{header.code}/{result.marker_code}"}] if header.code else [],
            # A set that corrects a confirmed one amends its results.
            "status": "amended" if header.supersedes_id else "final",
            "category": [_concept(OBSERVATION_CATEGORY, "laboratory", "Laboratory")],
            "code": code,
            "subject": _ref(record.patient_id),
            "effectiveDateTime": _date(header.collected_on),
            "issued": _instant(header.confirmed_at) if header.confirmed_at else None,
            "performer": [_ref(header.author_id)],
            **value,
            "note": [{"text": result.value_text}] if quantity is not None and result.value_text else [],
            "interpretation": [_concept(INTERPRETATION, flag)] if flag else [],
            "referenceRange": [reference] if reference else [],
        }
    )


def document(
    record: ChartRecord,
    header: Any,
    body: str,
    encounter_ids: frozenset[UUID] = frozenset(),
    document_ids: frozenset[UUID] = frozenset(),
) -> dict[str, Any]:
    kind = record.kind_labels.get(header.kind) or header.title or header.kind
    attachment = {
        "contentType": "text/plain; charset=utf-8",
        "language": "pt-BR",
        "data": base64.b64encode(body.encode()).decode(),
        "title": header.title or kind,
    }
    if header.issued_at:
        attachment["creation"] = _instant(header.issued_at)
    return _clean(
        {
            "resourceType": "DocumentReference",
            "id": str(header.sysid),
            "identifier": [{"value": header.code}] if header.code else [],
            "status": "superseded" if header.replaced_by_code else "current",
            "docStatus": "final",
            "type": {"text": kind},
            "subject": _ref(record.patient_id),
            "date": _instant(header.issued_at) if header.issued_at else None,
            "author": [_ref(header.author_id)],
            "description": header.title,
            "relatesTo": [{"code": "replaces", "target": _ref(header.replaces_id)}]
            if header.replaces_id and header.replaces_id in document_ids
            else [],
            "content": [{"attachment": attachment}],
            "context": {"encounter": [_ref(header.encounter_id)]}
            if header.encounter_id and header.encounter_id in encounter_ids
            else None,
        }
    )


def immunization(record: ChartRecord, dose: Any) -> dict[str, Any]:
    return _clean(
        {
            "resourceType": "Immunization",
            "id": str(dose.sysid),
            "status": "completed",
            "vaccineCode": {
                "coding": [_coding(ria.IMMUNOBIOLOGICAL, dose.vaccine_code)] if dose.vaccine_code else [],
                "text": dose.vaccine_name,
            },
            "patient": _ref(record.patient_id),
            "occurrenceDateTime": _instant(dose.applied_at),
            "lotNumber": dose.lot,
            "expirationDate": _date(dose.expiry),
            "site": _concept(ria.SITE, dose.site) if dose.site else None,
            "route": _concept(ria.ROUTE, dose.route) if dose.route else None,
            "performer": [{"actor": _ref(dose.professional_id)}]
            if dose.professional_id in record.professionals
            else [],
            "protocolApplied": [{"doseNumberString": dose.dose}] if dose.dose else [],
        }
    )


# ------------------------------------------------------------------------------------ bundle


def practitioners(record: ChartRecord) -> dict[UUID, Practitioner]:
    """Who the resources cite: the authors of the encounters, documents and results, and who applied the doses."""
    found: dict[UUID, Practitioner] = {}
    for info in record.encounters:
        header = info.header
        found.setdefault(header.author_id, Practitioner(header.author_id, header.author_name, header.author_council))
    for header, _body in record.documents:
        found.setdefault(header.author_id, Practitioner(header.author_id, header.author_name, header.author_council))
    for result_set in record.lab_sets:
        author = result_set.header.author_id
        found.setdefault(author, Practitioner(author, ""))
    for dose in record.doses:
        person = record.professionals.get(dose.professional_id)
        if person is not None:
            found.setdefault(person.sysid, person)
    return found


def bundle(record: ChartRecord) -> dict[str, Any]:
    """The ``collection`` Bundle of the chart: the Patient first, then who is cited, then the clinical resources."""
    resources: list[dict[str, Any]] = [patient(record)]
    resources.extend(practitioner(person) for person in practitioners(record).values())
    encounter_ids = frozenset(info.header.sysid for info in record.encounters)
    for info in record.encounters:
        resources.append(encounter(record, info, encounter_ids))
        resources.extend(conditions(record, info))
    resources.extend(allergy(record, info) for info in record.allergies)
    resources.extend(medication(record, info) for info in record.medications)
    for result_set in record.lab_sets:
        resources.extend(observation(record, result_set, result) for result in result_set.results)
    document_ids = frozenset(header.sysid for header, _body in record.documents)
    resources.extend(document(record, header, body, encounter_ids, document_ids) for header, body in record.documents)
    resources.extend(immunization(record, dose) for dose in record.doses if dose.status not in DOSE_LEFT_OUT)
    return {
        "resourceType": "Bundle",
        "id": str(record.export_id),
        "meta": {"lastUpdated": _instant(record.exported_at)},
        "identifier": {"system": "urn:ietf:rfc:3986", "value": urn(record.export_id)},
        "type": "collection",
        "timestamp": _instant(record.exported_at),
        "entry": [{"fullUrl": urn(resource["id"]), "resource": resource} for resource in resources],
    }


def references(value: Any) -> Iterable[str]:
    """Every ``reference`` inside a resource, for the tests and the service's own check."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "reference" and isinstance(item, str):
                yield item
            else:
                yield from references(item)
    elif isinstance(value, list):
        for item in value:
            yield from references(item)
