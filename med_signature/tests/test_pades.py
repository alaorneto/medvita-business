"""The PAdES AD-RB signature of a PDF (#96): the policy's attributes and entries, and what breaks it."""

from __future__ import annotations

import io
from datetime import UTC, datetime

import pytest
from cryptography.hazmat.primitives import serialization

from .. import certificates, pades
from . import pki

WHEN = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
TEXT = b"Laudo de teste"
# content-type, message-digest, signing-certificate-v2, signature-policy-identifier: the policy's, nothing else.
POLICY_ATTRIBUTES = (
    "1.2.840.113549.1.9.3",
    "1.2.840.113549.1.9.4",
    "1.2.840.113549.1.9.16.2.47",
    "1.2.840.113549.1.9.16.2.15",
)


def document() -> bytes:
    """A one-page PDF, as the core renders one: a page with text and no signature."""
    from pyhanko.pdf_utils import generic
    from pyhanko.pdf_utils.writer import PdfFileWriter

    writer = PdfFileWriter()
    name = generic.pdf_name
    font = writer.add_object(
        generic.DictionaryObject(
            {name("/Type"): name("/Font"), name("/Subtype"): name("/Type1"), name("/BaseFont"): name("/Helvetica")}
        )
    )
    contents = writer.add_object(generic.StreamObject(stream_data=b"BT /F1 12 Tf 72 720 Td (" + TEXT + b") Tj ET"))
    page = generic.DictionaryObject(
        {
            name("/Type"): name("/Page"),
            name("/MediaBox"): generic.ArrayObject([generic.NumberObject(value) for value in (0, 0, 595, 842)]),
            name("/Contents"): contents,
            name("/Resources"): generic.DictionaryObject(
                {name("/Font"): generic.DictionaryObject({name("/F1"): font})}
            ),
        }
    )
    writer.insert_page(page)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def private_pem(key) -> str:
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode("ascii")


def chain() -> tuple[str, ...]:
    return (pki.pem(pki.intermediate()[1]), pki.pem(pki.root()[1]))


def sign(content: bytes, holder=None) -> bytes:
    key, certificate = holder or pki.physician()
    prepared = pades.prepare(content, certificate_pem=pki.pem(certificate), chain_pems=chain(), when=WHEN)
    return pades.finish(prepared, certificates.sign_raw(private_pem(key), prepared.digest))


def verify(content: bytes) -> pades.Verified:
    return pades.verify(content, trust_pems=(pki.pem(pki.root()[1]),), other_pems=(pki.pem(pki.intermediate()[1]),))


def test_the_signature_follows_the_icp_brasil_ad_rb_policy_as_an_incremental_update():
    original = document()
    signed = sign(original)
    # What the core's derive takes: the original's bytes, then the update, ending in %%EOF.
    assert signed.startswith(original) and signed.rstrip().endswith(b"%%EOF")
    found = verify(signed)
    assert found.intact and found.valid and found.trusted and found.covers_whole_file
    assert (found.filter, found.subfilter) == ("/PBAD_PAdES", "/PBAD.PAdES")
    assert found.policy_oid == pades.POLICY_OID
    assert found.signed_attributes == POLICY_ATTRIBUTES, "no signingTime nor any attribute the policy does not ask"
    assert found.signer_fingerprint == certificates.sha256_hex(
        pki.physician()[1].public_bytes(serialization.Encoding.DER)
    )


def test_the_first_signature_certifies_with_docmdp_p2_and_a_second_one_only_signs():
    from pyhanko.pdf_utils.reader import PdfFileReader

    signed = sign(document())
    reader = PdfFileReader(io.BytesIO(signed))
    permissions = reader.root["/Perms"]["/DocMDP"].get_object()
    (reference,) = permissions["/Reference"]
    assert reference["/TransformMethod"] == "/DocMDP"
    assert reference["/TransformParams"]["/P"] == 2
    twice = sign(signed, pki.issue(common="BRUNO MEDICO:98765432100", cpf=pki.OTHER_CPF))
    assert twice.startswith(signed)
    signatures = PdfFileReader(io.BytesIO(twice)).embedded_signatures
    assert [item.field_name for item in signatures] == ["Assinatura1", "Assinatura2"]
    assert verify(twice).intact and verify(twice).valid


def test_the_digest_to_sign_is_a_sha256_and_the_prepared_state_does_not_show_it():
    _, certificate = pki.physician()
    prepared = pades.prepare(document(), certificate_pem=pki.pem(certificate), chain_pems=chain(), when=WHEN)
    assert len(prepared.digest) == 32
    assert "digest" not in repr(prepared) and prepared.field_name == "Assinatura1"


def test_a_byte_changed_after_the_signature_breaks_it():
    signed = bytearray(sign(document()))
    position = signed.find(TEXT)
    signed[position] = ord("X")
    found = verify(bytes(signed))
    assert not found.intact, "the digest of the bytes no longer matches the signed one"


def test_a_signature_by_another_key_is_not_valid():
    original = document()
    _, certificate = pki.physician()
    prepared = pades.prepare(original, certificate_pem=pki.pem(certificate), chain_pems=chain(), when=WHEN)
    other_key, _ = pki.issue(common="OUTRA:98765432100", cpf=pki.OTHER_CPF)
    signed = pades.finish(prepared, certificates.sign_raw(private_pem(other_key), prepared.digest))
    found = verify(signed)
    assert found.intact and not found.valid


@pytest.mark.parametrize("content", [b"", b"not a pdf", b"%PDF-1.7\n garbage"])
def test_what_is_not_a_pdf_is_refused(content):
    _, certificate = pki.physician()
    with pytest.raises(pades.PadesError) as caught:
        pades.prepare(content, certificate_pem=pki.pem(certificate), chain_pems=(), when=WHEN)
    assert caught.value.code == "not_pdf"
