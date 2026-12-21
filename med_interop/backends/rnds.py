"""The RNDS's API, by the core's ``OutboundService``: the token with mutual TLS, then the ``Bundle``.

``GET {auth}/api/token`` presents the clinic's A1 as the client certificate (alaorneto/skeleton#1450)
and answers ``{"access_token": ...}``, valid for 30 minutes. ``POST {services}/api/fhir/r4/Bundle``
sends one RIA-R with ``X-Authorization-Server: Bearer <token>`` and ``Authorization: <CNS do
profissional>``; the id of the document is the last segment of ``Location`` (or
``content-location``). A refusal is an ``OperationOutcome`` whose ``issue[].diagnostics`` starts
with the code (``EHR-ERR924``): only the code is read, never the text, which may echo a CPF or a CNS.
A 5xx, a cut body or a network failure raises ``Unavailable`` and the job tries again.

The hosts are in ``runtime.outbound_hosts`` of the manifest. The production services are one host
per UF (``{uf}-ehr-services.saude.gov.br``), more than the core lets a manifest declare today: the
production waits for that (``docs/spec.md``).
"""

from __future__ import annotations

import base64
import json
import re
from typing import Any

from skeleton.service_api import Unavailable

from .base import DUPLICATE, DUPLICATE_CODE, REFUSED, SENT, UNAUTHORIZED, Answer, TokenRefused

AUTH = {
    "homologation": "https://ehr-auth-hmg.saude.gov.br",
    "production": "https://ehr-auth.saude.gov.br",
}
HOMOLOGATION_SERVICES = "https://ehr-services.hmg.saude.gov.br"
TOKEN_PATH = "/api/token"  # noqa: S105 - the path of the token, not a secret
BUNDLE_PATH = "/api/fhir/r4/Bundle"
MAX_RESPONSE = 256 * 1024
_CODE = re.compile(r"\s*(EHR-ERR[0-9]{3,4})\b")
_ID = re.compile(r"[A-Za-z0-9.\-]{1,64}")
_TOKEN = re.compile(r"[A-Za-z0-9._~+/=\-]{1,8192}")
_UF = re.compile(r"[A-Z]{2}")


def services(environment: str, uf: str) -> str:
    """The base of the services: one host in the homologation, the UF's in the production."""
    if environment == "homologation":
        return HOMOLOGATION_SERVICES
    if not _UF.fullmatch(uf or ""):
        raise ValueError("The production services need the UF.")
    return f"https://{uf.lower()}-ehr-services.saude.gov.br"


def _call(
    method: str, url: str, *, headers: tuple[tuple[str, str], ...], body: Any = None, identity: Any = None
) -> Any:
    """One call to the RNDS; ``Unavailable`` for a 5xx, a cut body or the network."""
    from skeleton.service_api.outbound import ClientCertificate, OutboundService

    certificate = None
    if identity is not None:
        certificate = ClientCertificate(identity.certificate_chain_pem, identity.private_key_pem)
    response = OutboundService().request(
        actor=None,
        method=method,
        url=url,
        headers=headers,
        body=json.dumps(body) if body is not None else None,
        max_response_bytes=MAX_RESPONSE,
        client_certificate=certificate,
    )
    if response.status >= 500 or response.truncated:
        raise Unavailable()
    return response


def _json(response: Any) -> Any:
    try:
        return json.loads(base64.b64decode(response.body_base64 or b"") or b"null")
    except ValueError:
        return None


def code(answer: Any, status: int) -> str:
    """The RNDS's code of a refusal (the first ``EHR-ERRxxx`` of the issues), or a code of the app.

    A professional the RNDS does not know comes without a code, as "Resource Practitioner/... is not
    known": it is ``practitioner_unknown``. Anything else is ``http_<status>``. The text is never kept.
    """
    issues = answer.get("issue") if isinstance(answer, dict) else None
    unknown = False
    for issue in issues if isinstance(issues, list) else ():
        diagnostics = issue.get("diagnostics") if isinstance(issue, dict) else None
        if not isinstance(diagnostics, str):
            continue
        found = _CODE.match(diagnostics)
        if found:
            return found.group(1)
        unknown = unknown or ("Practitioner/" in diagnostics and "is not known" in diagnostics)
    return "practitioner_unknown" if unknown else f"http_{status}"


def document_id(headers: Any) -> str:
    """The document's id: the last segment of ``Location`` or ``content-location``; empty without one."""
    found = dict(headers or ())
    for name in ("location", "content-location"):
        value = found.get(name)
        if isinstance(value, str) and value.strip():
            segment = value.strip().split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1]
            if _ID.fullmatch(segment):
                return segment
    return ""


class HttpBackend:
    def token(self, *, environment: str, identity: Any) -> str:
        response = _call(
            "GET", AUTH[environment] + TOKEN_PATH, headers=(("Accept", "application/json"),), identity=identity
        )
        if response.status != 200:
            raise TokenRefused(f"token_http_{response.status}")
        answer = _json(response)
        value = answer.get("access_token") if isinstance(answer, dict) else None
        if not isinstance(value, str) or not _TOKEN.fullmatch(value):
            raise Unavailable()
        return value

    def send(self, *, environment: str, uf: str, token: str, professional_cns: str, bundle: dict[str, Any]) -> Answer:
        response = _call(
            "POST",
            services(environment, uf) + BUNDLE_PATH,
            headers=(
                ("Accept", "application/json"),
                ("Content-Type", "application/json"),
                ("X-Authorization-Server", f"Bearer {token}"),
                ("Authorization", professional_cns),
            ),
            body=bundle,
        )
        if response.status in (200, 201):
            return Answer(SENT, rnds_id=document_id(response.headers))
        if response.status == 401:
            return Answer(UNAUTHORIZED, code=code(_json(response), 401))
        found = code(_json(response), response.status)
        if found == DUPLICATE_CODE:
            return Answer(DUPLICATE, code=found)
        return Answer(REFUSED, code=found)
