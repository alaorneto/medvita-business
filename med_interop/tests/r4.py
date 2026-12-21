"""A small structural check of the FHIR R4 (4.0.1) resources the export uses, for the tests.

It checks what the base specification makes mandatory (cardinality 1..), the required value sets
of the coded elements used, the invariants touched (``ait-1``, ``obs-3``, the narrative's XHTML) and
the Bundle's ``fullUrl``s. It is not the official validator: that check is pending (``docs/spec.md``).
"""

from __future__ import annotations

import re
from typing import Any

ID = re.compile(r"[A-Za-z0-9\-.]{1,64}")
URN = re.compile(r"urn:uuid:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
DATE = re.compile(r"[0-9]{4}(-[0-9]{2}(-[0-9]{2})?)?")
DATETIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?(Z|[+-][0-9]{2}:[0-9]{2}))?")
INSTANT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?(Z|[+-][0-9]{2}:[0-9]{2})")

REQUIRED = {
    "Patient": (),
    "Practitioner": (),
    "Encounter": ("status", "class"),
    "Condition": ("subject",),
    "AllergyIntolerance": ("patient",),
    "MedicationStatement": ("status", "medicationCodeableConcept", "subject"),
    "Observation": ("status", "code"),
    "DocumentReference": ("status", "content"),
    "Immunization": ("status", "vaccineCode", "patient", "occurrenceDateTime"),
}
CODES = {
    ("Patient", "gender"): {"male", "female", "other", "unknown"},
    ("Encounter", "status"): {
        "planned", "arrived", "triaged", "in-progress", "onleave", "finished", "cancelled", "entered-in-error", "unknown",
    },
    ("MedicationStatement", "status"): {
        "active", "completed", "entered-in-error", "intended", "stopped", "on-hold", "unknown", "not-taken",
    },
    ("Observation", "status"): {
        "registered", "preliminary", "final", "amended", "corrected", "cancelled", "entered-in-error", "unknown",
    },
    ("DocumentReference", "status"): {"current", "superseded", "entered-in-error"},
    ("DocumentReference", "docStatus"): {"preliminary", "final", "amended", "entered-in-error"},
    ("Immunization", "status"): {"completed", "entered-in-error", "not-done"},
    ("AllergyIntolerance", "criticality"): {"low", "high", "unable-to-assess"},
}  # fmt: skip
CONCEPTS = {
    ("AllergyIntolerance", "clinicalStatus"): {"active", "inactive", "resolved"},
    ("AllergyIntolerance", "verificationStatus"): {"unconfirmed", "confirmed", "refuted", "entered-in-error"},
    ("Condition", "clinicalStatus"): {"active", "recurrence", "relapse", "inactive", "remission", "resolved"},
    ("Condition", "verificationStatus"): {
        "unconfirmed", "provisional", "differential", "confirmed", "refuted", "entered-in-error",
    },
}  # fmt: skip
ALLERGY_CATEGORIES = {"food", "medication", "environment", "biologic"}
REACTION_SEVERITY = {"mild", "moderate", "severe"}
INTERPRETATION = {"L", "N", "H", "LL", "HH", "A", "AA"}


def _empty(value: Any) -> bool:
    if value in ("", [], {}, None):
        return True
    if isinstance(value, dict):
        return any(_empty(item) for item in value.values())
    if isinstance(value, list):
        return any(_empty(item) for item in value)
    return False


def resource(item: dict[str, Any]) -> list[str]:
    """The problems of one resource, as messages; empty when it passes."""
    kind = item.get("resourceType")
    problems = []
    if kind not in REQUIRED:
        return [f"unexpected resource {kind}"]
    if not ID.fullmatch(str(item.get("id", ""))):
        problems.append(f"{kind}: bad id")
    if _empty(item):
        problems.append(f"{kind}: an empty element")
    for name in REQUIRED[kind]:
        if name not in item:
            problems.append(f"{kind}: missing {name}")
    for (owner, name), allowed in CODES.items():
        if owner == kind and name in item and item[name] not in allowed:
            problems.append(f"{kind}.{name} {item[name]!r}")
    for (owner, name), allowed in CONCEPTS.items():
        if owner == kind and name in item:
            codes = {coding.get("code") for coding in item[name].get("coding", ())}
            if not codes or not codes <= allowed:
                problems.append(f"{kind}.{name} {codes!r}")
    if kind == "Encounter":
        if not {"system", "code"} <= set(item["class"]):
            problems.append("Encounter.class is a Coding")
        div = item.get("text", {}).get("div", "")
        if not div.startswith('<div xmlns="http://www.w3.org/1999/xhtml">') or item["text"].get("status") not in {
            "generated", "extensions", "additional", "empty",
        }:  # fmt: skip
            problems.append("Encounter.text is not a narrative")
        if not INSTANT.fullmatch(item.get("period", {}).get("start", "")):
            problems.append("Encounter.period.start")
    if kind == "AllergyIntolerance":
        verification = {coding["code"] for coding in item.get("verificationStatus", {}).get("coding", ())}
        if "entered-in-error" not in verification and "clinicalStatus" not in item:
            problems.append("ait-1")
        if not set(item.get("category", ())) <= ALLERGY_CATEGORIES:
            problems.append("AllergyIntolerance.category")
        for reaction in item.get("reaction", ()):
            if not reaction.get("manifestation"):
                problems.append("AllergyIntolerance.reaction.manifestation")
            if "severity" in reaction and reaction["severity"] not in REACTION_SEVERITY:
                problems.append("AllergyIntolerance.reaction.severity")
    if kind == "Observation":
        for reference in item.get("referenceRange", ()):
            if not ({"low", "high", "text"} & set(reference)):
                problems.append("obs-3")
        for concept in item.get("interpretation", ()):
            if {coding["code"] for coding in concept["coding"]} - INTERPRETATION:
                problems.append("Observation.interpretation")
        if "effectiveDateTime" in item and not DATETIME.fullmatch(item["effectiveDateTime"]):
            problems.append("Observation.effectiveDateTime")
        values = [name for name in item if name.startswith("value")]
        if len(values) > 1:
            problems.append("Observation.value[x] twice")
    if kind == "DocumentReference":
        for content in item["content"]:
            if "attachment" not in content:
                problems.append("DocumentReference.content.attachment")
    if kind == "Immunization":
        for protocol in item.get("protocolApplied", ()):
            if not any(name.startswith("doseNumber") for name in protocol):
                problems.append("Immunization.protocolApplied.doseNumber[x]")
    if kind == "Patient" and "birthDate" in item and not DATE.fullmatch(item["birthDate"]):
        problems.append("Patient.birthDate")
    return problems


def check(bundle: dict[str, Any]) -> list[str]:
    """The problems of the Bundle and of every resource in it; empty when it passes."""
    problems = []
    if bundle.get("resourceType") != "Bundle" or bundle.get("type") != "collection":
        problems.append("not a collection Bundle")
    if not INSTANT.fullmatch(bundle.get("timestamp", "")):
        problems.append("Bundle.timestamp")
    urls = [entry.get("fullUrl", "") for entry in bundle.get("entry", ())]
    if len(urls) != len(set(urls)) or not all(URN.fullmatch(url) for url in urls):
        problems.append("Bundle.entry.fullUrl")
    for entry in bundle.get("entry", ()):
        found = entry["resource"]
        if entry["fullUrl"] != f"urn:uuid:{found.get('id')}":
            problems.append("fullUrl and id differ")
        problems.extend(resource(found))
    return problems
