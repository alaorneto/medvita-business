"""The RNDS's HTTP client, against the core's ``outbound_double``: the CI never calls the RNDS."""

from __future__ import annotations

import logging

import pytest

from skeleton.service_api import Unavailable
from skeleton.testing.outbound import outbound_double

from .. import backends, codes
from ..backends import rnds
from ..backends.rnds import HttpBackend
from .scenario import IDENTITY, TOKEN

AUTH = rnds.AUTH["homologation"] + rnds.TOKEN_PATH
BUNDLE = rnds.HOMOLOGATION_SERVICES + rnds.BUNDLE_PATH
CNS = "898001160660060"
DOCUMENT = {"resourceType": "Bundle", "type": "document"}


@pytest.fixture
def ready(clinic):
    clinic.activate("med_signature")
    clinic.activate("med_interop")
    return clinic


def _send(client: HttpBackend, token: str = TOKEN) -> backends.Answer:
    return client.send(environment="homologation", uf="SP", token=token, professional_cns=CNS, bundle=DOCUMENT)


def test_the_token_comes_with_the_a1_and_the_bundle_goes_with_it(ready):
    with outbound_double() as double, ready.as_system():
        double.respond("GET", AUTH, status=200, json={"access_token": TOKEN, "expires_in": 1800})
        double.respond("POST", BUNDLE, status=201, json={}, headers={"Location": f"{BUNDLE}/1-2-3-abc"})
        client = HttpBackend()
        token = client.token(environment="homologation", identity=IDENTITY)
        answer = _send(client, token)
    assert token == TOKEN
    assert answer == backends.Answer(backends.SENT, rnds_id="1-2-3-abc")
    asked, sent = double.requests
    assert asked.method == "GET"
    assert asked.client_certificate is True
    assert sent.client_certificate is False
    assert sent.headers["X-Authorization-Server"] == f"Bearer {TOKEN}"
    assert sent.headers["Authorization"] == CNS
    assert sent.headers["Content-Type"] == "application/json"
    assert sent.json() == DOCUMENT
    assert all(TOKEN not in request.url for request in double.requests)


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (
            422,
            {"issue": [{"diagnostics": "EHR-ERR924 - O documento deve estar finalizado. CPF 11144477735"}]},
            "EHR-ERR924",
        ),
        (
            400,
            {"issue": [{"diagnostics": "Resource Practitioner/898001160660060 is not known"}]},
            "practitioner_unknown",
        ),
        (403, {"issue": [{"diagnostics": "texto livre"}]}, "http_403"),
        (400, "não é JSON", "http_400"),
    ],
)
def test_a_refusal_keeps_the_code_only(ready, status, body, expected):
    with outbound_double() as double, ready.as_system():
        if isinstance(body, str):
            double.respond("POST", BUNDLE, status=status, body=body)
        else:
            double.respond("POST", BUNDLE, status=status, json=body)
        answer = _send(HttpBackend())
    assert answer == backends.Answer(backends.REFUSED, code=expected)


def test_a_document_already_there_and_an_expired_token(ready):
    with outbound_double() as double, ready.as_system():
        double.respond("POST", BUNDLE, status=422, json={"issue": [{"diagnostics": "EHR-ERR866 - já existe"}]})
        double.respond("POST", BUNDLE, status=401, json={"issue": [{"diagnostics": "EHR-ERR882 - expirou"}]})
        client = HttpBackend()
        assert _send(client).status == backends.DUPLICATE
        assert _send(client) == backends.Answer(backends.UNAUTHORIZED, code="EHR-ERR882")


def test_a_5xx_or_the_network_is_tried_again(ready):
    with outbound_double() as double, ready.as_system():
        double.respond("POST", BUNDLE, status=503, json={})
        double.fail("POST", BUNDLE)
        double.respond("GET", AUTH, status=502, json={})
        client = HttpBackend()
        for call in (
            lambda: _send(client),
            lambda: _send(client),
            lambda: client.token(environment="homologation", identity=IDENTITY),
        ):
            with pytest.raises(Unavailable):
                call()


def test_a_token_refused_stops_with_the_status(ready):
    with outbound_double() as double, ready.as_system():
        double.respond("GET", AUTH, status=403, json={"error": "certificate"})
        with pytest.raises(backends.TokenRefused) as error:
            HttpBackend().token(environment="homologation", identity=IDENTITY)
    assert error.value.code == "token_http_403"


def test_the_production_goes_to_the_host_of_the_uf(ready):
    """Every UF's host is declared in the manifest, and the call goes to the one of the establishment."""
    for uf in codes.UFS:
        host = rnds.services("production", uf)
        assert host == f"https://{uf.lower()}-ehr-services.saude.gov.br"
        with outbound_double() as double, ready.as_system():
            double.respond("POST", host + rnds.BUNDLE_PATH, status=201, headers={"Location": f"{host}/Bundle/doc-1"})
            answer = HttpBackend().send(
                environment="production", uf=uf, token=TOKEN, professional_cns=CNS, bundle=DOCUMENT
            )
        assert (answer.status, answer.rnds_id) == (backends.SENT, "doc-1")
    with pytest.raises(ValueError):
        rnds.services("production", "")


class _Collect(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage() + repr(record.args) + repr(getattr(record, "__dict__", {})))


def test_the_token_never_reaches_a_url_or_a_log(ready):
    collect = _Collect()
    root = logging.getLogger()
    level = root.level
    root.addHandler(collect)
    root.setLevel(logging.DEBUG)
    try:
        with outbound_double() as double, ready.as_system():
            double.respond("GET", AUTH, status=200, json={"access_token": TOKEN})
            double.respond("POST", BUNDLE, status=422, json={"issue": [{"diagnostics": "EHR-ERR924 - x"}]})
            client = HttpBackend()
            _send(client, client.token(environment="homologation", identity=IDENTITY))
    finally:
        root.removeHandler(collect)
        root.setLevel(level)
    assert all(TOKEN not in request.url for request in double.requests)
    assert all(TOKEN not in line and CNS not in line for line in collect.lines)


def test_codes_read_only_the_code():
    assert rnds.code({"issue": [{"diagnostics": "  EHR-ERR906 profissional"}]}, 422) == "EHR-ERR906"
    assert rnds.code({"issue": [{"diagnostics": "sem código EHR-ERR906"}]}, 422) == "http_422"
    assert rnds.code(None, 500) == "http_500"
    assert rnds.document_id((("location", "https://x/Bundle/abc-1"),)) == "abc-1"
    assert rnds.document_id((("content-location", "https://x/Bundle/a b"),)) == ""
    assert rnds.document_id(()) == ""
