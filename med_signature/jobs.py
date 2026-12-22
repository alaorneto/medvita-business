"""The vault's jobs: preparing the PSC's address, exchanging the code, signing a document, and the hourly sweep.

The signature of a document runs as the professional who asked it (``run_as="actor"``), so every
read and write in the core checks their reading again. The others run in ``system_context`` of the organization: the platform's client id and secret are
instance secrets, read only there, and ``OutboundService`` refuses a request. A transient failure
of the PSC raises ``PscError`` (only its code is the message) and the core tries again; any other
leaves the authorization ``failed`` with the code. Nothing here logs a token, a code or a CPF.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import timedelta
from typing import Any

from django.utils import timezone

from . import backends, certificates
from .models import Authorization, Certificate, DocumentSignature, SignatureUse

# An authorization still waiting after this is closed by the sweep (the PSC's code is short-lived).
WAIT_LIMIT = timedelta(hours=1)
# A signature of a document still pending after this is closed by the sweep (the job gave up).
SIGN_LIMIT = timedelta(hours=1)
# The label of the signed PDF in the core, on the record's documents.
SIGNED_LABEL = "Assinado digitalmente"
SWEEP_JOB = "med_signature.sweep"
EXPIRY_TYPE = "med_signature.certificate_expiring"


def _fail(row: Authorization, code: str) -> None:
    row.status = Authorization.Status.FAILED
    row.error = code[:40]
    row.code = ""
    row.code_verifier = ""
    row.psc_url = ""
    row.access_token = ""
    row.save()


def _backend(row: Authorization) -> Any:
    certificate = Certificate.objects.get(pk=row.certificate_id)
    backend = backends.backend_for(certificate.provider)
    if backend is None:
        raise backends.PscError("not_configured")
    return certificate, backend


def prepare_job(*, authorization_id: Any) -> None:
    """Make the authorization ``pending``: state, PKCE verifier and the PSC's address with the platform's client id."""
    from .service_api import redirect_uri

    row = Authorization.objects.select_for_update().filter(pk=authorization_id).first()
    if row is None or row.status != Authorization.Status.PREPARING:
        return
    try:
        _, backend = _backend(row)
        credentials = backend.credentials()
    except backends.PscError as error:
        _fail(row, error.code)
        return
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
    row.psc_url = backend.authorize_url(
        credentials=credentials,
        redirect_uri=redirect_uri(row.organization_id),
        state=state,
        code_challenge=challenge,
        lifetime=row.lifetime_seconds,
    )
    row.state_digest = hashlib.sha256(state.encode("utf-8")).hexdigest()
    row.code_verifier = verifier
    row.status = Authorization.Status.PENDING
    row.save()


def exchange_job(*, authorization_id: Any) -> None:
    """Exchange the code for the token, read the certificate the professional authorized and keep its public part.

    The PSC must say the holder is a person (CPF), and the certificate must declare the same CPF:
    otherwise nothing is kept (``not_a_person``, ``holder_mismatch``). An expired certificate is
    refused (``certificate_expired``). The token lives the shortest of the PSC's ``expires_in``
    and the life the professional chose; the code and the verifier are erased.
    """
    from .service_api import redirect_uri

    row = Authorization.objects.select_for_update().filter(pk=authorization_id).first()
    if row is None or row.status != Authorization.Status.EXCHANGING:
        return
    try:
        certificate, backend = _backend(row)
        credentials = backend.credentials()
        token = backend.exchange(
            credentials=credentials,
            code=row.code.reveal(),
            code_verifier=row.code_verifier.reveal(),
            redirect_uri=redirect_uri(row.organization_id),
        )
        if token.identification_type != "CPF":
            raise backends.PscError("not_a_person")
        discovered = backend.certificate(access_token=token.access_token)
    except backends.PscError as error:
        if error.code in backends.TRANSIENT:
            raise
        _fail(row, error.code)
        return
    now = timezone.now()
    try:
        parsed = certificates.load_pem(discovered.certificate)
        certificates.check_validity(parsed, now=now)
    except certificates.CertificateError as error:
        _fail(row, "certificate_expired" if error.code == "expired" else error.code)
        return
    found = certificates.facts(parsed)
    if not found.cpf or found.cnpj:
        _fail(row, "not_a_person")
        return
    if token.identification and token.identification != found.cpf:
        _fail(row, "holder_mismatch")
        return
    if certificate.status == Certificate.Status.RETIRED:
        _fail(row, "retired")
        return
    from .service_api import _apply_facts

    if certificate.fingerprint != found.fingerprint or certificate.status != Certificate.Status.ACTIVE:
        _apply_facts(certificate, found)
        certificate.chain_pem = ""
        certificate.status = Certificate.Status.ACTIVE
    certificate.alias = discovered.alias
    certificate.save()
    from .service_api import _end

    active = Authorization.objects.filter(certificate=certificate, status=Authorization.Status.ACTIVE)
    for previous in active.exclude(pk=row.pk):
        _end(previous, "replaced")
    row.access_token = token.access_token
    row.expires_at = now + timedelta(seconds=min(token.expires_in, row.lifetime_seconds))
    row.code = ""
    row.code_verifier = ""
    row.error = ""
    row.status = Authorization.Status.ACTIVE
    row.save()


# What makes a signature fail for good, as the code kept on it; anything else is tried again.
FINAL_CONFLICTS = frozenset(
    {
        "authorization_required",
        "certificate_expired",
        "certificate_inactive",
        "certificate_not_yet_valid",
        "document_changed",
        "quota_exceeded",
    }
)


class _Failed(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _verification(actor: Any, row: Any, certificate: Any, content: bytes) -> tuple[Any, str, Any]:
    """The link, the code and what the page prints, for the first signature of a document (#98).

    ``(None, "", None)`` for a document already signed, or when the core has no public address for
    the organization (no ``SKELETON_PUBLIC_URL``): the signature is then made without the page.
    """
    from zoneinfo import ZoneInfo

    from applications.med_patients.service_api import clinic_timezone
    from skeleton.service_api.public_links import PublicLinkService

    from . import pades, verification

    if pades.signed_before(content):
        return None, "", None
    link = PublicLinkService().issue(
        actor=actor, scope=verification.SCOPE, table_key=verification.TABLE_KEY, record_id=row.sysid, expires_at=None
    )
    if not link.url:
        PublicLinkService().revoke(actor=actor, link_id=link.sysid)
        return None, "", None
    code = verification.new_code()
    zone = ZoneInfo(clinic_timezone(actor=actor).name)  # A job runs in the server's zone (#256).
    printed = pades.Verification(
        url=link.url,
        code=code,
        signer=certificate.subject_name,
        signed_on=timezone.localtime(row.requested_at, zone).strftime("%d/%m/%Y %H:%M"),
    )
    return link, code, printed


def sign_document_job(*, actor: Any, signature_id: Any) -> None:
    """Sign the document of a ``DocumentSignature`` and keep the signed PDF in the core (#96).

    The PDF is the one the core sealed: its SHA-256 must still be the one the request saw. pyHanko
    prepares the incremental update outside the database, ``sign_digests`` signs its digest at the
    PSC, and ``DocumentService.derive`` keeps the result on the original's record. The signing and
    the keeping run in a savepoint: a final failure undoes the use of the certificate and leaves
    the signature ``failed`` with the code; a transient one (the PSC unreachable) raises, the whole
    job is rolled back and the core tries again.

    The first signature of a document prints the verification page (#98): a permanent public link
    of the core, issued in the same savepoint, its QR code and a code, of which only the digest is
    kept. The signed PDF is attached to the link. A failure undoes the link with the rest.
    """
    from django.db import transaction

    from skeleton.service_api import Conflict, NotFound
    from skeleton.service_api.documents import DocumentService
    from skeleton.service_api.public_links import PublicLinkService

    from . import pades, verification
    from .service_api import DOCUMENT_PURPOSE, SignatureService

    row = DocumentSignature.objects.select_for_update().filter(pk=signature_id).first()
    if row is None or row.status != DocumentSignature.Status.PENDING or row.requested_by != actor.pk:
        return
    documents = DocumentService()
    try:
        with transaction.atomic():
            try:
                content = documents.content(actor=actor, document_id=row.document_id)
            except NotFound:
                raise _Failed("document_unavailable") from None
            except Conflict as error:
                raise _Failed(
                    "document_changed" if error.code == "document_changed" else "document_unavailable"
                ) from None
            if certificates.sha256_hex(content) != row.original_sha256:
                raise _Failed("document_changed")
            certificate = Certificate.objects.get(pk=row.certificate_id)
            chain = SignatureService().certificate_chain(actor=actor, certificate_id=certificate.sysid)
            try:
                link, code, printed = _verification(actor, row, certificate, content)
                prepared = pades.prepare(
                    content,
                    certificate_pem=chain.certificate,
                    chain_pems=chain.chain,
                    when=row.requested_at,
                    verification=printed,
                )
            except pades.PadesError as error:
                raise _Failed(error.code) from None
            try:
                (signed_digest,) = SignatureService().sign_digests(
                    actor=actor,
                    certificate_id=certificate.sysid,
                    digests=(prepared.digest.hex(),),
                    purpose=DOCUMENT_PURPOSE,
                    idempotency_key=f"document:{row.sysid}",
                )
                signed = pades.finish(prepared, signed_digest.signature)
                derived = documents.derive(
                    actor=actor,
                    document_id=row.document_id,
                    content=signed,
                    label=SIGNED_LABEL,
                    idempotency_key=f"med_signature:{row.sysid}",
                )
            except Conflict as error:
                if error.code in FINAL_CONFLICTS:
                    raise _Failed(error.code) from None
                raise
            row.signature_use = SignatureUse.objects.get(
                certificate=certificate, idempotency_key=f"document:{row.sysid}", position=0
            )
            if link is not None and prepared.verified:
                PublicLinkService().attach_document(actor=actor, link_id=link.sysid, document_id=derived.sysid)
                row.verification_link_id = link.sysid
                row.verification_code_digest = verification.code_digest(row.sysid, code)
            elif link is not None:
                PublicLinkService().revoke(actor=actor, link_id=link.sysid)
            row.signed_document_id = derived.sysid
            row.signed_sha256 = derived.sha256
            row.signed_at = timezone.now()
            row.status = DocumentSignature.Status.SIGNED
            row.save()
    except _Failed as failure:
        row.status = DocumentSignature.Status.FAILED
        row.error = failure.code[:40]
        row.save()


def sweep_job() -> None:
    """Every hour: erase the tokens of authorizations past their time, close the ones left waiting, warn of expiry.

    A certificate in use that ends within 30 days is told once (``expiry_notified_at``): the
    professional's to its holder, the clinic's A1 to who changes the vault.
    """
    from .service_api import EXPIRY_NOTICE, _end

    now = timezone.now()
    for row in Authorization.objects.filter(status=Authorization.Status.ACTIVE, expires_at__lte=now):
        _end(row, "expired")
    waiting = (Authorization.Status.PREPARING, Authorization.Status.PENDING, Authorization.Status.EXCHANGING)
    for row in Authorization.objects.filter(status__in=waiting, requested_at__lte=now - WAIT_LIMIT):
        _fail(row, "timed_out")
    pending = DocumentSignature.objects.filter(
        status=DocumentSignature.Status.PENDING, requested_at__lte=now - SIGN_LIMIT
    )
    for signature in pending:
        signature.status = DocumentSignature.Status.FAILED
        signature.error = "timed_out"
        signature.save()
    expiring = Certificate.objects.filter(
        status=Certificate.Status.ACTIVE,
        expiry_notified_at__isnull=True,
        not_after__gt=now,
        not_after__lte=now + EXPIRY_NOTICE,
    )
    for row in expiring:
        _notify_expiry(row, now)
        row.expiry_notified_at = now
        row.save()


def _notify_expiry(row: Certificate, now: Any) -> None:
    from skeleton.service_api.notifications import NotificationService, Recipients

    from .models import SignatureVault

    if row.kind == Certificate.Kind.CLOUD:
        recipients = Recipients(users=(row.holder_user_id,))
    else:
        vault = SignatureVault.objects.get(pk=row.vault_id)
        recipients = Recipients(users=(vault.owner_id,))
    days = max((row.not_after - now).days, 0)
    NotificationService().notify(
        actor=None,
        type_code=EXPIRY_TYPE,
        recipients=recipients,
        payload=(("kind", row.kind), ("days", days)),
        dedupe_key=f"{EXPIRY_TYPE}:{row.sysid}:{row.not_after.date().isoformat()}",
    )
