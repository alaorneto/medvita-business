"""A laboratory's result as the app receives it: a FHIR R4 ``Bundle``, read by a pure function (#42).

The Bundle carries one ``DiagnosticReport`` (final, amended or corrected) with its ``Observation``s
(LOINC codes), the ``Patient`` (the CPF as an identifier and the birth date), optionally the
``ServiceRequest`` whose identifier is the code of the clinic's lab order, and the report's PDF in
``DiagnosticReport.presentedForm``. Anything else in the Bundle is ignored. A Bundle this module
cannot read raises ``LabBundleError`` with a code, never with a value of the Bundle.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from .. import codes
from . import chart, ria

# The identifier systems accepted for the patient's CPF; an identifier whose type text is "CPF"
# is accepted with any system. The value is always checked as a CPF.
CPF_SYSTEMS = frozenset({ria.INDIVIDUAL, "http://rnds.saude.gov.br/fhir/r4/NamingSystem/cpf"})
FINAL = frozenset({"final", "amended", "corrected"})
MAX_RESULTS = 200
MAX_TEXT = 200
# What the Prontuário takes in ``set_lab_result``: a decimal with up to four places.
MAX_DECIMALS = 4
LIMIT = Decimal(10) ** 12
ORDER_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.\-/]{0,39}")
LOINC_CODE = re.compile(r"[0-9]{1,7}-[0-9]")
PDF_MAGIC = b"%PDF-"


class LabBundleError(ValueError):
    """The Bundle cannot be read; ``code`` says why, never with a value of the Bundle."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class LabValue:
    """One result: the LOINC code, the name the laboratory gave, the value (canonical decimal) or a text."""

    loinc: str
    name: str
    value: str
    unit: str
    value_text: str

    def as_json(self) -> dict[str, str]:
        return {
            "loinc": self.loinc,
            "name": self.name,
            "value": self.value,
            "unit": self.unit,
            "value_text": self.value_text,
        }


@dataclass(frozen=True, slots=True)
class LabReport:
    cpf: str
    birth_date: date
    patient_name: str
    order_code: str
    collected_on: date
    issued_at: datetime | None
    results: tuple[LabValue, ...]
    pdf: bytes | None


def _text(value: Any, limit: int = MAX_TEXT) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _date(value: Any) -> date | None:
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _moment(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        found = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return found if found.tzinfo is not None else None


def _decimal(value: Any) -> str:
    """A ``valueQuantity.value`` (read with ``parse_float=Decimal``) as the canonical text the Prontuário takes."""
    if isinstance(value, bool) or not isinstance(value, int | Decimal):
        raise LabBundleError("bad_value")
    try:
        found = Decimal(value)
    except InvalidOperation:
        raise LabBundleError("bad_value") from None
    if not found.is_finite():
        raise LabBundleError("bad_value")
    found = found.normalize()
    if -min(found.as_tuple().exponent, 0) > MAX_DECIMALS or abs(found) >= LIMIT:
        raise LabBundleError("bad_value")
    return format(found, "f") if found != found.to_integral_value() else str(int(found))


def _resources(bundle: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    entries = bundle.get("entry")
    if not isinstance(entries, list):
        raise LabBundleError("no_entries")
    found, by_url = [], {}
    for entry in entries:
        resource = entry.get("resource") if isinstance(entry, dict) else None
        if not isinstance(resource, dict) or not isinstance(resource.get("resourceType"), str):
            continue
        found.append(resource)
        if isinstance(entry.get("fullUrl"), str):
            by_url[entry["fullUrl"]] = resource
        if isinstance(resource.get("id"), str):
            by_url[f"{resource['resourceType']}/{resource['id']}"] = resource
    return found, by_url


def _only(resources: list[dict[str, Any]], kind: str, *, required: bool = True) -> dict[str, Any] | None:
    found = [item for item in resources if item["resourceType"] == kind]
    if len(found) > 1:
        raise LabBundleError(f"many_{kind.lower()}")
    if not found:
        if required:
            raise LabBundleError(f"no_{kind.lower()}")
        return None
    return found[0]


def _cpf(patient: dict[str, Any]) -> str:
    for identifier in patient.get("identifier") or ():
        if not isinstance(identifier, dict):
            continue
        typed = isinstance(identifier.get("type"), dict) and identifier["type"].get("text") == "CPF"
        if (identifier.get("system") in CPF_SYSTEMS or typed) and codes.is_cpf(identifier.get("value")):
            return codes.digits(identifier["value"])
    raise LabBundleError("no_cpf")


def _name(patient: dict[str, Any]) -> str:
    for name in patient.get("name") or ():
        if isinstance(name, dict):
            text = _text(name.get("text"), 160) or _text(
                " ".join([*(name.get("given") or ()), name.get("family") or ""]), 160
            )
            if text:
                return text
    return ""


def _order_code(request: dict[str, Any] | None) -> str:
    if request is None:
        return ""
    for identifier in request.get("identifier") or ():
        value = identifier.get("value") if isinstance(identifier, dict) else None
        if isinstance(value, str) and value.strip():
            if not ORDER_CODE.fullmatch(value.strip()):
                raise LabBundleError("bad_order_code")
            return value.strip()
    raise LabBundleError("no_order_code")


def _loinc(observation: dict[str, Any]) -> tuple[str, str]:
    concept = observation.get("code") if isinstance(observation.get("code"), dict) else {}
    name = _text(concept.get("text"), 120)
    for coding in concept.get("coding") or ():
        if isinstance(coding, dict) and coding.get("system") == chart.LOINC:
            code = coding.get("code")
            name = name or _text(coding.get("display"), 120)
            if isinstance(code, str) and LOINC_CODE.fullmatch(code):
                return code, name
            raise LabBundleError("bad_loinc")
    return "", name


def _value(observation: dict[str, Any]) -> tuple[str, str, str]:
    """``(value, unit, value_text)`` of an Observation: a quantity, a text or a coded text."""
    quantity = observation.get("valueQuantity")
    if isinstance(quantity, dict):
        unit = _text(quantity.get("unit") or quantity.get("code"), 20)
        return _decimal(quantity.get("value")), unit, ""
    if isinstance(observation.get("valueString"), str):
        return "", "", _text(observation["valueString"])
    concept = observation.get("valueCodeableConcept")
    if isinstance(concept, dict):
        text = _text(concept.get("text")) or next(
            (_text(coding.get("display")) for coding in concept.get("coding") or () if isinstance(coding, dict)), ""
        )
        if text:
            return "", "", text
    raise LabBundleError("no_value")


def _pdf(report: dict[str, Any]) -> bytes | None:
    for form in report.get("presentedForm") or ():
        if not isinstance(form, dict) or form.get("contentType") != "application/pdf":
            continue
        try:
            content = base64.b64decode(form.get("data") or "", validate=True)
        except (binascii.Error, ValueError):
            raise LabBundleError("bad_pdf") from None
        if not content.startswith(PDF_MAGIC):
            raise LabBundleError("bad_pdf")
        return content
    return None


def read(body: bytes) -> LabReport:
    """The laboratory's report in ``body`` (the JSON of a FHIR R4 Bundle), or ``LabBundleError``."""
    try:
        bundle = json.loads(body or b"null", parse_float=Decimal)
    except (ValueError, UnicodeDecodeError):
        raise LabBundleError("not_json") from None
    if not isinstance(bundle, dict) or bundle.get("resourceType") != "Bundle":
        raise LabBundleError("not_bundle")
    resources, by_url = _resources(bundle)
    patient = _only(resources, "Patient")
    report = _only(resources, "DiagnosticReport")
    if report.get("status") not in FINAL:
        raise LabBundleError("not_final")
    birth = _date(patient.get("birthDate"))
    if birth is None:
        raise LabBundleError("no_birth_date")
    collected = _date(report.get("effectiveDateTime")) or _date(
        (report.get("effectivePeriod") or {}).get("start") if isinstance(report.get("effectivePeriod"), dict) else None
    )
    if collected is None:
        raise LabBundleError("no_collection_date")
    references = [item.get("reference") for item in report.get("result") or () if isinstance(item, dict)]
    if references:
        observations = [by_url.get(reference) for reference in references]
        if any(item is None or item.get("resourceType") != "Observation" for item in observations):
            raise LabBundleError("unresolved_result")
    else:
        observations = [item for item in resources if item["resourceType"] == "Observation"]
    if not observations:
        raise LabBundleError("no_results")
    if len(observations) > MAX_RESULTS:
        raise LabBundleError("too_many_results")
    values = []
    for observation in observations:
        if observation.get("status") not in FINAL:
            raise LabBundleError("not_final")
        loinc, name = _loinc(observation)
        value, unit, text = _value(observation)
        values.append(LabValue(loinc, name, value, unit, text))
    return LabReport(
        cpf=_cpf(patient),
        birth_date=birth,
        patient_name=_name(patient),
        order_code=_order_code(_only(resources, "ServiceRequest", required=False)),
        collected_on=collected,
        issued_at=_moment(report.get("issued")),
        results=tuple(values),
        pdf=_pdf(report),
    )
