"""A laboratory's side of the inbound interface (#42), for the tests: the Bundle and the signed call."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from typing import Any

from ..fhir import chart, ria

PDF = b"%PDF-1.4\n% laudo de teste\n1 0 obj << >> endobj\ntrailer << >>\n%%EOF\n"
CPF = "11144477735"


def observation(loinc: str = "1558-6", value: Any = 99, unit: str = "mg/dL", **values: Any) -> dict[str, Any]:
    found = {
        "resourceType": "Observation",
        "id": uuid.uuid4().hex,
        "status": "final",
        "code": {
            "coding": [{"system": chart.LOINC, "code": loinc, "display": "Glicose"}] if loinc else [],
            "text": "Glicose",
        },
    }
    if value is not None:
        found["valueQuantity"] = {"value": value, "unit": unit}
    found.update(values)
    return found


def bundle(
    *,
    cpf: str = CPF,
    birth_date: str = "1990-05-01",
    order: str | None = None,
    observations: tuple[dict[str, Any], ...] | None = None,
    collected: str = "2026-12-01",
    pdf: bytes | None = PDF,
    status: str = "final",
) -> dict[str, Any]:
    items = list(observations if observations is not None else (observation(),))
    report: dict[str, Any] = {
        "resourceType": "DiagnosticReport",
        "id": uuid.uuid4().hex,
        "status": status,
        "code": {"text": "Bioquímica"},
        "effectiveDateTime": f"{collected}T08:00:00-03:00",
        "issued": f"{collected}T15:00:00-03:00",
        "result": [{"reference": f"urn:uuid:{item['id']}"} for item in items],
    }
    if pdf is not None:
        report["presentedForm"] = [{"contentType": "application/pdf", "data": base64.b64encode(pdf).decode()}]
    patient = {
        "resourceType": "Patient",
        "id": uuid.uuid4().hex,
        "identifier": [{"system": ria.INDIVIDUAL, "type": {"text": "CPF"}, "value": cpf}],
        "name": [{"text": "Maria Paciente"}],
        "birthDate": birth_date,
    }
    entries = [patient, report, *items]
    if order is not None:
        entries.append({"resourceType": "ServiceRequest", "id": uuid.uuid4().hex, "identifier": [{"value": order}]})
    return {
        "resourceType": "Bundle",
        "type": "collection",
        "entry": [{"fullUrl": f"urn:uuid:{item['id']}", "resource": item} for item in entries],
    }


def body(found: dict[str, Any]) -> bytes:
    return json.dumps(found).encode()


def headers(raw: bytes, *, source: str, secret: str, event: str | None = None, at: int | None = None) -> dict[str, str]:
    """The headers of a signed call: HMAC-SHA256 of ``"<timestamp>.<body>"`` with the source's secret."""
    stamp = str(int(time.time()) if at is None else at)
    signature = hmac.new(secret.encode(), stamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    return {
        "X-Medvita-Source": source,
        "X-Medvita-Timestamp": stamp,
        "X-Medvita-Event": event or uuid.uuid4().hex,
        "X-Medvita-Signature": f"sha256={signature}",
    }
