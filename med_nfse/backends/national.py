"""The API of the national NFS-e issuer (Sefin Nacional), by the core's ``OutboundService`` with mutual TLS.

``POST /nfse`` sends one DPS and answers with the NFS-e; ``GET /dps/{id}`` gives the access key of
a DPS already accepted (an interrupted send, or ``E0014``); ``GET /nfse/{key}`` fetches an NFS-e;
``POST /nfse/{key}/eventos`` registers the cancellation. The body is JSON and the XML goes in it
compressed (GZip) and in base64. The client certificate is the clinic's A1, in memory only, and
goes to the core's ``client_certificate`` (alaorneto/skeleton#1450). The issuer's codes come back,
never its text; a 5xx or a network failure raises ``Unavailable`` and the job tries again.

The base path and the field names are confirmed on the restricted production with a test A1 (the
Swagger answers 403 without a client certificate): they are the constants below (ADR 1).
"""

from __future__ import annotations

import base64
import json
import re
from typing import Any
from urllib.parse import quote

from skeleton.service_api import Unavailable

from .. import dps
from .base import DUPLICATE, DUPLICATE_CODE, ISSUED, REGISTERED, REJECTED, EventResult, Submission

BASES = {
    "production": "https://sefin.nfse.gov.br/SefinNacional",
    "restricted": "https://sefin.producaorestrita.nfse.gov.br/SefinNacional",
}
DPS_FIELD = "dpsXmlGZipB64"
NFSE_FIELD = "nfseXmlGZipB64"
EVENT_FIELD = "pedidoRegistroEventoXmlGZipB64"
KEY_FIELD = "chaveAcesso"
MAX_RESPONSE = 1024 * 1024
_CODE = re.compile(r"^[A-Z][0-9]{3,4}$")
_KEY = re.compile(r"^[0-9]{9}[0-9A-Z]{14}[0-9]{22}[0-9A-Z]{4}[0-9]$")
_DPS_ID = re.compile(r"^DPS[0-9]{42}$")


def _call(method: str, environment: str, path: str, *, identity: Any, body: Any = None) -> tuple[int, Any]:
    """One call to the issuer with the A1 as client certificate; ``Unavailable`` for a 5xx or the network."""
    try:
        from skeleton.service_api.outbound import ClientCertificate, OutboundService
    except ImportError:  # A core without client certificates (before 0.36): nothing can be sent.
        raise Unavailable() from None

    headers = [("Accept", "application/json")]
    if body is not None:
        headers.append(("Content-Type", "application/json"))
    response = OutboundService().request(
        actor=None,
        method=method,
        url=BASES[environment] + path,
        headers=tuple(headers),
        body=json.dumps(body) if body is not None else None,
        max_response_bytes=MAX_RESPONSE,
        client_certificate=ClientCertificate(identity.certificate_chain_pem, identity.private_key_pem),
    )
    if response.status >= 500 or response.truncated:
        raise Unavailable()
    try:
        answer = json.loads(base64.b64decode(response.body_base64 or b"") or b"null")
    except ValueError:
        answer = None
    return response.status, answer


def codes(answer: Any, status: int) -> tuple[str, ...]:
    """The issuer's error codes in an answer (``erros[].Codigo``), or ``http_<status>`` without one."""
    found: list[str] = []
    if isinstance(answer, dict):
        for name in ("erros", "Erros", "erro", "Erro"):
            items = answer.get(name)
            items = items if isinstance(items, list) else [items] if isinstance(items, dict) else []
            for item in items:
                if isinstance(item, dict):
                    code = item.get("Codigo") or item.get("codigo")
                    if isinstance(code, str) and _CODE.match(code.strip()):
                        found.append(code.strip())
    return tuple(dict.fromkeys(found)) or (f"http_{status}",)


class NationalBackend:
    def submit(self, *, environment: str, identity: Any, signed_dps: str) -> Submission:
        status, answer = _call("POST", environment, "/nfse", identity=identity, body={DPS_FIELD: dps.pack(signed_dps)})
        if status in (200, 201) and isinstance(answer, dict):
            document = dps.unpack(answer.get(NFSE_FIELD))
            if dps.read_nfse(document) is not None:
                return Submission(ISSUED, document)
            raise Unavailable()  # Accepted but unreadable: the job recovers it by the DPS's Id.
        found = codes(answer, status)
        if DUPLICATE_CODE in found:
            return Submission(DUPLICATE, codes=found)
        return Submission(REJECTED, codes=found)

    def find_dps(self, *, environment: str, identity: Any, dps_id: str) -> str:
        if not _DPS_ID.match(dps_id):
            return ""
        status, answer = _call("GET", environment, f"/dps/{dps_id}", identity=identity)
        key = answer.get(KEY_FIELD) if status == 200 and isinstance(answer, dict) else None
        return key if isinstance(key, str) and _KEY.match(key) else ""

    def fetch(self, *, environment: str, identity: Any, access_key: str) -> str:
        if not _KEY.match(access_key):
            return ""
        status, answer = _call("GET", environment, f"/nfse/{quote(access_key)}", identity=identity)
        if status != 200 or not isinstance(answer, dict):
            return ""
        document = dps.unpack(answer.get(NFSE_FIELD))
        return document if dps.read_nfse(document) is not None else ""

    def register_event(self, *, environment: str, identity: Any, access_key: str, signed_event: str) -> EventResult:
        if not _KEY.match(access_key):
            return EventResult(REJECTED, ("access_key",))
        status, answer = _call(
            "POST",
            environment,
            f"/nfse/{quote(access_key)}/eventos",
            identity=identity,
            body={EVENT_FIELD: dps.pack(signed_event)},
        )
        if status in (200, 201):
            return EventResult(REGISTERED)
        return EventResult(REJECTED, codes(answer, status))
