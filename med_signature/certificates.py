"""Reading ICP-Brasil certificates and signing with the clinic's A1, by ``cryptography`` (#167).

Pure functions, without the database: the service decides who may call them. Nothing here logs,
and no error carries the password, the key or the certificate: a failure is a code of ``ERRORS``.

ICP-Brasil puts the holder's identification in ``otherName`` entries of the subject alternative
name (DOC-ICP-04): ``2.16.76.1.3.1`` is the data of a natural person (birth date, then the CPF),
``2.16.76.1.3.3`` the CNPJ of a legal entity. The vault reads them to tell an e-CNPJ from a
personal certificate and to compare the holder with what the PSC says; it never keeps them.
"""

from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import Prehashed
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

PERSON_DATA_OID = x509.ObjectIdentifier("2.16.76.1.3.1")
COMPANY_CNPJ_OID = x509.ObjectIdentifier("2.16.76.1.3.3")
SHA256_OID = "2.16.840.1.101.3.4.2.1"
MAX_PFX_BYTES = 64 * 1024
MAX_CHAIN = 10

# Why a certificate is refused, as codes: the service turns each into the text of the screen.
ERRORS = frozenset(
    {
        "invalid_file",
        "wrong_password",
        "no_private_key",
        "not_rsa",
        "key_mismatch",
        "not_company",
        "expired",
        "not_yet_valid",
        "broken_chain",
        "invalid_certificate",
    }
)


class CertificateError(Exception):
    """A certificate the vault refuses; ``code`` is one of ``ERRORS``, the only thing the message says."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class CertificateFacts:
    """The public facts of a certificate: what the vault copies to its row and shows on the screen."""

    subject_name: str
    issuer_name: str
    serial_number: str
    fingerprint: str
    not_before: datetime
    not_after: datetime
    certificate_pem: str
    cpf: str
    cnpj: str


@dataclass(frozen=True, slots=True)
class OpenedA1:
    """An e-CNPJ opened from its PKCS#12: the facts, the chain and the key as PKCS#8 PEM (a secret)."""

    facts: CertificateFacts
    chain_pem: str
    private_key_pem: str


# ICP-Brasil writes the holder's CPF after the name in the common name of an e-CPF ("NOME:CPF").
_CPF_SUFFIX = re.compile(r":\d{11}$")


def _name(name: x509.Name) -> str:
    """The common name, without the CPF of an e-CPF: the vault never keeps it."""
    common = name.get_attributes_for_oid(NameOID.COMMON_NAME)
    text = str(common[0].value) if common else name.rfc4514_string()
    return _CPF_SUFFIX.sub("", text.strip())[:200]


def _der_text(value: bytes) -> str:
    """The text of a DER string (OCTET STRING, PrintableString, UTF8String or IA5String), or ""."""
    if len(value) < 2 or value[0] not in (0x04, 0x0C, 0x13, 0x16):
        return ""
    length, start = value[1], 2
    if length & 0x80:
        count = length & 0x7F
        if not 1 <= count <= 2 or len(value) < 2 + count:
            return ""
        length, start = int.from_bytes(value[2 : 2 + count], "big"), 2 + count
    content = value[start : start + length]
    if len(content) != length:
        return ""
    return content.decode("latin-1")


def _other_names(certificate: x509.Certificate) -> dict[x509.ObjectIdentifier, str]:
    try:
        extension = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName)
    except x509.ExtensionNotFound:
        return {}
    return {item.type_id: _der_text(item.value) for item in extension.value.get_values_for_type(x509.OtherName)}


def identification(certificate: x509.Certificate) -> tuple[str, str]:
    """The ``(cpf, cnpj)`` an ICP-Brasil certificate declares; "" for what it does not."""
    names = _other_names(certificate)
    person = names.get(PERSON_DATA_OID, "")
    cpf = person[8:19] if len(person) >= 19 and person[8:19].isdigit() else ""
    company = names.get(COMPANY_CNPJ_OID, "")
    cnpj = company[:14] if len(company) >= 14 and company[:14].isdigit() else ""
    return cpf, cnpj


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def facts(certificate: x509.Certificate) -> CertificateFacts:
    cpf, cnpj = identification(certificate)
    return CertificateFacts(
        subject_name=_name(certificate.subject),
        issuer_name=_name(certificate.issuer),
        serial_number=format(certificate.serial_number, "x")[:80],
        fingerprint=certificate.fingerprint(hashes.SHA256()).hex(),
        not_before=_aware(certificate.not_valid_before_utc),
        not_after=_aware(certificate.not_valid_after_utc),
        certificate_pem=certificate.public_bytes(serialization.Encoding.PEM).decode("ascii"),
        cpf=cpf,
        cnpj=cnpj,
    )


def load_pem(text: str) -> x509.Certificate:
    """One certificate from PEM (or Base64 DER, as some PSCs send it); ``invalid_certificate`` otherwise."""
    if not isinstance(text, str) or not text.strip() or len(text) > 64 * 1024:
        raise CertificateError("invalid_certificate")
    try:
        if "-----BEGIN" in text:
            return x509.load_pem_x509_certificate(text.encode("ascii"))
        return x509.load_der_x509_certificate(base64.b64decode(text, validate=True))
    except (ValueError, TypeError):
        raise CertificateError("invalid_certificate") from None


def check_validity(certificate: x509.Certificate, *, now: datetime) -> None:
    if _aware(certificate.not_valid_after_utc) <= now:
        raise CertificateError("expired")
    if _aware(certificate.not_valid_before_utc) > now:
        raise CertificateError("not_yet_valid")


def check_chain(
    certificate: x509.Certificate, chain: list[x509.Certificate], *, now: datetime
) -> list[x509.Certificate]:
    """The chain from ``certificate`` up, each one signed by the next and valid now.

    The PKCS#12 brings the intermediate certificates of the ICP-Brasil authority; each link is
    checked by signature (``verify_directly_issued_by``) and by validity. The trust in the root is
    the Validar's (``docs/adr.md``), not the vault's: the chain is what goes into the PAdES.
    """
    ordered = [certificate]
    remaining = list(chain)
    while remaining and len(ordered) <= MAX_CHAIN:
        current = ordered[-1]
        if current.issuer == current.subject:
            break
        issuer = next((item for item in remaining if item.subject == current.issuer), None)
        if issuer is None:
            break
        try:
            current.verify_directly_issued_by(issuer)
        except (ValueError, TypeError, InvalidSignature):
            raise CertificateError("broken_chain") from None
        check_validity(issuer, now=now)
        ordered.append(issuer)
        remaining.remove(issuer)
    return ordered


def open_a1(data: bytes, password: str, *, now: datetime) -> OpenedA1:
    """Open the clinic's ``.pfx``: an RSA e-CNPJ, valid now, with its chain; the key as PKCS#8.

    Refused: a file that is not a PKCS#12 (``invalid_file``), a wrong password, no key, a key that
    is not RSA or does not match, a certificate of a person (``not_company``), expired or not yet
    valid, and a chain whose links do not sign each other. The bytes and the password are not kept.
    """
    # A PKCS#12 is a DER SEQUENCE; cryptography says the same thing for a wrong password and for a
    # damaged file, so anything else is told apart before the password is tried.
    if not isinstance(data, bytes) or not data.startswith(b"\x30") or len(data) > MAX_PFX_BYTES:
        raise CertificateError("invalid_file")
    try:
        key, certificate, extra = pkcs12.load_key_and_certificates(data, password.encode("utf-8") or None)
    except (ValueError, TypeError):
        raise CertificateError("wrong_password") from None
    if key is None or certificate is None:
        raise CertificateError("no_private_key")
    if not isinstance(key, rsa.RSAPrivateKey):
        raise CertificateError("not_rsa")
    if key.public_key().public_numbers() != certificate.public_key().public_numbers():
        raise CertificateError("key_mismatch")
    found = facts(certificate)
    if not found.cnpj or found.cpf:
        raise CertificateError("not_company")
    check_validity(certificate, now=now)
    chain = check_chain(certificate, list(extra or ()), now=now)[1:]
    private_key_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode("ascii")
    return OpenedA1(
        facts=found,
        chain_pem="".join(item.public_bytes(serialization.Encoding.PEM).decode("ascii") for item in chain),
        private_key_pem=private_key_pem,
    )


def split_pem(text: str) -> tuple[str, ...]:
    """The PEM blocks of a bundle, in order."""
    marker = "-----END CERTIFICATE-----"
    return tuple(block.strip() + "\n" + marker + "\n" for block in text.split(marker) if block.strip())


# The digests an A1 signs (#9): SHA-256, and SHA-1 for the XMLDSig RSA-SHA1 of the national NFS-e.
HASHES = {"sha256": hashes.SHA256, "sha1": hashes.SHA1}


def sign_raw(private_key_pem: str, digest: bytes, algorithm: str = "sha256") -> str:
    """The RAW signature (Base64) of a digest by the A1's RSA key: PKCS#1 v1.5, as the PSCs do."""
    key = serialization.load_pem_private_key(private_key_pem.encode("ascii"), password=None)
    if not isinstance(key, rsa.RSAPrivateKey):
        raise CertificateError("not_rsa")
    signature = key.sign(digest, padding.PKCS1v15(), Prehashed(HASHES[algorithm]()))
    return base64.b64encode(signature).decode("ascii")


def verify_raw(certificate_pem: str, digest: bytes, signature_b64: str, algorithm: str = "sha256") -> bool:
    """Whether ``signature_b64`` is the RAW RSA signature of ``digest`` by the certificate's key."""
    certificate = load_pem(certificate_pem)
    key = certificate.public_key()
    if not isinstance(key, rsa.RSAPublicKey):
        return False
    try:
        key.verify(base64.b64decode(signature_b64), digest, padding.PKCS1v15(), Prehashed(HASHES[algorithm]()))
    except (InvalidSignature, ValueError):
        return False
    return True


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
