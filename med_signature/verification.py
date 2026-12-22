"""The verification of a signed document (#98): the code printed on it and its public page.

The first signature of a document prints, on a page of its own, the QR code of a permanent public
link of the core (``PublicLinkService``, scope ``verify``) and a code. Only a digest of the code is
kept, on the ``DocumentSignature``; the signed PDF is attached to the link, and the core hands it
over when the handler answers ``PublicLinkDocument``.

The page follows the contract of the ITI's Validar for a QR code (``docs/adr.md``, section 1):

- ``GET <link>`` without the code asks for it; with ``_secretCode``, it shows who signed, when and
  with which certificate, and offers the signed PDF and the Validar. A wrong code gets 401.
- ``GET <link>?_format=application/validador-iti+json&_secretCode=<code>`` answers the JSON the
  Validar reads, which points to the PDF on the same link; 401 for a wrong code, 404 for a link
  whose signature is not made.
- ``GET <link>?_format=application/pdf&_secretCode=<code>`` hands over the signed PDF.

Nothing here shows the patient, the title or the content of the document. The code never goes into
a log, an event or an error. The core limits the attempts per address and per link.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Any
from urllib.parse import urlencode

from django.utils.translation import gettext_lazy

SCOPE = "verify"
QUALIFIED_SCOPE = f"med_signature.{SCOPE}"
TABLE_KEY = "med_signature.documentsignature"
TEMPLATE = "med_signature/public_verify.html"
VALIDAR_FORMAT = "application/validador-iti+json"
PDF_FORMAT = "application/pdf"
VALIDAR_URL = "https://validar.iti.gov.br/"
# No 0/O nor 1/I: the code is read on paper. Ten characters: 50 bits.
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 10
MAX_CODE = 64
TITLE = gettext_lazy("Verificação de documento assinado")


def new_code() -> str:
    """A random code for the document's verification page."""
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))


def normalized(typed: Any) -> str:
    """The code as typed, without spaces or dashes and in capitals; "" for what is not one."""
    if not isinstance(typed, str) or len(typed) > MAX_CODE:
        return ""
    return "".join(typed.split()).replace("-", "").upper()


def code_digest(signature_id: Any, code: str) -> str:
    """The SHA-256 kept for ``code``, salted with the signature: the code itself is never kept."""
    return hashlib.sha256(f"{signature_id}:{normalized(code)}".encode()).hexdigest()


def matches(row: Any, typed: Any) -> bool:
    code = normalized(typed)
    if not code or not row.verification_code_digest:
        return False
    return hmac.compare_digest(code_digest(row.sysid, code), row.verification_code_digest)


def validar_answer(link_url: str, code: str) -> dict:
    """The JSON the Validar reads: the address of the signed PDF, on the same link.

    The guide documents only the prescription's shape; the Validar reads it for any document.
    """
    query = urlencode({"_format": PDF_FORMAT, "_secretCode": normalized(code)})
    return {"version": "1.0.0", "prescription": {"signatureFiles": [{"url": f"{link_url}?{query}"}]}}


def _page(state: str, *, status: int = 200, **context: Any) -> Any:
    from skeleton.service_api.public_links import PublicLinkPage

    return PublicLinkPage(TEMPLATE, {"state": state, "title": TITLE, "validar_url": VALIDAR_URL, **context}, status)


def page(visit: Any) -> Any:
    """The handler of the link (``register_public_link``), in ``system_context`` of the organization."""
    from django.http import JsonResponse

    from applications.med_patients.service_api import clinic_timezone
    from skeleton.service_api.public_links import PublicLinkDocument

    from .models import Certificate, DocumentSignature

    row = DocumentSignature.objects.filter(pk=visit.record_id).first()
    kind = visit.query.get("_format", "")
    typed = visit.query.get("_secretCode")
    known = row is not None and row.status == DocumentSignature.Status.SIGNED and bool(row.verification_code_digest)
    if kind == VALIDAR_FORMAT:
        if not known:
            return JsonResponse({"error": "not_found"}, status=404)
        if not matches(row, typed):
            return JsonResponse({"error": "unauthorized"}, status=401)
        return JsonResponse(validar_answer(visit.url, typed))
    if not known:
        return _page("unknown", status=404)
    if typed is None:
        return _page("ask")
    if not matches(row, typed):
        return _page("refused", status=401)
    if kind == PDF_FORMAT:
        return PublicLinkDocument()
    certificate = Certificate.objects.filter(pk=row.certificate_id).first()
    query = urlencode({"_format": PDF_FORMAT, "_secretCode": normalized(typed)})
    return _page(
        "signed",
        signer=certificate.subject_name if certificate else "",
        issuer=certificate.issuer_name if certificate else "",
        not_before=certificate.not_before if certificate else None,
        not_after=certificate.not_after if certificate else None,
        signed_at=row.signed_at,
        # A public link has no user, so the core leaves the server's zone active (#256).
        zone=clinic_timezone(actor=None).name,
        download_url=f"{visit.url}?{query}",
    )
