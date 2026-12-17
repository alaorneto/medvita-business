"""Reading ICP-Brasil certificates and the clinic's A1 (#95, #167): pure functions, no database."""

from __future__ import annotations

import base64
import hashlib
from datetime import UTC, datetime

import pytest

from .. import certificates
from ..certificates import CertificateError
from . import pki

NOW = datetime.now(UTC)
DIGEST = hashlib.sha256(b"documento").digest()


def test_the_identification_comes_from_the_icp_brasil_other_names():
    _, person = pki.physician()
    _, company = pki.company()
    assert certificates.identification(person) == (pki.CPF, "")
    assert certificates.identification(company) == ("", pki.CNPJ)


def test_an_e_cnpj_opens_with_its_chain_and_its_key_signs():
    key, certificate = pki.company()
    opened = certificates.open_a1(pki.pfx(key, certificate), pki.PFX_PASSWORD, now=NOW)
    assert opened.facts.cnpj == pki.CNPJ and not opened.facts.cpf
    assert opened.facts.fingerprint == certificate.fingerprint(certificate.signature_hash_algorithm).hex()
    assert len(certificates.split_pem(opened.chain_pem)) == 2
    assert opened.private_key_pem.startswith("-----BEGIN PRIVATE KEY-----")
    signature = certificates.sign_raw(opened.private_key_pem, DIGEST)
    assert certificates.verify_raw(opened.facts.certificate_pem, DIGEST, signature)
    assert not certificates.verify_raw(opened.facts.certificate_pem, hashlib.sha256(b"outro").digest(), signature)


@pytest.mark.parametrize(
    ("make", "password", "code"),
    [
        (lambda: b"not a pkcs12", pki.PFX_PASSWORD, "invalid_file"),
        (lambda: pki.pfx(*pki.company()), "senha-errada", "wrong_password"),
        (lambda: pki.pfx(*pki.physician()), pki.PFX_PASSWORD, "not_company"),
        (
            lambda: pki.pfx(*pki.issue(common="VENCIDO", cnpj=pki.CNPJ, days=-1, starts=-30)),
            pki.PFX_PASSWORD,
            "expired",
        ),
        (
            lambda: pki.pfx(*pki.issue(common="FUTURO", cnpj=pki.CNPJ, starts=2, days=30)),
            pki.PFX_PASSWORD,
            "not_yet_valid",
        ),
        (lambda: pki.pfx(*pki.ec_company()), pki.PFX_PASSWORD, "not_rsa"),
    ],
)
def test_the_vault_refuses_a_file_it_cannot_use(make, password, code):
    with pytest.raises(CertificateError) as error:
        certificates.open_a1(make(), password, now=NOW)
    assert error.value.code == code
    assert password not in str(error.value)


def test_a_chain_whose_links_do_not_sign_each_other_is_refused():
    # An impostor signs with the intermediate's name but its own key; the real intermediate goes in the chain.
    impostor = (pki._key(), pki.intermediate()[1])
    key, certificate = pki.issue(common="CLINICA", cnpj=pki.CNPJ, issuer=impostor)
    with pytest.raises(CertificateError) as error:
        certificates.open_a1(pki.pfx(key, certificate), pki.PFX_PASSWORD, now=NOW)
    assert error.value.code == "broken_chain"


def test_a_certificate_comes_from_pem_or_base64_der():
    _, certificate = pki.physician()
    der = base64.b64encode(certificate.public_bytes(certificates.serialization.Encoding.DER)).decode("ascii")
    assert certificates.load_pem(der) == certificates.load_pem(pki.pem(certificate))
    with pytest.raises(CertificateError):
        certificates.load_pem("nada")


def test_the_holder_name_keeps_no_cpf():
    _, person = pki.physician()
    assert certificates.facts(person).subject_name == "ANA MEDICA"
    _, company = pki.company()
    assert certificates.facts(company).subject_name == "CLINICA TESTE LTDA:11222333000181"
