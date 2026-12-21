"""The client of the national issuer (#13), against the core's ``outbound_double``: the CI never calls it.

The A1 goes as the client certificate of the call (alaorneto/skeleton#1450); the XML goes in the
JSON compressed and in base64; the issuer's codes come back, never its text.
"""

from __future__ import annotations

import base64
import gzip
import json

import pytest
from cryptography.hazmat.primitives import serialization

from skeleton.service_api import Unavailable

pytest.importorskip("skeleton.service_api.outbound", reason="the core's outbound service")
from skeleton.service_api import outbound  # noqa: E402

if not hasattr(outbound, "ClientCertificate"):  # A core before 0.36: no client certificate yet.
    pytest.skip("the core has no client certificate (alaorneto/skeleton#1450)", allow_module_level=True)

from skeleton.testing.outbound import outbound_double  # noqa: E402

from .. import backends, dps  # noqa: E402
from ..backends.national import BASES, NationalBackend, codes  # noqa: E402
from .scenario import CERTIFICATE, KEY, access_key, nfse_xml  # noqa: E402

BASE = BASES["restricted"]
KEY_PEM = KEY.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
).decode()


class Identity:
    certificate_chain_pem = CERTIFICATE
    private_key_pem = KEY_PEM


DPS_ID = "DPS355030821122233300018100001000000000000001"


@pytest.fixture
def ready(clinic):
    clinic.activate("med_signature")
    clinic.activate("med_nfse")
    return clinic


def packed(document: str) -> str:
    return base64.b64encode(gzip.compress(document.encode())).decode()


def test_the_dps_goes_compressed_with_the_a1_and_the_nfse_comes_back(ready):
    key = access_key(1)
    with outbound_double() as double, ready.as_system():
        double.respond("POST", f"{BASE}/nfse", status=201, json={"nfseXmlGZipB64": packed(nfse_xml(key, 1))})
        answer = NationalBackend().submit(environment="restricted", identity=Identity(), signed_dps="<DPS/>")
    assert answer.status == backends.ISSUED and dps.read_nfse(answer.nfse_xml).access_key == key
    (request,) = double.requests
    assert request.client_certificate
    sent = request.json()
    assert gzip.decompress(base64.b64decode(sent["dpsXmlGZipB64"])).decode() == "<DPS/>"
    assert "PRIVATE" not in json.dumps(sent)


@pytest.mark.parametrize(
    ("status", "body", "expected", "found"),
    [
        (400, {"erros": [{"Codigo": "E0014", "Descricao": "DPS já enviada"}]}, backends.DUPLICATE, ("E0014",)),
        (400, {"erros": [{"Codigo": "E0039", "Descricao": "Município"}]}, backends.REJECTED, ("E0039",)),
        (422, {"mensagem": "sem código"}, backends.REJECTED, ("http_422",)),
    ],
)
def test_a_rejection_keeps_the_issuers_codes_only(ready, status, body, expected, found):
    with outbound_double() as double, ready.as_system():
        double.respond("POST", f"{BASE}/nfse", status=status, json=body)
        answer = NationalBackend().submit(environment="restricted", identity=Identity(), signed_dps="<DPS/>")
    assert (answer.status, answer.codes) == (expected, found)


def test_a_failure_of_the_issuer_is_tried_again(ready):
    with outbound_double() as double, ready.as_system():
        double.respond("POST", f"{BASE}/nfse", status=503, json={})
        with pytest.raises(Unavailable):
            NationalBackend().submit(environment="restricted", identity=Identity(), signed_dps="<DPS/>")
        double.fail("POST", f"{BASE}/nfse")
        with pytest.raises(Unavailable):
            NationalBackend().submit(environment="restricted", identity=Identity(), signed_dps="<DPS/>")


def test_a_dps_already_sent_is_found_by_its_id_and_fetched(ready):
    key = access_key(5)
    with outbound_double() as double, ready.as_system():
        double.respond("GET", f"{BASE}/dps/{DPS_ID}", status=200, json={"chaveAcesso": key})
        double.respond("GET", f"{BASE}/nfse/{key}", status=200, json={"nfseXmlGZipB64": packed(nfse_xml(key, 5))})
        issuer = NationalBackend()
        found = issuer.find_dps(environment="restricted", identity=Identity(), dps_id=DPS_ID)
        document = issuer.fetch(environment="restricted", identity=Identity(), access_key=found)
        assert issuer.find_dps(environment="restricted", identity=Identity(), dps_id="../nfse") == ""
    assert found == key and dps.read_nfse(document).number == "5"
    assert len(double.requests) == 2


def test_the_cancellation_is_registered_as_an_event(ready):
    key = access_key(9)
    with outbound_double() as double, ready.as_system():
        double.respond("POST", f"{BASE}/nfse/{key}/eventos", status=201, json={})
        double.respond("POST", f"{BASE}/nfse/{key}/eventos", status=400, json={"erros": [{"Codigo": "E0840"}]})
        issuer = NationalBackend()
        first = issuer.register_event(
            environment="restricted", identity=Identity(), access_key=key, signed_event="<e/>"
        )
        second = issuer.register_event(
            environment="restricted", identity=Identity(), access_key=key, signed_event="<e/>"
        )
    assert first.status == backends.REGISTERED
    assert (second.status, second.codes) == (backends.REJECTED, ("E0840",))
    assert "pedidoRegistroEventoXmlGZipB64" in double.requests[0].json()


def test_codes_ignore_anything_but_the_code():
    assert codes({"erros": [{"Codigo": "E0014"}, {"Codigo": "<script>"}, {"Codigo": "E0014"}]}, 400) == ("E0014",)
    assert codes(None, 400) == ("http_400",)
