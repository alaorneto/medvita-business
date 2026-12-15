"""The vault's jobs: preparing the PSC's address, exchanging the code, and the hourly sweep.

They run in ``system_context`` of the organization: the platform's client id and secret are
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
from .models import Authorization, Certificate

# An authorization still waiting after this is closed by the sweep (the PSC's code is short-lived).
WAIT_LIMIT = timedelta(hours=1)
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
