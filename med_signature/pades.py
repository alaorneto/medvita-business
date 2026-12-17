"""The PAdES signature of a PDF, by the ICP-Brasil AD-RB policy (``docs/adr.md``, #96): no database here.

The signature is interrupted: ``prepare`` writes the signature dictionary as an incremental update
of the original and gives the SHA-256 of the signed attributes; the vault signs that digest
(``sign_digests``, at the PSC); ``finish`` puts the RAW signature in the CMS and the CMS in the PDF.
Both halves run pyHanko's coroutines in their own event loop, so the Django ORM is never called
inside one.

What the policy (``PA_PAdES_AD_RB_v1_3.der``, OID ``2.16.76.1.7.1.11.1.3``) requires, and pyHanko
does in PAdES mode or here:

- the signed attributes are only content-type, message-digest, signing-certificate-v2 and
  signature-policy-identifier, with the hash of the policy file; no ``signingTime``;
- the signature dictionary has ``/Filter /PBAD_PAdES`` and ``/SubFilter /PBAD.PAdES``
  (``br-ext-mandatedPdfSigDicEntries``, DOC-ICP-15.03 table A.18). pyHanko writes the
  ``/SubFilter`` and fixes ``/Filter`` at ``/Adobe.PPKLite``; ``prepare`` changes it between the
  preparation and the digest, through pyHanko's public steps, before any byte is written;
- the first signature certifies the document with DocMDP ``P=2`` (the ITI validator's guide):
  forms and further signatures may be added, nothing else.

The first signature can also print the verification (#98): a page appended after the last one, in
the same update, on which the signature itself is drawn with the QR code of the verification link,
the address, the code, the signer and the date. A later signature is invisible: under ``P=2`` no
page may be added.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from asn1crypto import algos, core
from asn1crypto import x509 as asn1_x509

POLICY_OID = "2.16.76.1.7.1.11.1.3"
POLICY_URI = "http://politicas.icpbrasil.gov.br/PA_PAdES_AD_RB_v1_3.der"
# The SHA-256 of the policy file, as the ITI's list of policies (LPA PAdES) publishes it.
POLICY_SHA256 = "23da544aef71f7a75dc85fa6e17a83875741e4baef41ec178258a5c86ace54dd"
FILTER = "/PBAD_PAdES"
# Room for the CMS in the PDF, as hexadecimal: the certificate, its chain and the RSA signature fit.
BYTES_RESERVED = 32 * 1024
FIELD_PREFIX = "Assinatura"
# The verification page (#98): the signature's box at the top, inside the margins, in points.
MARGIN = 56
BOX_HEIGHT = 200
STAMP_TEXT = (
    "Assinado digitalmente com certificado ICP-Brasil\n"
    "Assinatura PAdES, política AD-RB\n"
    "Por: %(signer)s\n"
    "Em: %(signed_on)s\n"
    "\n"
    "Confira pelo QR code ou no endereço\n"
    "%(address_host)s\n"
    "%(address_path)s\n"
    "%(address_token)s\n"
    "com o código %(code)s\n"
    "\n"
    "Validação oficial: validar.iti.gov.br"
)
# A longer name of the signer is cut, so the stamp keeps a readable size.
SIGNER_LENGTH = 48


@dataclass(frozen=True)
class Verification:
    """What the verification page of a first signature prints (#98).

    ``url`` carries the link's token and ``code`` the secret the patient types: neither goes into
    ``repr``, a log or an error.
    """

    url: str
    code: str
    signer: str
    signed_on: str

    def __repr__(self) -> str:
        return "Verification(...)"


class PadesError(Exception):
    """The PDF cannot be signed; ``code`` is the only thing the message says."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class Prepared:
    """The document waiting for its signature: what ``finish`` needs, kept in memory by one job run."""

    digest: bytes
    original_size: int
    field_name: str
    _state: tuple[Any, ...]
    # The verification page was appended (#98): only the first signature of a document has one.
    verified: bool = False

    def __repr__(self) -> str:
        return f"Prepared(field_name={self.field_name!r}, original_size={self.original_size}, verified={self.verified})"


def _certificate(pem: str) -> asn1_x509.Certificate:
    from cryptography import x509

    return asn1_x509.Certificate.load(x509.load_pem_x509_certificate(pem.encode("ascii")).public_bytes(_der_encoding()))


def _der_encoding() -> Any:
    from cryptography.hazmat.primitives.serialization import Encoding

    return Encoding.DER


def _policy() -> Any:
    from pyhanko.sign.ades.api import CAdESSignedAttrSpec
    from pyhanko.sign.ades.cades_asn1 import SignaturePolicyId, SignaturePolicyIdentifier

    identifier = SignaturePolicyIdentifier(
        name="signature_policy_id",
        value=SignaturePolicyId(
            {
                "sig_policy_id": POLICY_OID,
                "sig_policy_hash": algos.DigestInfo(
                    {"digest_algorithm": {"algorithm": "sha256"}, "digest": bytes.fromhex(POLICY_SHA256)}
                ),
                "sig_policy_qualifiers": [
                    {"sig_policy_qualifier_id": "sp_uri", "sig_qualifier": core.IA5String(POLICY_URI)}
                ],
            }
        ),
    )
    return CAdESSignedAttrSpec(signature_policy_identifier=identifier)


def _signature_fields(reader: Any) -> list[Any]:
    from pyhanko.sign.fields import enumerate_sig_fields

    return list(enumerate_sig_fields(reader, filled_status=None))


def _reader(content: bytes) -> Any:
    from pyhanko.pdf_utils.misc import PdfReadError
    from pyhanko.pdf_utils.reader import PdfFileReader

    try:
        reader = PdfFileReader(io.BytesIO(content), strict=False)
        reader.root  # noqa: B018 - parses the trailer and the catalog
    except (PdfReadError, ValueError, KeyError, TypeError):
        raise PadesError("not_pdf") from None
    if reader.security_handler is not None:
        raise PadesError("encrypted")
    return reader


def _media_box(writer: Any) -> tuple[float, float, float, float]:
    """The last page's /MediaBox, inherited from the page tree when the page has none."""
    page = writer.find_page_for_modification(-1)[0].get_object()
    while page is not None:
        page = page.get_object()
        if "/MediaBox" in page:
            return tuple(float(value) for value in page["/MediaBox"])
        page = page.get("/Parent")
    return (0.0, 0.0, 595.0, 842.0)  # A4, as the core prints


def _address_lines(url: str) -> dict[str, str]:
    """The link's address in three lines (origin, path, token): it fits no line of the box."""
    origin, _, rest = url.partition("/l/")
    path, _, token = rest.rstrip("/").rpartition("/")
    return {"address_host": origin, "address_path": f"/l/{path}/", "address_token": f"{token}/"}


def _verification_page(writer: Any, field_name: str, verification: Verification) -> tuple[Any, Any, dict]:
    """Append the page and say where and how the signature is drawn on it."""
    from pyhanko.pdf_utils import generic
    from pyhanko.pdf_utils.text import TextBoxStyle
    from pyhanko.sign import fields
    from pyhanko.stamp import QRStampStyle

    left, bottom, right, top = _media_box(writer)
    page = generic.DictionaryObject(
        {
            generic.pdf_name("/Type"): generic.pdf_name("/Page"),
            generic.pdf_name("/MediaBox"): generic.ArrayObject(
                [generic.FloatObject(value) for value in (left, bottom, right, top)]
            ),
            generic.pdf_name("/Resources"): generic.DictionaryObject(),
            generic.pdf_name("/Contents"): writer.add_object(generic.StreamObject(stream_data=b"")),
        }
    )
    writer.insert_page(page)
    count = writer.root["/Pages"]["/Count"]
    box = (int(left + MARGIN), int(top - MARGIN - BOX_HEIGHT), int(right - MARGIN), int(top - MARGIN))
    spec = fields.SigFieldSpec(field_name, on_page=count - 1, box=box)
    style = QRStampStyle(stamp_text=STAMP_TEXT, border_width=1, text_box_style=TextBoxStyle(font_size=9))
    params = {
        "url": verification.url,
        "signer": verification.signer[:SIGNER_LENGTH],
        "signed_on": verification.signed_on,
        "code": verification.code,
        **_address_lines(verification.url),
    }
    return spec, style, params


async def _prepare(
    content: bytes, signing_cert: Any, others: list[Any], when: datetime, verification: Verification | None
) -> Prepared:
    from pyhanko.pdf_utils import generic
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.sign import fields, signers
    from pyhanko.sign.signers.pdf_cms import PdfCMSSignedAttributes
    from pyhanko_certvalidator.registry import SimpleCertificateStore

    existing = _signature_fields(_reader(content))
    field_name = f"{FIELD_PREFIX}{len(existing) + 1}"
    registry = SimpleCertificateStore.from_certs(others)
    placeholder = signers.ExternalSigner(signing_cert, registry, signature_value=256)
    meta = signers.PdfSignatureMetadata(
        field_name=field_name,
        md_algorithm="sha256",
        subfilter=fields.SigSeedSubFilter.PBAD_PADES,
        # Only the first signature certifies; a later one (a second signer) keeps the first's DocMDP.
        certify=not existing,
        docmdp_permissions=fields.MDPPerm.FILL_FORMS,
        cades_signed_attr_spec=_policy(),
    )
    writer = IncrementalPdfFileWriter(io.BytesIO(content), strict=False)
    spec = style = params = None
    if verification is not None and not existing:
        spec, style, params = _verification_page(writer, field_name, verification)
    pdf_signer = signers.PdfSigner(meta, signer=placeholder, stamp_style=style, new_field_spec=spec)
    session = pdf_signer.init_signing_session(writer)
    # /M is the moment the professional asked for the signature, not the job's.
    session.system_time = when
    validation = await session.perform_presign_validation(writer)
    tbs = session.prepare_tbs_document(
        validation_info=validation, bytes_reserved=BYTES_RESERVED, appearance_text_params=params
    )
    signature = None
    for reference in writer.root["/AcroForm"]["/Fields"]:
        found = reference.get_object()
        if found.get("/T") == field_name:
            signature = found["/V"].get_object()
    if signature is None:
        raise PadesError("no_signature_field")
    signature[generic.pdf_name("/Filter")] = generic.pdf_name(FILTER)
    prepared, output = tbs.digest_tbs_document(output=io.BytesIO())
    attributes = await placeholder.signed_attrs(
        prepared.document_digest,
        "sha256",
        attr_settings=PdfCMSSignedAttributes(cades_signed_attrs=meta.cades_signed_attr_spec),
        use_pades=True,
    )
    return Prepared(
        digest=hashlib.sha256(attributes.dump()).digest(),
        original_size=len(content),
        field_name=field_name,
        _state=(prepared, tbs, output, attributes, registry, signing_cert),
        verified=params is not None,
    )


def signed_before(content: bytes) -> bool:
    """Whether ``content`` already has a signature field: only the first signature prints a page."""
    return bool(_signature_fields(_reader(content)))


def prepare(
    content: bytes,
    *,
    certificate_pem: str,
    chain_pems: tuple[str, ...],
    when: datetime,
    verification: Verification | None = None,
) -> Prepared:
    """Write the signature dictionary of ``content`` as an incremental update: the digest to sign.

    ``certificate_pem`` is the signer's certificate and ``chain_pems`` the authorities above it,
    embedded in the CMS for the validator. With ``verification`` and no signature yet, the update
    appends the verification page and draws the signature on it (``Prepared.verified``).
    ``PadesError``: ``not_pdf`` or ``encrypted``.
    """
    if not isinstance(content, bytes) or not content.startswith(b"%PDF-"):
        raise PadesError("not_pdf")
    signing_cert = _certificate(certificate_pem)
    others = [_certificate(item) for item in chain_pems]
    return asyncio.run(_prepare(content, signing_cert, others, when, verification))


async def _finish(prepared: Prepared, signature: bytes) -> bytes:
    from pyhanko.sign import signers
    from pyhanko.sign.signers.pdf_signer import PdfTBSDocument

    document, tbs, output, attributes, registry, signing_cert = prepared._state
    signer = signers.ExternalSigner(signing_cert, registry, signature_value=signature)
    container = await signer.async_sign_prescribed_attributes("sha256", signed_attrs=attributes)
    await PdfTBSDocument.async_finish_signing(output, document, container, post_sign_instr=tbs.post_sign_instructions)
    return output.getvalue()


def finish(prepared: Prepared, signature_b64: str) -> bytes:
    """The signed PDF: the original's bytes followed by the update with the CMS of ``signature_b64``."""
    signed = asyncio.run(_finish(prepared, base64.b64decode(signature_b64)))
    if len(signed) <= prepared.original_size:
        raise PadesError("not_signed")
    return signed


@dataclass(frozen=True, slots=True)
class Verified:
    """What ``verify`` found in the last signature of a PDF; only codes and the signer's fingerprint."""

    intact: bool
    valid: bool
    trusted: bool
    covers_whole_file: bool
    filter: str
    subfilter: str
    policy_oid: str
    signed_attributes: tuple[str, ...]
    signer_fingerprint: str


def verify(content: bytes, *, trust_pems: tuple[str, ...], other_pems: tuple[str, ...] = ()) -> Verified:
    """Validate the last signature of ``content`` with pyHanko against ``trust_pems``, offline.

    For the tests and for checking a signed PDF before it is kept: it never fetches revocation data.
    """
    from pyhanko.sign.validation import validate_pdf_signature
    from pyhanko.sign.validation.settings import KeyUsageConstraints
    from pyhanko_certvalidator import ValidationContext

    reader = _reader(content)
    signatures = reader.embedded_signatures
    if not signatures:
        raise PadesError("not_signed")
    embedded = signatures[-1]
    context = ValidationContext(
        trust_roots=[_certificate(item) for item in trust_pems],
        other_certs=[_certificate(item) for item in other_pems],
        allow_fetching=False,
        revocation_mode="soft-fail",
    )
    status = validate_pdf_signature(
        embedded, context, key_usage_settings=KeyUsageConstraints(key_usage={"non_repudiation"})
    )
    attributes = embedded.signer_info["signed_attrs"]
    policy = ""
    for attribute in attributes:
        if attribute["type"].dotted == "1.2.840.113549.1.9.16.2.15":
            policy = attribute["values"][0].chosen["sig_policy_id"].dotted
    from pyhanko.sign.validation.status import SignatureCoverageLevel

    return Verified(
        intact=bool(status.intact),
        valid=bool(status.valid),
        trusted=bool(status.trusted),
        covers_whole_file=status.coverage == SignatureCoverageLevel.ENTIRE_FILE,
        filter=str(embedded.sig_object.get("/Filter", "")),
        subfilter=str(embedded.sig_object.get("/SubFilter", "")),
        policy_oid=policy,
        signed_attributes=tuple(attribute["type"].dotted for attribute in attributes),
        signer_fingerprint=hashlib.sha256(embedded.signer_cert.dump()).hexdigest(),
    )
