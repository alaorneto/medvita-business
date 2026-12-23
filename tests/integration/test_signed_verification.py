"""The verification page of a signed document (#98): the QR code, the code and the Validar's contract.

A scenario across apps: the Prontuário (the laudo and its PDF in the core), the Assinatura digital
(the signature, the page appended to the PDF and the handler of the link) and the core (the
permanent public link, which hands over the attached PDF). The PSC is the app's ``FakePsc``; the
core renders the PDF with the double of its PDF engine.
"""

from __future__ import annotations

import io
import itertools
import json
import re
from zoneinfo import ZoneInfo

import pytest
from django.test import Client
from django.utils import timezone

from applications.med_signature import pades, verification
from applications.med_signature.models import DocumentSignature
from applications.med_signature.tests import pki
from skeleton.service_api.documents import DocumentService
from skeleton.testing.jobs import run_pending_jobs

from . import test_signed_documents as base

ask, content_of, follow, verify = base.ask, base.content_of, base.follow, base.verify
# The fixtures of the signature tests: the clinic, the vault and the doctor authorized at the PSC.
ready, keyed, vault, signing = base.ready, base.keyed, base.vault, base.signing

CODE = "K7QM2XPA3B"
PUBLIC_URL = "https://clinica.example.test"
# Each client its own address: the core counts the attempts per address in the shared cache.
_addresses = (f"198.51.100.{index}" for index in itertools.count(1))


def client() -> Client:
    return Client(REMOTE_ADDR=next(_addresses))


@pytest.fixture
def printed(monkeypatch, settings):
    """What each signature printed on its verification page, with the code fixed."""
    settings.SKELETON_PUBLIC_URL = PUBLIC_URL
    seen = []
    made = pades.Verification

    def recording(**fields):
        seen.append(made(**fields))
        return seen[-1]

    monkeypatch.setattr(pades, "Verification", recording)
    monkeypatch.setattr(verification, "new_code", lambda: CODE)
    return seen


def signed(signing, key="sign", document_id=None):
    asked = ask(signing, key=key, document_id=document_id)
    run_pending_jobs()
    return follow(signing, asked.sysid)


def path_of(page):
    return page.url.removeprefix(PUBLIC_URL)


def pages_of(content):
    from pyhanko.pdf_utils.reader import PdfFileReader

    return PdfFileReader(io.BytesIO(content)).root["/Pages"]["/Count"]


def stamp_of(content):
    """The text drawn in the signature's appearance on the verification page."""
    from pyhanko.pdf_utils.reader import PdfFileReader

    reader = PdfFileReader(io.BytesIO(content))
    [field] = [ref.get_object() for ref in reader.root["/AcroForm"]["/Fields"]]
    stream = field["/AP"]["/N"].get_object().data.decode("latin-1")
    # The strings of the text operators, with the PDF's octal escapes undone.
    lines = re.findall(r"\((.*?)\) Tj", stream)
    return "\n".join(re.sub(r"\\([0-7]{3})", lambda found: chr(int(found[1], 8)), line) for line in lines)


def test_the_first_signature_prints_the_verification_page_with_the_qr_code_and_the_code(signing, printed):
    done = signed(signing)
    [page] = printed
    assert page.code == CODE and page.url.startswith(f"{PUBLIC_URL}/l/") and repr(page) == "Verification(...)"
    original = content_of(signing, signing.document.sysid)
    content = content_of(signing, done.signed_document_id)
    assert content.startswith(original) and pages_of(content) == pages_of(original) + 1
    found = verify(content)
    assert found.intact and found.valid and found.trusted and found.covers_whole_file
    with signing.clinic.as_system():
        row = DocumentSignature.objects.get(pk=done.sysid)
    assert row.verification_link_id is not None
    # Only the digest of the code is kept, salted with the signature.
    assert row.verification_code_digest == verification.code_digest(row.sysid, CODE) != CODE
    assert CODE not in repr(row.__dict__)
    # The page names the signer, never the patient, and carries the address and the code.
    stamp = stamp_of(content)
    assert CODE in stamp and path_of(page).split("/")[-2] in stamp and "validar.iti.gov.br" in stamp


def test_the_page_asks_the_code_and_then_shows_who_signed_and_when(signing, printed):
    done = signed(signing)
    [page] = printed
    visitor = client()
    asking = visitor.get(path_of(page))
    assert asking.status_code == 200 and "Código de verificação" in asking.content.decode()
    refused = visitor.get(path_of(page), {"_secretCode": "ERRADO1234"})
    assert refused.status_code == 401 and "Código incorreto" in refused.content.decode()
    shown = visitor.get(path_of(page), {"_secretCode": f" {CODE.lower()[:5]}-{CODE.lower()[5:]} "})
    html = shown.content.decode()
    assert shown.status_code == 200 and "Assinatura válida" in html and "Falar com a clínica" in html
    # The signer as the certificate names them, without the CPF of the e-CPF.
    assert "ANA MEDICA" in html and pki.CPF not in html and "Validar" in html
    # Nothing of the laudo: not its title, the patient nor the content.
    with signing.clinic.as_user(signing.side.doctor) as doctor:
        title = DocumentService().get(actor=doctor, document_id=done.signed_document_id).title
    assert title not in html and "Paciente laudo" not in html
    pdf = visitor.get(path_of(page), {"_format": "application/pdf", "_secretCode": CODE})
    assert (pdf.status_code, pdf["Content-Type"]) == (200, "application/pdf")
    assert pdf.content == content_of(signing, done.signed_document_id)
    assert pdf["Content-Disposition"] == 'inline; filename="documento.pdf"' and "no-store" in pdf["Cache-Control"]
    assert visitor.get(path_of(page), {"_format": "application/pdf", "_secretCode": "ERRADO1234"}).status_code == 401


def test_the_time_of_the_signature_is_the_clinics_on_the_page_and_on_the_pdf(signing, printed):
    """A job and a public link run in the server's zone, UTC (#256)."""
    clinic_zone = ZoneInfo("America/Sao_Paulo")
    with timezone.override("UTC"):
        done = signed(signing)
        [page] = printed
        html = client().get(path_of(page), {"_secretCode": CODE}).content.decode()
    with signing.clinic.as_system():
        row = DocumentSignature.objects.get(pk=done.sysid)
    assert f"{row.signed_at.astimezone(clinic_zone):%d/%m/%Y %H:%M}" in html
    assert f"{row.signed_at:%d/%m/%Y %H:%M}" not in html
    stamp = stamp_of(content_of(signing, done.signed_document_id))
    assert f"{row.requested_at.astimezone(clinic_zone):%d/%m/%Y %H:%M}" in stamp


def test_the_validar_gets_the_json_with_the_signed_pdf_and_401_for_a_wrong_code(signing, printed):
    done = signed(signing)
    [page] = printed
    validar = client()
    answer = validar.get(path_of(page), {"_format": verification.VALIDAR_FORMAT, "_secretCode": CODE})
    assert answer.status_code == 200 and answer["Content-Type"].startswith("application/json")
    body = json.loads(answer.content)
    [file] = body["prescription"]["signatureFiles"]
    assert body["version"] == "1.0.0" and file["url"].startswith(page.url + "?")
    pdf = validar.get(file["url"].removeprefix(PUBLIC_URL))
    assert pdf.status_code == 200 and pdf.content == content_of(signing, done.signed_document_id)
    wrong = validar.get(path_of(page), {"_format": verification.VALIDAR_FORMAT, "_secretCode": "ERRADO1234"})
    assert wrong.status_code == 401 and CODE not in wrong.content.decode()
    missing = validar.get(path_of(page), {"_format": verification.VALIDAR_FORMAT})
    assert missing.status_code == 401


def test_an_unknown_or_altered_link_and_a_post_get_the_neutral_refusal(signing, printed):
    signed(signing)
    [page] = printed
    visitor = client()
    neutral = visitor.get(f"/l/{signing.clinic.org_a.pk}/{'x' * 43}/")
    assert neutral.status_code == 404
    token = path_of(page).split("/")[-2]
    altered = path_of(page).replace(token, token[:-1] + ("A" if token[-1] != "A" else "B"))
    assert (visitor.get(altered).status_code, visitor.get(altered).content) == (404, neutral.content)
    validar = visitor.get(altered, {"_format": verification.VALIDAR_FORMAT, "_secretCode": CODE})
    assert validar.status_code == 404
    posted = visitor.post(path_of(page), {"_secretCode": CODE})
    assert (posted.status_code, posted.content) == (404, neutral.content)


def test_a_mass_scan_is_limited_by_the_core(signing, printed):
    signed(signing)
    [page] = printed
    scanner = client()
    answers = [scanner.get(path_of(page), {"_secretCode": f"TENTATIVA{index:02d}"}).status_code for index in range(31)]
    assert set(answers[:30]) == {401} and answers[30] == 429


def test_a_second_signature_is_invisible_and_keeps_the_first_page(signing, printed):
    first = signed(signing)
    second = signed(signing, key="second", document_id=first.signed_document_id)
    assert len(printed) == 1
    first_pdf = content_of(signing, first.signed_document_id)
    second_pdf = content_of(signing, second.signed_document_id)
    assert second_pdf.startswith(first_pdf) and pages_of(second_pdf) == pages_of(first_pdf)
    with signing.clinic.as_system():
        row = DocumentSignature.objects.get(pk=second.sysid)
    assert (row.verification_link_id, row.verification_code_digest) == (None, "")
    # The first signature's link still hands over the PDF it signed.
    pdf = client().get(path_of(printed[0]), {"_format": "application/pdf", "_secretCode": CODE})
    assert pdf.content == first_pdf


def test_a_failed_signature_leaves_no_link(signing, printed):
    asked = ask(signing)
    signing.psc.fail_sign = "unauthorized"
    run_pending_jobs()
    assert follow(signing, asked.sysid).status == "failed"
    [page] = printed
    with signing.clinic.as_system():
        row = DocumentSignature.objects.get(pk=asked.sysid)
    assert (row.verification_link_id, row.verification_code_digest) == (None, "")
    assert client().get(path_of(page)).status_code == 404


def test_without_a_public_address_the_signature_is_made_without_the_page(signing, printed, settings):
    settings.SKELETON_PUBLIC_URL = ""
    done = signed(signing)
    assert done.status == "signed" and printed == []
    assert pages_of(content_of(signing, done.signed_document_id)) == pages_of(
        content_of(signing, signing.document.sysid)
    )


def test_the_code_is_random_readable_and_compared_without_spaces_dashes_or_case():
    codes = {verification.new_code() for _ in range(50)}
    assert len(codes) == 50
    assert all(len(code) == 10 and set(code) <= set(verification.ALPHABET) for code in codes)
    assert not set("01IO") & set(verification.ALPHABET)
    assert verification.normalized(" k7qm-2xpa 3b ") == CODE
    assert verification.normalized("x" * 65) == "" and verification.normalized(None) == ""
    assert verification.code_digest("a", CODE) != verification.code_digest("b", CODE)
