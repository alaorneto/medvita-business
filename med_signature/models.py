"""Tables of the Digital signature app: the vault (container), its certificates, the authorizations and the uses.

The vault is the app's only container, one per organization; everything else derives from it
(``access_parent``). Who may *use* a certificate is decided by the service, never by the table
permission: a professional's certificate only by its holder, the clinic's A1 only by the system.

Nothing here keeps the ``.pfx`` file or its password. The A1's private key (PKCS#8) and the tokens
of the PSC are ``AppSecretField`` columns: ciphertext on the apps' keyring of the deployment, with
the key outside the database, rotated by ``rotate_encryption_keys`` (alaorneto/skeleton#1341).
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SecuredRecord
from skeleton.service_api.app_secrets import AppSecretField


class SignatureVault(SecuredRecord):
    """The certificates of the organization: one vault per organization, made by the setup."""

    name = models.CharField(max_length=120)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class Certificate(OrganizationRecord):
    """One certificate of the vault: a professional's in the cloud (PSC) or the clinic's A1 (e-CNPJ).

    ``cloud``: the professional (``holder_user_id``) linked an account at a PSC (``provider``); the
    certificate itself stays at the PSC, and the public part is copied here after each authorization
    (``certificate-discovery``). ``company``: the clinic's A1, whose private key is ``private_key``.
    The public part (``certificate_pem`` and ``chain_pem``) is not secret; the holder's CPF or CNPJ
    is read from the certificate when needed, never kept in a column.
    """

    class Kind(models.TextChoices):
        CLOUD = "cloud", gettext_lazy("Certificado em nuvem do profissional")
        COMPANY = "company", gettext_lazy("A1 da clínica")

    class Status(models.TextChoices):
        PENDING = "pending", gettext_lazy("Aguardando a primeira autorização")
        ACTIVE = "active", gettext_lazy("Em uso")
        RETIRED = "retired", gettext_lazy("Retirado")

    vault = models.ForeignKey(SignatureVault, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    provider = models.CharField(max_length=40)
    holder_user_id = models.UUIDField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    alias = models.CharField(max_length=200, blank=True)
    subject_name = models.CharField(max_length=200, blank=True)
    issuer_name = models.CharField(max_length=200, blank=True)
    serial_number = models.CharField(max_length=80, blank=True)
    fingerprint = models.CharField(max_length=64, blank=True)
    not_before = models.DateTimeField(null=True, blank=True)
    not_after = models.DateTimeField(null=True, blank=True)
    certificate_pem = models.TextField(blank=True)
    chain_pem = models.TextField(blank=True)
    private_key = AppSecretField(blank=True, default="")
    expiry_notified_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = ("vault_id", "kind", "provider", "holder_user_id")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(
                condition=(Q(kind="cloud") & Q(holder_user_id__isnull=False))
                | (Q(kind="company") & Q(holder_user_id__isnull=True)),
                name="med_signature_holder_by_kind",
            ),
            models.UniqueConstraint(
                fields=("organization", "holder_user_id", "provider"),
                condition=Q(deleted_at__isnull=True, kind="cloud") & ~Q(status="retired"),
                name="med_signature_one_account_per_provider",
            ),
        ]
        ordering = ("kind", "not_after", "sysid")


class Authorization(OrganizationRecord):
    """One authorization of a professional at the PSC (DOC-ICP-17.01 § 6.4), for ``signature_session``.

    ``authorize_url`` makes it ``preparing``; a job reads the platform's client id (an instance
    secret) and makes it ``pending`` with the PKCE verifier, the hash of ``state`` and the PSC's
    address (``psc_url``, which carries the ``state``); the PSC's return keeps the code (``exchanging``) and a job of the holder exchanges it for the token
    (``active`` until ``expires_at``, at most 12 hours). The verifier, the address, the code and the token are
    ciphertext and are cleared when no longer needed; none of them goes to a log, an event or a URL.
    """

    class Status(models.TextChoices):
        PREPARING = "preparing", gettext_lazy("Preparando")
        PENDING = "pending", gettext_lazy("Aguardando o PSC")
        EXCHANGING = "exchanging", gettext_lazy("Concluindo")
        ACTIVE = "active", gettext_lazy("Autorizada")
        FAILED = "failed", gettext_lazy("Não autorizada")
        ENDED = "ended", gettext_lazy("Encerrada")

    vault = models.ForeignKey(SignatureVault, on_delete=models.PROTECT, related_name="+")
    certificate = models.ForeignKey(Certificate, on_delete=models.PROTECT, related_name="+")
    holder_user_id = models.UUIDField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    state_digest = models.CharField(max_length=64)
    lifetime_seconds = models.PositiveIntegerField()
    return_path = models.CharField(max_length=500, blank=True)
    code_verifier = AppSecretField(blank=True, default="")
    psc_url = AppSecretField(blank=True, default="")
    code = AppSecretField(blank=True, default="")
    access_token = AppSecretField(blank=True, default="")
    requested_at = models.DateTimeField()
    expires_at = models.DateTimeField(null=True, blank=True)
    error = models.CharField(max_length=40, blank=True)
    # ``state_digest`` is written twice: a provisional value, then the hash of ``state`` the job makes.
    immutable_fields = ("vault_id", "certificate_id", "holder_user_id", "lifetime_seconds")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(fields=("organization", "state_digest"), name="med_signature_one_state"),
            models.CheckConstraint(
                condition=Q(lifetime_seconds__gte=300, lifetime_seconds__lte=43200),
                name="med_signature_lifetime_range",
            ),
        ]
        ordering = ("-requested_at", "sysid")


class SignatureUse(OrganizationRecord):
    """One hash signed with a certificate of the vault: who asked, what for and when (the audit of each use).

    ``digest`` is the SHA-256 (hexadecimal) that was signed, never the document; ``signature`` is
    the RAW signature (Base64), kept so that the same ``idempotency_key`` gives the same answer.
    """

    vault = models.ForeignKey(SignatureVault, on_delete=models.PROTECT, related_name="+")
    certificate = models.ForeignKey(Certificate, on_delete=models.PROTECT, related_name="+")
    authorization = models.ForeignKey(Authorization, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    requested_by = models.UUIDField(null=True, blank=True)
    caller_app = models.CharField(max_length=100)
    purpose = models.CharField(max_length=100)
    idempotency_key = models.CharField(max_length=200)
    position = models.PositiveSmallIntegerField()
    digest = models.CharField(max_length=64)
    signature = models.TextField()
    immutable_fields = (
        "vault_id",
        "certificate_id",
        "authorization_id",
        "requested_by",
        "caller_app",
        "purpose",
        "idempotency_key",
        "position",
        "digest",
        "signature",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "certificate", "idempotency_key", "position"),
                name="med_signature_one_use_per_key",
            ),
        ]
        ordering = ("-created_at", "position", "sysid")


class DocumentSignature(OrganizationRecord):
    """A professional's PAdES signature of a document of the core (#96): asked, then made by a job.

    ``document_id`` is the core's document (``DocumentService``) and ``original_sha256`` the SHA-256
    its seal recorded when the signature was asked; the job signs only those bytes. The signed PDF is
    a document of the core too, derived from the original (``signed_document_id``), kept and read
    with the original's record, never here. Nothing here holds a title, a patient or the content.

    The first signature of a document prints a verification page (#98): the QR code of a permanent
    public link of the core (``verification_link_id``) and a code, of which only a digest is kept
    (``verification_code_digest``). The link hands the signed PDF to whoever types the code.
    """

    class Status(models.TextChoices):
        PENDING = "pending", gettext_lazy("Assinando")
        SIGNED = "signed", gettext_lazy("Assinado")
        FAILED = "failed", gettext_lazy("Não assinado")

    vault = models.ForeignKey(SignatureVault, on_delete=models.PROTECT, related_name="+")
    certificate = models.ForeignKey(Certificate, on_delete=models.PROTECT, related_name="+")
    requested_by = models.UUIDField()
    idempotency_key = models.CharField(max_length=200)
    document_id = models.UUIDField()
    original_sha256 = models.CharField(max_length=64)
    requested_at = models.DateTimeField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    error = models.CharField(max_length=40, blank=True)
    signature_use = models.ForeignKey(SignatureUse, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    signed_document_id = models.UUIDField(null=True, blank=True)
    signed_sha256 = models.CharField(max_length=64, blank=True)
    signed_at = models.DateTimeField(null=True, blank=True)
    verification_link_id = models.UUIDField(null=True, blank=True)
    verification_code_digest = models.CharField(max_length=64, blank=True)
    immutable_fields = (
        "vault_id",
        "certificate_id",
        "requested_by",
        "idempotency_key",
        "document_id",
        "original_sha256",
        "requested_at",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "requested_by", "idempotency_key"),
                name="med_signature_one_document_signature_per_key",
            ),
        ]
        indexes = [models.Index(fields=("organization", "document_id"), name="med_signature_docsig_document")]
        ordering = ("-requested_at", "sysid")
