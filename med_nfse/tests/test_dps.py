"""The DPS and the cancellation request (#13, #14, #15): layout, canonical form and the XMLDSig RSA-SHA1.

The signature is checked as a verifier does it: the digest of the canonical ``infDPS`` is the
``DigestValue`` and the RSA-SHA1 over the canonical ``SignedInfo`` verifies with the certificate.
Where ``lxml`` is installed (it comes with the core), the canonical form is compared with lxml's
C14N 1.0 and the documents are validated against the official XSD v1.02 (``tests/fixtures``).
"""

from __future__ import annotations

import base64
import copy
import datetime as dt
import hashlib
import re
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import Prehashed
from cryptography.x509.oid import NameOID

from .. import dps

SP = ZoneInfo("America/Sao_Paulo")
XSD = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "nfse_xsd_v1.02"
CNPJ = "11222333000181"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _certificate() -> str:
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "CLINICA TESTE LTDA:11222333000181")])
    now = dt.datetime.now(dt.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(KEY.public_key())
        .serial_number(1)
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=30))
        .sign(KEY, hashes.SHA256())
    )
    return certificate.public_bytes(serialization.Encoding.PEM).decode()


CERTIFICATE = _certificate()


def sign(digest: str) -> str:
    """The A1 as ``SignatureService.sign_digests(algorithm="sha1")`` signs: PKCS#1 v1.5 over the SHA-1."""
    value = KEY.sign(bytes.fromhex(digest), padding.PKCS1v15(), Prehashed(hashes.SHA1()))  # noqa: S303 - RSA-SHA1 of the layout
    return base64.b64encode(value).decode()


def data(**changes) -> dps.DpsData:
    values = {
        "environment": "restricted",
        "issued_at": dt.datetime(2026, 12, 21, 10, 30, 5, 123, tzinfo=SP),
        "competence": dt.date(2026, 12, 20),
        "series": "1",
        "number": 42,
        "municipality": "3550308",
        "cnpj": CNPJ,
        "municipal_registration": "1234567",
        "simples": "1",
        "simples_regime": "",
        "special_regime": "0",
        "payer_document": "11144477735",
        "payer_name": "Maria & Filhos <Paciente>",
        "service_code": "040101",
        "municipal_service_code": "",
        "nbs": "123012200",
        "description": "Consulta   médica\x01 de rotina",
        "amount": 25050,
        "iss_rate": None,
        "simples_rate": None,
        "ibs_cst": "200",
        "ibs_class": "200029",
        "operation_code": "030101",
    }
    values.update(changes)
    return dps.DpsData(**values)


def section(document: str, name: str) -> str:
    return re.search(rf"<{name}[ >].*?</{name}>", document, re.DOTALL).group(0)


def test_the_id_joins_municipality_cnpj_series_and_number():
    assert dps.dps_id("3550308", CNPJ, "1", 42) == f"DPS35503082{CNPJ}00001000000000000042"
    assert len(dps.dps_id("3550308", CNPJ, "89999", 10**15 - 1)) == 45
    for args in (("355030", CNPJ, "1", 1), ("3550308", CNPJ, "90000", 1), ("3550308", CNPJ, "1", 0)):
        with pytest.raises(dps.DpsError):
            dps.dps_id(*args)


def test_the_ibscbs_group_follows_the_competence_and_the_regime():
    assert not dps.needs_ibscbs("1", dt.date(2026, 9, 30))
    assert dps.needs_ibscbs("1", dt.date(2026, 10, 1))
    assert not dps.needs_ibscbs("3", dt.date(2026, 12, 31)) and dps.needs_ibscbs("3", dt.date(2027, 1, 1))
    assert "<IBSCBS>" in dps.info_dps(data())[1]
    assert "<IBSCBS>" not in dps.info_dps(data(competence=dt.date(2026, 9, 30)))[1]
    company = dps.info_dps(data(payer_document="11222333000181"))[1]
    assert "<indFinal>0</indFinal>" in company and "<toma><CNPJ>11222333000181</CNPJ>" in company


def test_the_values_and_the_free_text_are_written_as_the_layout_asks():
    identifier, body = dps.info_dps(data(iss_rate=250))
    assert body.startswith(f'<infDPS xmlns="{dps.NFSE_NS}" Id="{identifier}"><tpAmb>2</tpAmb>')
    assert "<dhEmi>2026-12-21T10:30:05-03:00</dhEmi>" in body
    assert "<vServ>250.50</vServ>" in body and "<pAliq>2.50</pAliq>" in body
    assert "<xNome>Maria &amp; Filhos &lt;Paciente&gt;</xNome>" in body
    assert "<xDescServ>Consulta médica de rotina</xDescServ>" in body
    assert "<totTrib><indTotTrib>0</indTotTrib></totTrib>" in body
    simples = dps.info_dps(data(simples="3", simples_regime="1", simples_rate=600))[1]
    assert "<regApTribSN>1</regApTribSN>" in simples and "<pTotTribSN>6.00</pTotTribSN>" in simples
    with pytest.raises(dps.DpsError) as error:
        dps.info_dps(data(simples="3"))
    assert error.value.code == "simples_rate"
    assert "<toma>" not in dps.info_dps(data(payer_document=""))[1]
    assert dps.money(50) == "0.50" and dps.rate(5) == "0.05"


def test_the_signature_verifies_as_an_xmldsig_verifier_does():
    identifier, document = dps.signed_dps(data(), sign=sign, certificate_pem=CERTIFICATE)
    canonical = section(document, "infDPS").replace("<infDPS ", f'<infDPS xmlns="{dps.NFSE_NS}" ', 1)
    digest = re.search(r"<DigestValue>(.*?)</DigestValue>", document).group(1)
    assert digest == base64.b64encode(hashlib.sha1(canonical.encode()).digest()).decode()  # noqa: S324
    assert f'<Reference URI="#{identifier}">' in document
    info = section(document, "SignedInfo").replace("<SignedInfo>", f'<SignedInfo xmlns="{dps.DSIG_NS}">', 1)
    value = re.search(r"<SignatureValue>(.*?)</SignatureValue>", document).group(1)
    KEY.public_key().verify(base64.b64decode(value), info.encode(), padding.PKCS1v15(), hashes.SHA1())  # noqa: S303
    assert dps.certificate_body(CERTIFICATE) in document


REPLACED = "355030822" + CNPJ + "0" * 21 + "1" + "ABCD" + "7"


def test_the_replacement_carries_the_subst_group_after_the_place_of_issue():
    body = dps.info_dps(data(replaces_key=REPLACED, replace_reason="99", replace_text="Tomador  com o CPF errado"))[1]
    assert (
        f"<cLocEmi>3550308</cLocEmi><subst><chSubstda>{REPLACED}</chSubstda><cMotivo>99</cMotivo>"
        "<xMotivo>Tomador com o CPF errado</xMotivo></subst><prest>"
    ) in body
    assert "<xMotivo>" not in dps.info_dps(data(replaces_key=REPLACED, replace_reason="01"))[1]
    assert "<subst>" not in dps.info_dps(data())[1]
    for changes, code in (
        ({"replaces_key": "123", "replace_reason": "01"}, "replaces_key"),
        ({"replaces_key": REPLACED, "replace_reason": "06"}, "replace_reason"),
        ({"replaces_key": REPLACED, "replace_reason": "99"}, "replace_text"),
        ({"replaces_key": REPLACED, "replace_reason": "01", "replace_text": "curto"}, "replace_text"),
    ):
        with pytest.raises(dps.DpsError) as error:
            dps.info_dps(data(**changes))
        assert error.value.code == code


def _lxml():
    return pytest.importorskip("lxml.etree")


def test_the_canonical_form_is_lxml_c14n():
    etree = _lxml()
    _identifier, document = dps.signed_dps(data(), sign=sign, certificate_pem=CERTIFICATE)
    root = etree.fromstring(document.encode())
    ns = {"n": dps.NFSE_NS, "d": dps.DSIG_NS}
    # A copy, as a verifier detaches the signed element: libxml2 2.11 writes xmlns="" on the
    # grandchildren when it canonicalizes a subtree in place.
    info = copy.deepcopy(root.find("n:infDPS", ns))
    signed = copy.deepcopy(root.find("d:Signature/d:SignedInfo", ns))
    assert etree.tostring(info, method="c14n").decode() == dps.info_dps(data())[1]
    assert etree.tostring(signed, method="c14n").decode() == section(document, "SignedInfo").replace(
        "<SignedInfo>", f'<SignedInfo xmlns="{dps.DSIG_NS}">', 1
    )


@pytest.mark.parametrize("schema", ["DPS_v1.02.xsd", "pedRegEvento_v1.02.xsd"])
def test_the_documents_follow_the_official_schema(schema):
    etree = _lxml()
    if not XSD.exists():
        pytest.skip("the official schemas are in the repository's tests/fixtures")
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    validator = etree.XMLSchema(etree.parse(str(XSD / schema), parser))
    if schema.startswith("DPS"):
        documents = [
            dps.signed_dps(item, sign=sign, certificate_pem=CERTIFICATE)[1]
            for item in (
                data(),
                data(payer_document="", competence=dt.date(2026, 9, 1), iss_rate=200),
                data(simples="3", simples_regime="2", simples_rate=1550, payer_document="11222333000181"),
                data(replaces_key=REPLACED, replace_reason="99", replace_text="Tomador com o CPF de outra pessoa"),
                data(replaces_key=REPLACED, replace_reason="05", payer_document=""),
            )
        ]
    else:
        documents = [
            dps.signed_cancellation(
                environment="production",
                access_key="355030822" + CNPJ + "0" * 22 + "ABCD" + "7",
                cnpj=CNPJ,
                when=dt.datetime(2026, 12, 21, 11, 0, tzinfo=SP),
                reason="Pagamento estornado no caixa",
                sign=sign,
                certificate_pem=CERTIFICATE,
            )
        ]
    for document in documents:
        root = etree.fromstring(document.encode(), parser)
        assert validator.validate(root), validator.error_log


def test_the_cancellation_is_signed_over_its_request():
    key = "355030822" + CNPJ + "0" * 22 + "ABCD" + "7"
    document = dps.signed_cancellation(
        environment="restricted",
        access_key=key,
        cnpj=CNPJ,
        when=dt.datetime(2026, 12, 21, 11, 0, tzinfo=SP),
        reason="Pagamento estornado no caixa",
        sign=sign,
        certificate_pem=CERTIFICATE,
    )
    assert f'<infPedReg Id="PRE{key}101101">' in document
    assert "<xDesc>Cancelamento de NFS-e</xDesc><cMotivo>9</cMotivo>" in document
    with pytest.raises(dps.DpsError):
        dps.signed_cancellation(
            environment="restricted",
            access_key=key,
            cnpj=CNPJ,
            when=dt.datetime(2026, 12, 21, 11, 0, tzinfo=SP),
            reason="curto",
            sign=sign,
            certificate_pem=CERTIFICATE,
        )


def nfse_xml(key: str, number: str = "17") -> str:
    return (
        f'<NFSe xmlns="{dps.NFSE_NS}" versao="1.02"><infNFSe Id="NFS{key}"><xLocEmi>São Paulo</xLocEmi>'
        f"<nNFSe>{number}</nNFSe><dhProc>2026-12-21T10:31:00-03:00</dhProc>"
        f"<emit><CNPJ>{CNPJ}</CNPJ><xNome>CLINICA TESTE</xNome></emit></infNFSe></NFSe>"
    )


def test_the_issued_nfse_is_read_without_entities():
    key = "355030822" + CNPJ + "0" * 22 + "ABCD" + "7"
    found = dps.read_nfse(nfse_xml(key))
    assert (found.access_key, found.number) == (key, "17")
    assert dps.read_nfse("<!DOCTYPE x [<!ENTITY a 'b'>]>" + nfse_xml(key)) is None
    assert dps.read_nfse(nfse_xml("123")) is None
    assert dps.read_nfse("not xml") is None
    assert dps.unpack(dps.pack(nfse_xml(key))) == nfse_xml(key)
    assert dps.unpack("not base64!") == "" and dps.unpack(None) == ""
