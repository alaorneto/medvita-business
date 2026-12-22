"""Service API of the Digital signature app: the certificate vault (``docs/adr.md``, ``docs/service-api.md``).

Authorization (``docs/spec.md``): the vault is the container. Reading it lets a member link and use
*their own* certificate in the cloud; changing it (the administrator) registers the clinic's A1.
Using a certificate is decided here, never by the table permission:

- a professional's certificate (``cloud``) only by its holder, with a live authorization at the PSC;
- the clinic's A1 (``company``) only by the system (``actor=None`` in ``system_context``), from a job
  of an app of ``A1_APPS``.

Nothing returned here carries a private key, a token, a code or the ``.pfx``; the CPF of a
certificate is read from it when needed and never kept, not even in the holder's name. Every hash signed is one ``SignatureUse``
row (the audit of each use) and one unit of the meter ``med_signature.signature``.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from skeleton.service_api import (
    Conflict,
    Forbidden,
    InvalidInput,
    NotFound,
    ServiceAPI,
    Unavailable,
    as_uuid,
    service_method,
)

from . import backends, certificates
from .models import Authorization, Certificate, DocumentSignature, SignatureUse, SignatureVault

APP_LABEL = "med_signature"
VAULT_TABLE = "med_signature.signaturevault"
METER = "med_signature.signature"
PREPARE_JOB = "med_signature.prepare_authorization"
EXCHANGE_JOB = "med_signature.exchange_authorization"
SIGN_DOCUMENT_JOB = "med_signature.sign_document"
# The purpose of the digest of a document signature, in the audit and on the PSC's screen.
DOCUMENT_PURPOSE = "med_signature.document"
# The apps whose jobs may use the clinic's A1 (``docs/adr.md``): the NFS-e (#9) and the RNDS's mutual TLS (#40).
A1_APPS = frozenset({"med_nfse", "med_interop"})
MAX_DIGESTS = 50
MIN_LIFETIME = 5 * 60
MAX_LIFETIME = 12 * 60 * 60
EXPIRY_NOTICE = timedelta(days=30)
_KEY = re.compile(r"^[A-Za-z0-9:._-]{1,200}$")
_PURPOSE = re.compile(r"^[a-z0-9_]+\.[a-z0-9_.:-]{1,90}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
# SHA-1 only for the A1 (#9): the XMLDSig of the national NFS-e is RSA-SHA1 (its ``docs/adr.md``).
_DIGESTS = {"sha256": _DIGEST, "sha1": re.compile(r"^[0-9a-f]{40}$")}

__all__ = [
    "A1_APPS",
    "AuthorizationInfo",
    "CertificateChain",
    "CertificateInfo",
    "DocumentSignatureInfo",
    "RecordSigning",
    "SignatureService",
    "SignedDigest",
    "TlsIdentity",
    "VaultInfo",
]


# --------------------------------------------------------------------------------------- DTOs


@dataclass(frozen=True, slots=True)
class VaultInfo:
    sysid: UUID
    name: str
    writable: bool
    revision: int


@dataclass(frozen=True, slots=True)
class CertificateInfo:
    """A certificate of the vault as the screens show it: never the key, the token or the holder's CPF/CNPJ."""

    sysid: UUID
    kind: str
    provider: str
    status: str
    holder_user_id: UUID | None
    alias: str
    subject_name: str
    issuer_name: str
    serial_number: str
    fingerprint: str
    not_before: datetime | None
    not_after: datetime | None
    expired: bool
    expiring: bool
    authorized_until: datetime | None
    authorization_id: UUID | None
    revision: int


@dataclass(frozen=True, slots=True)
class AuthorizationInfo:
    """An authorization at the PSC. ``authorize_url`` is given only to the holder, while it is ``pending``."""

    sysid: UUID
    certificate_id: UUID
    status: str
    expires_at: datetime | None
    error: str
    return_path: str
    authorize_url: str
    revision: int


@dataclass(frozen=True, slots=True)
class SignedDigest:
    """One hash (SHA-256, hexadecimal) and its RAW signature (Base64)."""

    digest: str
    signature: str


@dataclass(frozen=True, slots=True, repr=False)
class TlsIdentity:
    """The A1's chain (PEM, the certificate first) and its key (PEM), for mutual TLS (#9).

    Only for a job of an app of ``A1_APPS``, to hand to ``OutboundService(client_certificate=...)``
    in memory: never stored, logged or put in an event; its ``repr`` hides the key.
    """

    certificate_chain_pem: str
    private_key_pem: str

    def __repr__(self) -> str:
        return "TlsIdentity(certificate_chain_pem=..., private_key_pem=<hidden>)"


@dataclass(frozen=True, slots=True)
class RecordSigning:
    """Where the signature of a sealed record of the Prontuário stands for the actor: what its panel shows.

    ``kind`` is ``report`` (the issued exam report, #160), ``encounter`` (the signed encounter, #97) or
    ``document`` (the issued clinical document, #97); ``record_id`` is its ``sysid``.
    ``state`` says what the actor can do: ``signable`` (sign ``document_id`` with ``certificate_id``);
    ``signing`` or ``signed`` (their signature is on its way or done); for the record's author,
    why not yet: ``no_account``, ``certificate_inactive``, ``certificate_expired``,
    ``certificate_not_yet_valid``, ``authorization_required`` (no live session at the PSC) or ``no_pdf``
    (no available PDF of the record to sign); ``replaced`` (corrected by ``replaced_by_code``: a report
    or a document); and ``not_author`` for anyone else. ``signatures`` are those of the record's PDFs,
    most recent first.
    """

    kind: str
    record_id: UUID
    state: str
    author: bool
    replaced_by_code: str
    certificate_id: UUID | None
    certificate_not_after: datetime | None
    document_id: UUID | None
    signatures: tuple[DocumentSignatureInfo, ...]


@dataclass(frozen=True, slots=True)
class DocumentSignatureInfo:
    """A signature of a document of the core (#96): ``signed_document_id`` is the core's derived PDF.

    ``status`` is ``pending`` while the job signs, then ``signed`` or ``failed`` (``error`` is a code:
    ``authorization_required``, ``certificate_expired``, ``certificate_inactive``, ``document_changed``,
    ``document_unavailable``, ``quota_exceeded``, ``not_pdf`` or ``timed_out``).
    """

    sysid: UUID
    document_id: UUID
    certificate_id: UUID
    requested_by: UUID
    status: str
    error: str
    signed_document_id: UUID | None
    requested_at: datetime
    signed_at: datetime | None
    revision: int


@dataclass(frozen=True, slots=True)
class CertificateChain:
    """The certificate (PEM) and its chain, up to the authority, for the PAdES (#96)."""

    certificate: str
    chain: tuple[str, ...]


# ------------------------------------------------------------------------------------ helpers


def _now() -> datetime:
    return timezone.now()


def _key(value: object) -> str:
    if not isinstance(value, str) or not _KEY.match(value):
        raise InvalidInput({"idempotency_key": [gettext("Use uma chave de 1 a 200 letras, números ou :._-.")]})
    return value


def _revision(row: Any, expected: object) -> None:
    if type(expected) is not int or expected != row.revision:
        raise Conflict("stale_revision")


def calling_app() -> str | None:
    """The Django app whose code called this service, from the call stack; never from an argument."""
    from django.apps import apps

    frame = sys._getframe(1)
    while frame is not None:
        module = frame.f_globals.get("__name__", "")
        if not module.startswith(("skeleton.service_api", "functools", "contextlib")) and module != __name__:
            config = apps.get_containing_app_config(module)
            return config.label if config is not None else None
        frame = frame.f_back
    return None


def _vault(actor: Any, *, write: bool = False) -> SignatureVault:
    """The organization's vault: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    if actor is None:
        found = SignatureVault.objects.order_by("created_at").first()
        if found is None:
            raise NotFound()
        return found
    try:
        found = authorized_queryset(SignatureVault, user=actor, action="read").first()
    except PermissionDenied:
        raise NotFound() from None
    if found is None:
        raise NotFound()
    if not write:
        return found
    try:
        writable = authorized_queryset(SignatureVault, user=actor, action="update").filter(pk=found.pk).first()
    except PermissionDenied:
        writable = None
    if writable is None:
        raise Forbidden()
    return writable


def _writes(actor: Any, vault: SignatureVault) -> bool:
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    if actor is None:
        return False
    try:
        return authorized_queryset(SignatureVault, user=actor, action="update").filter(pk=vault.pk).exists()
    except PermissionDenied:
        return False


def _live_authorization(certificate: Certificate, now: datetime) -> Authorization | None:
    return (
        Authorization.objects.filter(certificate=certificate, status=Authorization.Status.ACTIVE, expires_at__gt=now)
        .order_by("-requested_at", "-sysid")
        .first()
    )


def certificate_info(row: Certificate, *, now: datetime | None = None) -> CertificateInfo:
    now = now or _now()
    live = _live_authorization(row, now) if row.kind == Certificate.Kind.CLOUD else None
    return CertificateInfo(
        sysid=row.sysid,
        kind=row.kind,
        provider=row.provider,
        status=row.status,
        holder_user_id=row.holder_user_id,
        alias=row.alias,
        subject_name=row.subject_name,
        issuer_name=row.issuer_name,
        serial_number=row.serial_number,
        fingerprint=row.fingerprint,
        not_before=row.not_before,
        not_after=row.not_after,
        expired=row.not_after is not None and row.not_after <= now,
        expiring=row.not_after is not None and now < row.not_after <= now + EXPIRY_NOTICE,
        authorized_until=live.expires_at if live is not None else None,
        authorization_id=live.sysid if live is not None else None,
        revision=row.revision,
    )


def authorization_info(row: Authorization, *, holder: bool) -> AuthorizationInfo:
    url = ""
    if holder and row.status == Authorization.Status.PENDING:
        url = _revealed(row.psc_url)
    return AuthorizationInfo(
        sysid=row.sysid,
        certificate_id=row.certificate_id,
        status=row.status,
        expires_at=row.expires_at,
        error=row.error,
        return_path=row.return_path,
        authorize_url=url,
        revision=row.revision,
    )


def _revealed(value: Any) -> str:
    """The plaintext of an ``AppSecretField`` value, or "" when empty."""
    return value.reveal() if value and not isinstance(value, str) else ""


def _holder(actor: Any, row: Certificate | Authorization) -> bool:
    return actor is not None and row.holder_user_id is not None and str(row.holder_user_id) == str(actor.pk)


def _certificate(actor: Any, certificate_id: object) -> Certificate:
    """A certificate of the vault the actor reads: its own in the cloud, or the clinic's when they change the vault."""
    identifier = as_uuid(certificate_id, field="certificate_id")
    vault = _vault(actor)
    row = Certificate.objects.filter(pk=identifier, vault=vault).first()
    if row is None:
        raise NotFound()
    if row.kind == Certificate.Kind.CLOUD and not _holder(actor, row):
        raise NotFound()
    if row.kind == Certificate.Kind.COMPANY and actor is not None and not _writes(actor, vault):
        raise NotFound()
    return row


def redirect_uri(organization_id: UUID) -> str:
    """The address the PSC returns to: the vault's page of the organization, absolute (``SKELETON_PUBLIC_URL``)."""
    from django.conf import settings
    from django.urls import reverse

    base = (getattr(settings, "SKELETON_PUBLIC_URL", "") or "").strip().rstrip("/")
    if not base.startswith("https://"):
        raise Unavailable()
    return base + reverse("med_signature:psc_return", args=(organization_id,))


def _return_path(value: object) -> str:
    if value in (None, ""):
        return ""
    if (
        not isinstance(value, str)
        or len(value) > 500
        or not value.startswith("/")
        or value.startswith("//")
        or "\\" in value
        or any(ch in value for ch in "\r\n\x00")
    ):
        raise InvalidInput({"return_url": [gettext("Use um caminho desta instância, começando por /.")]})
    return value


def _digests(values: object, algorithm: str = "sha256") -> tuple[str, ...]:
    if not isinstance(values, tuple) or not 1 <= len(values) <= MAX_DIGESTS:
        raise InvalidInput({"digests": [gettext("Informe de 1 a 50 resumos SHA-256.")]})
    pattern = _DIGESTS[algorithm]
    result = []
    for value in values:
        if not isinstance(value, str) or not pattern.match(value):
            raise InvalidInput({"digests": [gettext("Cada resumo é um SHA-256 em hexadecimal minúsculo.")]})
        result.append(value)
    return tuple(result)


def _usable(row: Certificate, now: datetime) -> None:
    if row.status != Certificate.Status.ACTIVE or not row.certificate_pem:
        raise Conflict("certificate_inactive")
    if row.not_after is None or row.not_after <= now:
        raise Conflict("certificate_expired")
    if row.not_before is not None and row.not_before > now:
        raise Conflict("certificate_not_yet_valid")


def _apply_facts(row: Certificate, found: certificates.CertificateFacts) -> None:
    row.subject_name = found.subject_name
    row.issuer_name = found.issuer_name
    row.serial_number = found.serial_number
    row.fingerprint = found.fingerprint
    row.not_before = found.not_before
    row.not_after = found.not_after
    row.certificate_pem = found.certificate_pem
    row.expiry_notified_at = None


def document_signature_info(row: DocumentSignature) -> DocumentSignatureInfo:
    return DocumentSignatureInfo(
        sysid=row.sysid,
        document_id=row.document_id,
        certificate_id=row.certificate_id,
        requested_by=row.requested_by,
        status=row.status,
        error=row.error,
        signed_document_id=row.signed_document_id,
        requested_at=row.requested_at,
        signed_at=row.signed_at,
        revision=row.revision,
    )


def _signing_certificate(actor: Any) -> tuple[Certificate | None, str]:
    """The actor's own certificate in the cloud to sign with, and why it cannot sign yet ("" when it can).

    Among the actor's accounts, one that signs now wins; otherwise the first, with its problem.
    """
    try:
        vault = _vault(actor)
    except NotFound:
        return None, "no_account"
    rows = list(
        Certificate.objects.filter(vault=vault, kind=Certificate.Kind.CLOUD, holder_user_id=actor.pk)
        .exclude(status=Certificate.Status.RETIRED)
        .order_by("created_at", "sysid")
    )
    if not rows:
        return None, "no_account"
    now = _now()
    found: list[tuple[Certificate, str]] = []
    for row in rows:
        if row.status == Certificate.Status.PENDING:
            # Linked but never authorized: the certificate comes from the PSC with the first session.
            found.append((row, "authorization_required"))
            continue
        try:
            _usable(row, now)
        except Conflict as error:
            found.append((row, error.code))
            continue
        if _live_authorization(row, now) is None:
            found.append((row, "authorization_required"))
            continue
        return row, ""
    order = ("authorization_required", "certificate_expired", "certificate_not_yet_valid", "certificate_inactive")
    found.sort(key=lambda pair: order.index(pair[1]) if pair[1] in order else len(order))
    return found[0]


def readable_document(actor: Any, document_id: object) -> Any:
    """The core's document the actor reads (``DocumentService.get``), or NotFound."""
    from skeleton.service_api.documents import DocumentService

    return DocumentService().get(actor=actor, document_id=as_uuid(document_id, field="document_id"))


def _record_usage(actor: Any, key: str, quantity: int) -> None:
    from skeleton.service_api.billing import BillingService

    try:
        BillingService().record_usage(actor=actor, meter=METER, idempotency_key=key, quantity=quantity)
    except Conflict as error:
        raise Conflict(error.code) from None


# ------------------------------------------------------------------------------------ service


# The idempotency key of a signature asked from a record's panel: the record's kind, its PDF and the attempt.
KEY_PREFIX = {"report": "laudo", "encounter": "atendimento", "document": "documento"}


def _record(actor: Any, kind: str, record_id: Any) -> tuple[Any, bool, list[Any]]:
    """The header of a sealed record of the Prontuário, whether it was replaced, and its PDFs (by ``RecordsService``).

    A draft is ``NotFound``: it has nothing to sign.
    """
    from applications.med_records.service_api import RecordsService

    records = RecordsService()
    if kind == "report":
        header = records.report(actor=actor, report_id=as_uuid(record_id, field="report_id")).header
        sealed, replaced = header.issued, header.status == "replaced"
        pdfs = records.report_pdfs(actor=actor, report_id=header.sysid) if sealed else ()
    elif kind == "encounter":
        header = records.encounter(actor=actor, encounter_id=as_uuid(record_id, field="encounter_id")).header
        sealed, replaced = header.signed, False
        pdfs = records.encounter_pdfs(actor=actor, encounter_id=header.sysid) if sealed else ()
    else:
        header = records.document(actor=actor, document_id=as_uuid(record_id, field="document_id")).header
        sealed, replaced = header.issued, bool(header.replaced_by_code)
        pdfs = records.document_pdfs(actor=actor, document_id=header.sysid) if sealed else ()
    if not sealed:
        raise NotFound()
    return header, replaced, list(pdfs)


def _record_signing(actor: Any, kind: str, record_id: Any) -> RecordSigning:
    """Where the signature of a sealed record stands for the actor (#160, #97); see ``RecordSigning``."""
    from django.db.models import Q

    from skeleton.service_api.documents import DocumentService

    header, replaced, items = _record(actor, kind, record_id)
    documents = DocumentService()
    pdfs = [documents.get(actor=actor, document_id=item.sysid) for item in items]
    identifiers = [item.sysid for item in pdfs]
    rows = list(
        DocumentSignature.objects.filter(
            Q(document_id__in=identifiers) | Q(signed_document_id__in=identifiers)
        ).order_by("-requested_at", "sysid")
    )
    signatures = tuple(document_signature_info(row) for row in rows)
    author = header.author_id == actor.pk
    target = next(
        (item for item in pdfs if item.derived_from is None and item.state == "available" and item.sha256), None
    )

    def answer(state: str, certificate: Certificate | None = None) -> RecordSigning:
        return RecordSigning(
            kind=kind,
            record_id=header.sysid,
            state=state,
            author=author,
            replaced_by_code=getattr(header, "replaced_by_code", ""),
            certificate_id=certificate.sysid if certificate is not None else None,
            certificate_not_after=certificate.not_after if certificate is not None else None,
            document_id=target.sysid if target is not None and state == "signable" else None,
            signatures=signatures,
        )

    own = [row for row in rows if row.requested_by == actor.pk]
    if any(row.status == DocumentSignature.Status.SIGNED for row in own):
        return answer("signed")
    if any(row.status == DocumentSignature.Status.PENDING for row in own):
        return answer("signing")
    if replaced:
        return answer("replaced")
    if not author:
        return answer("not_author")
    certificate, problem = _signing_certificate(actor)
    if problem:
        return answer(problem, certificate)
    if target is None:
        return answer("no_pdf", certificate)
    return answer("signable", certificate)


class SignatureService(ServiceAPI):
    """The certificate vault: the professional's authorization at the PSC and the clinic's A1."""

    app_label = APP_LABEL

    # ---------------------------------------------------------------- vault

    @service_method(read_only=False, since="0.1.0")
    def setup(self, *, actor: Any, reader_group_ids: tuple[UUID, ...] = (), idempotency_key: str) -> VaultInfo:
        """Create the organization's vault and let groups read it (to link and use their own certificate).

        Autorização: a capacidade ``access.manage`` e ``create`` na tabela do cofre.
        Erros: Forbidden; InvalidInput para chave ou grupos inválidos; Conflict("already_set_up") se
        já existe um cofre criado com outra chave.
        Efeitos: cria o cofre e concede leitura aos grupos. A mesma chave devolve o já criado.
        """
        from skeleton.access.policies import has_table_permission
        from skeleton.service_api.access import AccessService
        from skeleton.tenancy.context import current_context

        _key(idempotency_key)
        if not isinstance(reader_group_ids, tuple) or len(reader_group_ids) > 20:
            raise InvalidInput({"reader_group_ids": [gettext("Informe até 20 grupos.")]})
        groups = list(dict.fromkeys(as_uuid(item, field="reader_group_ids") for item in reader_group_ids))
        access = AccessService()
        if "access.manage" not in access.capabilities(actor=actor):
            raise Forbidden()
        if not has_table_permission(SignatureVault, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-signature:vault:{organization}:{idempotency_key}")
        existing = SignatureVault.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up")
            return VaultInfo(existing.sysid, existing.name, True, existing.revision)
        vault = SignatureVault(
            sysid=sysid,
            organization_id=organization,
            owner_id=actor.pk,
            visibility="private",
            name=gettext("Assinatura digital"),
        )
        vault.save()
        for group in groups:
            access.grant_record_access(
                actor=actor, table_key=VAULT_TABLE, record_id=vault.pk, action="read", group_id=group
            )
        return VaultInfo(vault.sysid, vault.name, True, vault.revision)

    @service_method(read_only=True, since="0.1.0")
    def vault(self, *, actor: Any) -> VaultInfo:
        """The organization's vault, and whether the actor changes it.

        Autorização: leitura do cofre.
        Erros: NotFound sem cofre legível (inclusive antes do ``setup``).
        Efeitos: nenhum.
        """
        found = _vault(actor)
        return VaultInfo(found.sysid, found.name, _writes(actor, found), found.revision)

    @service_method(read_only=True, since="0.1.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has the vault, for the clinic setup assistant.

        Autorização: nenhuma além do contexto (só diz se existe).
        Erros: nenhum além do contrato.
        Efeitos: nenhum.
        """
        return SignatureVault.objects.exists()

    # ---------------------------------------------------------------- certificates

    @service_method(read_only=True, since="0.1.0", allow_system=True)
    def certificates(self, *, actor: Any) -> tuple[CertificateInfo, ...]:
        """The certificates the actor may use: their own in the cloud, and the clinic's A1 when they change the vault.

        Autorização: leitura do cofre. Em ``system_context`` (``actor=None``), só os A1 da clínica.
        Erros: NotFound sem cofre legível.
        Efeitos: nenhum. Os retirados não aparecem.
        """
        vault = _vault(actor)
        rows = Certificate.objects.filter(vault=vault).exclude(status=Certificate.Status.RETIRED)
        if actor is None:
            rows = rows.filter(kind=Certificate.Kind.COMPANY)
        elif _writes(actor, vault):
            rows = rows.filter(kind=Certificate.Kind.COMPANY) | rows.filter(
                kind=Certificate.Kind.CLOUD, holder_user_id=actor.pk
            )
        else:
            rows = rows.filter(kind=Certificate.Kind.CLOUD, holder_user_id=actor.pk)
        now = _now()
        return tuple(certificate_info(row, now=now) for row in rows.order_by("kind", "created_at", "sysid"))

    @service_method(read_only=False, since="0.1.0")
    def link_account(self, *, actor: Any, provider: str, idempotency_key: str) -> CertificateInfo:
        """Link the actor's account at a PSC: the certificate comes from the PSC at the first authorization.

        Autorização: leitura do cofre; a conta é sempre do próprio ator.
        Erros: NotFound sem cofre; InvalidInput para PSC desconhecido ou chave inválida;
        Conflict("account_exists") se o ator já tem conta ativa nesse PSC.
        Efeitos: cria o certificado em nuvem ``pending``. A mesma chave devolve o já criado.
        """
        _key(idempotency_key)
        if provider not in backends.PROVIDERS:
            raise InvalidInput({"provider": [gettext("Escolha um dos provedores de certificado em nuvem.")]})
        vault = _vault(actor)
        from skeleton.tenancy.context import current_context

        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-signature:account:{organization}:{actor.pk}:{idempotency_key}")
        existing = Certificate.objects.filter(pk=sysid).first()
        if existing is not None:
            return certificate_info(existing)
        live = Certificate.objects.filter(
            vault=vault, kind=Certificate.Kind.CLOUD, holder_user_id=actor.pk, provider=provider
        ).exclude(status=Certificate.Status.RETIRED)
        if live.exists():
            raise Conflict("account_exists")
        row = Certificate(
            sysid=sysid,
            organization_id=organization,
            vault=vault,
            kind=Certificate.Kind.CLOUD,
            provider=provider,
            holder_user_id=actor.pk,
        )
        try:
            with transaction.atomic():
                row.save()
        except IntegrityError:
            raise Conflict("account_exists") from None
        return certificate_info(row)

    @service_method(read_only=False, since="0.1.0")
    def register_company_certificate(
        self, *, actor: Any, pfx_base64: str, password: str, idempotency_key: str
    ) -> CertificateInfo:
        """Register the clinic's A1 (e-CNPJ) from its ``.pfx``: only the key and the chain are kept, ciphered.

        Autorização: alteração do cofre (o administrador).
        Erros: NotFound sem cofre; Forbidden só com leitura; InvalidInput com o motivo
        (``certificates.ERRORS``: arquivo inválido, senha errada, certificado de pessoa física,
        vencido, cadeia quebrada); Conflict("stale_revision") não se aplica.
        Efeitos: grava o certificado ativo com a chave privada no campo cifrado e retira o A1
        anterior. O arquivo e a senha nunca são gravados nem devolvidos. O mesmo certificado de
        novo devolve o já gravado.
        """
        _key(idempotency_key)
        vault = _vault(actor, write=True)
        if not isinstance(pfx_base64, str) or not isinstance(password, str) or len(password) > 200:
            raise InvalidInput({"pfx": [gettext("Envie o arquivo .pfx e a senha.")]})
        try:
            data = base64.b64decode(pfx_base64, validate=True)
        except (binascii.Error, ValueError):
            raise InvalidInput({"pfx": [gettext("O arquivo não é um certificado .pfx.")]}) from None
        now = _now()
        try:
            opened = certificates.open_a1(data, password, now=now)
        except certificates.CertificateError as error:
            field = "password" if error.code == "wrong_password" else "pfx"
            raise InvalidInput({field: [str(A1_ERRORS[error.code])]}) from None
        current = Certificate.objects.filter(
            vault=vault, kind=Certificate.Kind.COMPANY, fingerprint=opened.facts.fingerprint
        ).exclude(status=Certificate.Status.RETIRED)
        if current.exists():
            return certificate_info(current.first(), now=now)
        row = Certificate(
            organization_id=vault.organization_id,
            vault=vault,
            kind=Certificate.Kind.COMPANY,
            provider="a1",
            status=Certificate.Status.ACTIVE,
            chain_pem=opened.chain_pem,
            private_key=opened.private_key_pem,
        )
        _apply_facts(row, opened.facts)
        for previous in Certificate.objects.filter(
            vault=vault, kind=Certificate.Kind.COMPANY, status=Certificate.Status.ACTIVE
        ):
            previous.status = Certificate.Status.RETIRED
            previous.private_key = ""
            previous.save()
        row.save()
        return certificate_info(row, now=now)

    @service_method(read_only=False, since="0.1.0")
    def retire_certificate(self, *, actor: Any, certificate_id: UUID, expected_revision: int) -> CertificateInfo:
        """Stop using a certificate: the holder's account at the PSC, or the clinic's A1 (by who changes the vault).

        Autorização: o titular, no certificado em nuvem; alteração do cofre, no A1.
        Erros: NotFound para certificado que o ator não usa; Conflict("stale_revision").
        Efeitos: o certificado fica retirado, a chave do A1 é apagada do campo cifrado e as
        autorizações vivas terminam, com o token apagado. Nada é excluído.
        """
        row = _certificate(actor, certificate_id)
        _revision(row, expected_revision)
        if row.status == Certificate.Status.RETIRED:
            return certificate_info(row)
        row.status = Certificate.Status.RETIRED
        row.private_key = ""
        row.save()
        for live in Authorization.objects.filter(certificate=row).exclude(
            status__in=(Authorization.Status.FAILED, Authorization.Status.ENDED)
        ):
            _end(live, "retired")
        return certificate_info(row)

    @service_method(read_only=True, since="0.1.0", allow_system=True)
    def certificate_chain(self, *, actor: Any, certificate_id: UUID) -> CertificateChain:
        """The certificate and its chain, to build the PAdES (#96); never the key.

        Autorização: o titular, no certificado em nuvem; o sistema ou quem altera o cofre, no A1.
        Erros: NotFound para certificado que o ator não usa; Conflict("certificate_inactive") antes
        da primeira autorização ou depois de retirado.
        Efeitos: nenhum.
        """
        row = _certificate(actor, certificate_id)
        if row.kind == Certificate.Kind.CLOUD and actor is None:
            raise NotFound()
        if row.status != Certificate.Status.ACTIVE or not row.certificate_pem:
            raise Conflict("certificate_inactive")
        return CertificateChain(certificate=row.certificate_pem, chain=certificates.split_pem(row.chain_pem))

    # ---------------------------------------------------------------- authorization at the PSC

    @service_method(read_only=False, since="0.1.0")
    def authorize_url(
        self, *, actor: Any, certificate_id: UUID, return_url: str = "", lifetime: int = MAX_LIFETIME
    ) -> AuthorizationInfo:
        """Start the holder's authorization at the PSC (``signature_session``, PKCE), for ``lifetime`` seconds.

        The address of the PSC needs the platform's client id, an instance secret read only by a job:
        the authorization starts ``preparing`` and a job makes it ``pending`` with ``authorize_url``,
        which ``authorization`` gives to the holder. The screen follows it and sends the professional
        there. The life is between 5 minutes and 12 hours (``docs/adr.md``).
        Autorização: só o titular do certificado em nuvem, com leitura do cofre.
        Erros: NotFound para certificado que não é do ator; InvalidInput para duração ou caminho de
        volta inválidos; Conflict("certificate_retired"); Unavailable sem endereço público.
        Efeitos: grava a autorização e um job que prepara o endereço; encerra a que estava pendente.
        """
        row = _certificate(actor, certificate_id)
        if row.kind != Certificate.Kind.CLOUD:
            raise NotFound()
        if row.status == Certificate.Status.RETIRED:
            raise Conflict("certificate_retired")
        if type(lifetime) is not int or not MIN_LIFETIME <= lifetime <= MAX_LIFETIME:
            raise InvalidInput({"lifetime": [gettext("Escolha de 5 minutos a 12 horas.")]})
        path = _return_path(return_url)
        redirect_uri(row.organization_id)
        for waiting in Authorization.objects.filter(
            certificate=row, status__in=(Authorization.Status.PREPARING, Authorization.Status.PENDING)
        ):
            _end(waiting, "replaced")
        authorization = Authorization(
            organization_id=row.organization_id,
            vault_id=row.vault_id,
            certificate=row,
            holder_user_id=row.holder_user_id,
            status=Authorization.Status.PREPARING,
            state_digest=f"preparing:{uuid.uuid4().hex}",
            lifetime_seconds=lifetime,
            return_path=path,
            requested_at=_now(),
        )
        authorization.save()
        from skeleton.service_api.jobs import JobService

        JobService().enqueue(
            actor=actor,
            job_type=PREPARE_JOB,
            payload=(("authorization_id", str(authorization.sysid)),),
            idempotency_key=f"prepare:{authorization.sysid}",
        )
        return authorization_info(authorization, holder=True)

    @service_method(read_only=True, since="0.1.0")
    def authorization(self, *, actor: Any, authorization_id: UUID) -> AuthorizationInfo:
        """One authorization of the actor, with the PSC's address while it waits for the professional.

        Autorização: só o titular.
        Erros: NotFound para autorização de outra pessoa ou desconhecida.
        Efeitos: nenhum.
        """
        identifier = as_uuid(authorization_id, field="authorization_id")
        _vault(actor)
        row = Authorization.objects.filter(pk=identifier).first()
        if row is None or not _holder(actor, row):
            raise NotFound()
        return authorization_info(row, holder=True)

    @service_method(read_only=False, since="0.1.0")
    def complete_authorization(self, *, actor: Any, state: str, code: str = "", error: str = "") -> AuthorizationInfo:
        """Close the authorization on the PSC's return: keep the code for the job that exchanges it.

        ``state`` finds the authorization; only its holder's return is accepted, and only once. An
        ``error`` from the PSC (the professional did not authorize) closes it as ``denied``.
        Autorização: só o titular, com leitura do cofre.
        Erros: NotFound para ``state`` desconhecido, de outra pessoa ou já usado; InvalidInput sem código.
        Efeitos: grava o código cifrado e um job que troca o código pelo token, ou encerra a autorização.
        """
        _vault(actor)
        if not isinstance(state, str) or not 20 <= len(state) <= 200:
            raise NotFound()
        digest = hashlib.sha256(state.encode("utf-8")).hexdigest()
        row = Authorization.objects.select_for_update().filter(state_digest=digest).first()
        if row is None or not _holder(actor, row) or row.status != Authorization.Status.PENDING:
            raise NotFound()
        if error:
            row.status = Authorization.Status.FAILED
            row.error = "denied"
            row.code = ""
            row.code_verifier = ""
            row.psc_url = ""
            row.save()
            return authorization_info(row, holder=True)
        if not isinstance(code, str) or not 1 <= len(code) <= 2000:
            raise InvalidInput({"code": [gettext("O provedor não devolveu o código da autorização.")]})
        row.code = code
        row.psc_url = ""
        row.status = Authorization.Status.EXCHANGING
        row.save()
        from skeleton.service_api.jobs import JobService

        JobService().enqueue(
            actor=actor,
            job_type=EXCHANGE_JOB,
            payload=(("authorization_id", str(row.sysid)),),
            idempotency_key=f"exchange:{row.sysid}",
        )
        return authorization_info(row, holder=True)

    @service_method(read_only=False, since="0.1.0")
    def end_authorization(self, *, actor: Any, authorization_id: UUID) -> AuthorizationInfo:
        """End the holder's session before its time: the token is erased and nothing more is signed with it.

        Autorização: só o titular.
        Erros: NotFound para autorização de outra pessoa.
        Efeitos: a autorização fica encerrada e o token apagado.
        """
        identifier = as_uuid(authorization_id, field="authorization_id")
        _vault(actor)
        row = Authorization.objects.filter(pk=identifier).first()
        if row is None or not _holder(actor, row):
            raise NotFound()
        if row.status not in (Authorization.Status.FAILED, Authorization.Status.ENDED):
            _end(row, "ended_by_holder")
        return authorization_info(row, holder=True)

    # ---------------------------------------------------------------- signing

    @service_method(read_only=False, since="0.1.0", allow_system=True)
    def sign_digests(
        self,
        *,
        actor: Any,
        certificate_id: UUID,
        digests: tuple[str, ...],
        purpose: str,
        idempotency_key: str,
        algorithm: str = "sha256",
    ) -> tuple[SignedDigest, ...]:
        """Sign SHA-256 digests (1 to 50) with a certificate of the vault: the RAW signature of each one.

        ``algorithm="sha1"`` (desde 0.4.0, #9) assina resumos SHA-1, só com o A1 e só para o
        sistema numa app de ``A1_APPS``: a XMLDSig RSA-SHA1 da NFS-e nacional.

        ``purpose`` names what is signed, as ``<app>.<kind>`` (``med_records.encounter``); it goes to
        the audit and to the PSC's screen, never a patient's data. Call it from a job: the PSC is
        reached by ``OutboundService``, which refuses a request.
        Autorização: no certificado em nuvem, só o titular, com autorização viva; no A1, só o
        sistema (``actor=None``) numa app de ``A1_APPS``.
        Erros: NotFound para certificado que o ator não usa; Forbidden para o A1 fora do sistema ou
        de outra app, e dentro de uma requisição; InvalidInput para resumos, finalidade ou chave;
        Conflict ``certificate_expired``, ``certificate_inactive``, ``authorization_required``
        (sem sessão viva no PSC), ``idempotency_mismatch`` ou ``quota_exceeded``; Unavailable
        quando o PSC não responde (o job tenta de novo).
        Efeitos: uma ``SignatureUse`` por resumo e o consumo do medidor ``med_signature.signature``.
        A mesma chave com os mesmos resumos devolve as mesmas assinaturas, sem nova chamada.
        """
        if algorithm not in _DIGESTS:
            raise InvalidInput({"algorithm": [gettext("Use sha256 ou sha1.")]})
        if algorithm != "sha256" and actor is not None:
            raise Forbidden()
        values = _digests(digests, algorithm)
        key = _key(idempotency_key)
        if not isinstance(purpose, str) or not _PURPOSE.match(purpose):
            raise InvalidInput({"purpose": [gettext("Use a finalidade como <app>.<tipo>.")]})
        caller = calling_app() or ""
        identifier = as_uuid(certificate_id, field="certificate_id")
        if actor is None:
            vault = _vault(None)
            row = Certificate.objects.filter(pk=identifier, vault=vault).first()
            if row is None or row.kind != Certificate.Kind.COMPANY:
                raise NotFound()
            if caller not in A1_APPS:
                raise Forbidden()
        else:
            row = _certificate(actor, identifier)
            if row.kind != Certificate.Kind.CLOUD:
                raise Forbidden()
        done = list(SignatureUse.objects.filter(certificate=row, idempotency_key=key).order_by("position"))
        if done:
            if tuple(item.digest for item in done) != values:
                raise Conflict("idempotency_mismatch")
            return tuple(SignedDigest(item.digest, item.signature) for item in done)
        now = _now()
        _usable(row, now)
        authorization = None
        if row.kind == Certificate.Kind.COMPANY:
            secret = row.private_key
            if not secret or isinstance(secret, str):
                raise Conflict("certificate_inactive")
            pem = secret.reveal()
            signatures = [certificates.sign_raw(pem, bytes.fromhex(value), algorithm) for value in values]
        else:
            authorization = _live_authorization(row, now)
            if authorization is None or not authorization.access_token:
                raise Conflict("authorization_required")
            signatures = _sign_at_psc(row, authorization, values, purpose)
        for value, signature in zip(values, signatures, strict=True):
            if not certificates.verify_raw(row.certificate_pem, bytes.fromhex(value), signature, algorithm):
                raise Unavailable()
        _record_usage(actor, f"{row.sysid}:{key}", len(values))
        for position, (value, signature) in enumerate(zip(values, signatures, strict=True)):
            SignatureUse(
                organization_id=row.organization_id,
                vault_id=row.vault_id,
                certificate=row,
                authorization=authorization,
                requested_by=actor.pk if actor is not None else None,
                caller_app=caller[:100],
                purpose=purpose,
                idempotency_key=key,
                position=position,
                digest=value,
                signature=signature,
            ).save()
        return tuple(SignedDigest(value, signature) for value, signature in zip(values, signatures, strict=True))

    @service_method(read_only=True, since="0.4.0", allow_system=True)
    def tls_identity(self, *, actor: Any, certificate_id: UUID) -> TlsIdentity:
        """The clinic's A1 for mutual TLS with a government service (#9): the chain and the key.

        For the job of an app of ``A1_APPS`` that calls ``OutboundService`` with a client
        certificate (the national NFS-e issuer); the caller keeps it only in memory, for the call.
        Autorização: só o sistema (``actor=None``) numa app de ``A1_APPS``.
        Erros: NotFound para certificado que não é o A1 do cofre; Forbidden para uma pessoa ou
        outra app; Conflict ``certificate_inactive``, ``certificate_expired`` ou
        ``certificate_not_yet_valid``.
        Efeitos: nenhum gravado; a chave nunca vai a log, evento ou erro.
        """
        if actor is not None or calling_app() not in A1_APPS:
            raise Forbidden()
        identifier = as_uuid(certificate_id, field="certificate_id")
        vault = _vault(None)
        row = Certificate.objects.filter(pk=identifier, vault=vault).first()
        if row is None or row.kind != Certificate.Kind.COMPANY:
            raise NotFound()
        _usable(row, _now())
        secret = row.private_key
        if not secret or isinstance(secret, str):
            raise Conflict("certificate_inactive")
        return TlsIdentity(row.certificate_pem + row.chain_pem, secret.reveal())

    @service_method(read_only=False, since="0.1.0")
    def sign_document(
        self, *, actor: Any, certificate_id: UUID, document_id: UUID, idempotency_key: str
    ) -> DocumentSignatureInfo:
        """Ask the PAdES signature of a document of the core with the actor's certificate in the cloud.

        A job, as the actor, reads the sealed PDF, signs it at the PSC (``sign_digests``) and keeps the
        signed PDF as a document of the core derived from the original, on the same record.
        Autorização: o titular do certificado em nuvem, que lê o documento (``DocumentService.get``).
        Erros: NotFound para certificado ou documento que o ator não usa ou não lê; Forbidden para o A1
        da clínica; InvalidInput para a chave; Conflict ``document_unavailable`` (documento ainda não
        disponível), ``certificate_inactive``, ``certificate_expired``, ``authorization_required``
        (sem sessão viva no PSC) ou ``idempotency_mismatch``.
        Efeitos: uma ``DocumentSignature`` pendente e o job ``med_signature.sign_document``. A mesma
        chave devolve a mesma assinatura.
        """
        key = _key(idempotency_key)
        row = _certificate(actor, certificate_id)
        if row.kind != Certificate.Kind.CLOUD:
            raise Forbidden()
        document = readable_document(actor, document_id)
        done = DocumentSignature.objects.filter(requested_by=actor.pk, idempotency_key=key).first()
        if done is not None:
            if done.document_id != document.sysid or done.certificate_id != row.sysid:
                raise Conflict("idempotency_mismatch")
            return document_signature_info(done)
        if document.state != "available" or not document.sha256:
            raise Conflict("document_unavailable")
        now = _now()
        _usable(row, now)
        if _live_authorization(row, now) is None:
            raise Conflict("authorization_required")
        signature = DocumentSignature(
            organization_id=row.organization_id,
            vault_id=row.vault_id,
            certificate=row,
            requested_by=actor.pk,
            idempotency_key=key,
            document_id=document.sysid,
            original_sha256=document.sha256,
            requested_at=now,
        )
        signature.save()
        from skeleton.service_api.jobs import JobService

        JobService().enqueue(
            actor=actor,
            job_type=SIGN_DOCUMENT_JOB,
            payload=(("signature_id", str(signature.sysid)),),
            idempotency_key=f"sign:{signature.sysid}",
        )
        return document_signature_info(signature)

    @service_method(read_only=True, since="0.1.0")
    def document_signature(self, *, actor: Any, signature_id: UUID) -> DocumentSignatureInfo:
        """One signature the actor asked, to follow the job.

        Autorização: só quem pediu.
        Erros: NotFound.
        """
        identifier = as_uuid(signature_id, field="signature_id")
        row = DocumentSignature.objects.filter(pk=identifier, requested_by=actor.pk).first()
        if row is None:
            raise NotFound()
        return document_signature_info(row)

    @service_method(read_only=True, since="0.1.0")
    def document_signatures(self, *, actor: Any, document_id: UUID) -> tuple[DocumentSignatureInfo, ...]:
        """The signatures of a document of the core, original or signed, most recent first.

        Autorização: quem lê o documento (``DocumentService.get``).
        Erros: NotFound para documento que o ator não lê.
        """
        from django.db.models import Q

        document = readable_document(actor, document_id)
        rows = DocumentSignature.objects.filter(
            Q(document_id=document.sysid) | Q(signed_document_id=document.sysid)
        ).order_by("-requested_at", "sysid")
        return tuple(document_signature_info(row) for row in rows)

    @service_method(read_only=True, since="0.1.0")
    def report_signing(self, *, actor: Any, report_id: UUID) -> RecordSigning:
        """Where the signature of an issued exam report of the Prontuário stands for the actor (#160).

        The report and its PDFs are read through ``RecordsService``; the PDF to sign is the most recent
        available original (not a signed one). Only the report's author (the executante) signs.
        Autorização: leitura do laudo (``RecordsService.report``); a situação do cofre é só a do ator.
        Erros: NotFound para laudo inexistente, ilegível ou rascunho.
        Efeitos: nenhum além da leitura do laudo na trilha do prontuário, que a página do laudo já registra.
        """
        return _record_signing(actor, "report", report_id)

    @service_method(read_only=True, since="0.1.0")
    def encounter_signing(self, *, actor: Any, encounter_id: UUID) -> RecordSigning:
        """Where the signature of a signed encounter of the Prontuário stands for the actor (#97).

        As ``report_signing``, for the encounter and its PDFs (``RecordsService.encounter_pdfs``): only
        the encounter's author signs. An encounter is never replaced (a correction is an addendum).
        Autorização: leitura do atendimento (``RecordsService.encounter``); a situação do cofre é só a do ator.
        Erros: NotFound para atendimento inexistente, ilegível ou rascunho.
        Efeitos: nenhum além da leitura do atendimento na trilha, que a página do atendimento já registra.
        """
        return _record_signing(actor, "encounter", encounter_id)

    @service_method(read_only=True, since="0.1.0")
    def document_signing(self, *, actor: Any, document_id: UUID) -> RecordSigning:
        """Where the signature of an issued clinical document of the Prontuário stands for the actor (#97).

        As ``report_signing``, for the document (prescription, certificate, request, statement) and its
        PDFs (``RecordsService.document_pdfs``): only the document's author signs; a replaced document is
        not signed any more.
        Autorização: leitura do documento (``RecordsService.document``); a situação do cofre é só a do ator.
        Erros: NotFound para documento inexistente, ilegível ou rascunho.
        Efeitos: nenhum além da leitura do documento na trilha, que a página do documento já registra.
        """
        return _record_signing(actor, "document", document_id)

    @service_method(read_only=False, since="0.1.0")
    def sign_report(self, *, actor: Any, report_id: UUID) -> DocumentSignatureInfo:
        """Sign the PDF of an issued exam report with the author's certificate in the cloud (#160).

        The PDF is the one ``report_signing`` names (``sign_document`` does the rest). Asking again
        while the signature is on its way gives the same one; after a failure, a new one.
        Autorização: o autor do laudo (o executante), que lê o laudo e tem o próprio certificado em nuvem.
        Erros: NotFound para laudo ilegível; Forbidden("not_author") para quem não é o autor; Conflict
        com o ``state`` de ``report_signing`` quando não dá para assinar (``replaced``, ``no_account``,
        ``certificate_expired``, ``authorization_required``, ``no_pdf``…) ou ``already_signed``.
        Efeitos: os de ``sign_document``.
        """
        return self._sign_record(actor, self.report_signing(actor=actor, report_id=report_id))

    @service_method(read_only=False, since="0.1.0")
    def sign_encounter(self, *, actor: Any, encounter_id: UUID) -> DocumentSignatureInfo:
        """Sign the PDF of a signed encounter with the author's certificate in the cloud (#97).

        As ``sign_report``, with the PDF ``encounter_signing`` names.
        Autorização: o autor do atendimento, que o lê e tem o próprio certificado em nuvem.
        Erros: NotFound para atendimento ilegível; Forbidden("not_author"); Conflict com o ``state`` de
        ``encounter_signing`` quando não dá para assinar ou ``already_signed``.
        Efeitos: os de ``sign_document``.
        """
        return self._sign_record(actor, self.encounter_signing(actor=actor, encounter_id=encounter_id))

    @service_method(read_only=False, since="0.1.0")
    def sign_clinical_document(self, *, actor: Any, document_id: UUID) -> DocumentSignatureInfo:
        """Sign the PDF of an issued clinical document with the author's certificate in the cloud (#97).

        As ``sign_report``, with the PDF ``document_signing`` names (``document_id`` is the Prontuário's
        document, not a document of the core: that one is ``sign_document``'s).
        Autorização: o autor do documento, que o lê e tem o próprio certificado em nuvem.
        Erros: NotFound para documento ilegível; Forbidden("not_author"); Conflict com o ``state`` de
        ``document_signing`` quando não dá para assinar (``replaced``, ``no_pdf``…) ou ``already_signed``.
        Efeitos: os de ``sign_document``.
        """
        return self._sign_record(actor, self.document_signing(actor=actor, document_id=document_id))

    def _sign_record(self, actor: Any, situation: RecordSigning) -> DocumentSignatureInfo:
        if situation.state == "signing":
            mine = [item for item in situation.signatures if item.requested_by == actor.pk and item.status == "pending"]
            return mine[0]
        if situation.state == "signed":
            raise Conflict("already_signed")
        if situation.state == "not_author":
            raise Forbidden("not_author")
        if situation.state != "signable":
            raise Conflict(situation.state)
        failed = DocumentSignature.objects.filter(
            requested_by=actor.pk, document_id=situation.document_id, status=DocumentSignature.Status.FAILED
        ).count()
        return self.sign_document(
            actor=actor,
            certificate_id=situation.certificate_id,
            document_id=situation.document_id,
            idempotency_key=f"{KEY_PREFIX[situation.kind]}-{situation.document_id}-{failed + 1}",
        )


def _sign_at_psc(row: Certificate, authorization: Authorization, values: tuple[str, ...], purpose: str) -> list[str]:
    backend = backends.backend_for(row.provider)
    if backend is None:
        raise Conflict("certificate_inactive")
    hashes = tuple(
        backends.HashToSign(id=str(position), alias=f"{purpose} {position + 1}"[:100], digest=bytes.fromhex(value))
        for position, value in enumerate(values)
    )
    try:
        signed = backend.sign(access_token=authorization.access_token.reveal(), alias=row.alias, hashes=hashes)
    except backends.PscError as error:
        if error.code == "unauthorized":
            # The PSC no longer takes the token. The call is rolled back with the Conflict, so the
            # authorization ends when the holder authorizes again (``exchange_job``) or at its time.
            raise Conflict("authorization_required") from None
        raise Unavailable() from None
    return [signed[item.id] for item in hashes]


def _end(row: Authorization, reason: str) -> None:
    row.status = (
        Authorization.Status.ENDED if row.status == Authorization.Status.ACTIVE else Authorization.Status.FAILED
    )
    row.error = reason[:40]
    row.access_token = ""
    row.code = ""
    row.code_verifier = ""
    row.psc_url = ""
    row.save()


A1_ERRORS = {
    "invalid_file": gettext_lazy("O arquivo não é um certificado .pfx."),
    "wrong_password": gettext_lazy("A senha não abre este certificado."),
    "no_private_key": gettext_lazy("O arquivo não tem a chave privada do certificado."),
    "not_rsa": gettext_lazy("O certificado não usa chave RSA."),
    "key_mismatch": gettext_lazy("A chave privada não é a deste certificado."),
    "not_company": gettext_lazy("Envie o A1 da clínica (e-CNPJ). Certificado de pessoa física não é aceito."),
    "expired": gettext_lazy("O certificado está vencido."),
    "not_yet_valid": gettext_lazy("O certificado ainda não começou a valer."),
    "broken_chain": gettext_lazy("A cadeia do certificado não confere."),
    "invalid_certificate": gettext_lazy("O certificado é inválido."),
}
