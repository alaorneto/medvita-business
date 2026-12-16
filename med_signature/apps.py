"""The Digital signature app: the vault of ICP-Brasil certificates of the professionals and of the clinic."""

from __future__ import annotations

from django.apps import AppConfig


class MedSignatureConfig(AppConfig):
    name = __package__
    label = "med_signature"
    verbose_name = "Assinatura digital"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from pathlib import Path

        from django.utils.translation import gettext_lazy

        from skeleton.system.app_registry import AppManifest, register_app
        from skeleton.system.registry import TableSpec, register

        from .integration import register_all
        from .models import Authorization, Certificate, DocumentSignature, SignatureUse, SignatureVault

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        register(
            TableSpec(
                model=SignatureVault,
                description=gettext_lazy("O cofre dos certificados digitais da organização."),
                label=gettext_lazy("Cofre de certificados"),
                read_fields=("name", "owner", "visibility"),
                write_fields=(),
                expose_api=True,
            )
        )
        register(
            TableSpec(
                model=Certificate,
                description=gettext_lazy(
                    "Certificados do cofre: a conta do profissional no provedor em nuvem e o A1 da clínica."
                ),
                read_fields=(
                    "vault",
                    "kind",
                    "provider",
                    "status",
                    "subject_name",
                    "issuer_name",
                    "serial_number",
                    "fingerprint",
                    "not_before",
                    "not_after",
                ),
                personal_fields=("subject_name",),
                sensitive_fields=("private_key",),
                access_parent="vault",
            )
        )
        register(
            TableSpec(
                model=Authorization,
                description=gettext_lazy("Autorizações do profissional no provedor, com o token cifrado."),
                read_fields=(
                    "vault",
                    "certificate",
                    "status",
                    "lifetime_seconds",
                    "requested_at",
                    "expires_at",
                    "error",
                ),
                sensitive_fields=("code_verifier", "psc_url", "code", "access_token"),
                access_parent="vault",
            )
        )
        register(
            TableSpec(
                model=SignatureUse,
                description=gettext_lazy("Cada resumo assinado: quem pediu, com qual certificado e para quê."),
                read_fields=("vault", "certificate", "requested_by", "caller_app", "purpose", "digest"),
                access_parent="vault",
            )
        )
        register(
            TableSpec(
                model=DocumentSignature,
                description=gettext_lazy(
                    "Assinaturas de documentos do núcleo: quem pediu, o resumo do original e o documento assinado."
                ),
                read_fields=("vault", "certificate", "requested_by", "status", "requested_at", "signed_at", "error"),
                sensitive_fields=("verification_code_digest",),
                access_parent="vault",
            )
        )
        register_all()
