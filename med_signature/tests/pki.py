"""A test ICP: a root, an intermediate authority and the certificates the vault reads.

Every key and certificate here is made at import for the test run and signs nothing real. The
holder's identification goes where ICP-Brasil puts it (DOC-ICP-04): the ``otherName``
``2.16.76.1.3.1`` (birth date and CPF) or ``2.16.76.1.3.3`` (CNPJ) of the subject alternative name.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
from functools import cache

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

from ..certificates import COMPANY_CNPJ_OID, PERSON_DATA_OID

CPF = "12345678909"
OTHER_CPF = "98765432100"
CNPJ = "11222333000181"
PFX_PASSWORD = "senha-do-a1"  # noqa: S105 - the password of a test PKCS#12


def _key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _der(tag: int, text: str) -> bytes:
    data = text.encode("latin-1")
    return bytes((tag, len(data))) + data


def _name(common: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COUNTRY_NAME, "BR"), x509.NameAttribute(NameOID.COMMON_NAME, common)])


@cache
def root() -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    key = _key()
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(_name("AC Raiz de Teste"))
        .issuer_name(_name("AC Raiz de Teste"))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=30))
        .not_valid_after(now + timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    return key, certificate


@cache
def intermediate() -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    root_key, root_certificate = root()
    key = _key()
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(_name("AC Intermediária de Teste"))
        .issuer_name(root_certificate.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=30))
        .not_valid_after(now + timedelta(days=1825))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(root_key, hashes.SHA256())
    )
    return key, certificate


def issue(
    *,
    common: str,
    cpf: str = "",
    cnpj: str = "",
    key: object = None,
    days: int = 365,
    starts: int = -1,
    issuer: tuple[object, x509.Certificate] | None = None,
) -> tuple[object, x509.Certificate]:
    """A leaf certificate of the intermediate authority, with the CPF or the CNPJ ICP-Brasil declares."""
    issuer_key, issuer_certificate = issuer or intermediate()
    key = key or _key()
    now = datetime.now(UTC)
    names: list[x509.GeneralName] = []
    if cpf:
        names.append(x509.OtherName(PERSON_DATA_OID, _der(0x04, "01011980" + cpf + "0" * 30)))
    if cnpj:
        names.append(x509.OtherName(COMPANY_CNPJ_OID, _der(0x04, cnpj)))
    builder = (
        x509.CertificateBuilder()
        .subject_name(_name(common))
        .issuer_name(issuer_certificate.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now + timedelta(days=starts))
        .not_valid_after(now + timedelta(days=days))
    )
    if names:
        builder = builder.add_extension(x509.SubjectAlternativeName(names), critical=False)
    # The key usage of an ICP-Brasil end-entity certificate (DOC-ICP-04): the PAdES validator requires
    # non-repudiation of a signer's certificate.
    builder = builder.add_extension(
        x509.KeyUsage(
            digital_signature=True,
            content_commitment=True,
            key_encipherment=True,
            data_encipherment=False,
            key_agreement=False,
            key_cert_sign=False,
            crl_sign=False,
            encipher_only=False,
            decipher_only=False,
        ),
        critical=True,
    )
    return key, builder.sign(issuer_key, hashes.SHA256())


def pem(certificate: x509.Certificate) -> str:
    return certificate.public_bytes(serialization.Encoding.PEM).decode("ascii")


def pfx(
    key: object,
    certificate: x509.Certificate,
    *,
    password: str = PFX_PASSWORD,
    chain: tuple[x509.Certificate, ...] | None = None,
) -> bytes:
    """The PKCS#12 a clinic would send: the key, the certificate and the authority's chain."""
    extra = list(chain if chain is not None else (intermediate()[1], root()[1]))
    return pkcs12.serialize_key_and_certificates(
        b"a1", key, certificate, extra, serialization.BestAvailableEncryption(password.encode("utf-8"))
    )


def pfx_b64(*args: object, **kwargs: object) -> str:
    return base64.b64encode(pfx(*args, **kwargs)).decode("ascii")


@cache
def company() -> tuple[object, x509.Certificate]:
    return issue(common="CLINICA TESTE LTDA:11222333000181", cnpj=CNPJ)


@cache
def physician() -> tuple[object, x509.Certificate]:
    return issue(common="ANA MEDICA:12345678909", cpf=CPF)


def ec_company() -> tuple[object, x509.Certificate]:
    return issue(common="CLINICA EC", cnpj=CNPJ, key=ec.generate_private_key(ec.SECP256R1()))
