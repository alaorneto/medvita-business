"""The NFS-e app: the national NFS-e of each payment of the practice (CNPJ), from the payment to the issuer."""

from __future__ import annotations

from django.apps import AppConfig


class MedNfseConfig(AppConfig):
    name = __package__
    label = "med_nfse"
    verbose_name = "NFS-e"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from pathlib import Path

        from django.utils.translation import gettext_lazy

        from skeleton.system.app_registry import AppManifest, register_app
        from skeleton.system.registry import TableSpec, register

        from .integration import register_all
        from .models import Emitter, Invoice, NfseBook, PaymentNotice

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        register(
            TableSpec(
                model=NfseBook,
                description=gettext_lazy("O livro das NFS-e do consultório."),
                label=gettext_lazy("Livro da NFS-e"),
                read_fields=("name", "owner", "visibility"),
                write_fields=(),
                expose_api=True,
            )
        )
        register(
            TableSpec(
                model=Emitter,
                description=gettext_lazy("O consultório como emitente da NFS-e nacional: inscrição e tributos."),
                read_fields=(
                    "book",
                    "enabled",
                    "mode",
                    "environment",
                    "cnpj",
                    "municipal_registration",
                    "municipality",
                    "simples",
                    "simples_regime",
                    "special_regime",
                    "service_code",
                    "municipal_service_code",
                    "nbs",
                    "iss_rate",
                    "simples_rate",
                    "ibs_cst",
                    "ibs_class",
                    "operation_code",
                    "series",
                    "next_number",
                    "certificate_id",
                    "default_description",
                    "starts_on",
                ),
                access_parent="book",
            )
        )
        register(
            TableSpec(
                model=PaymentNotice,
                description=gettext_lazy("Pagamentos avisados pelo financeiro, à espera da conferência."),
                read_fields=("book", "payment", "charge", "status", "reason"),
                access_parent="book",
            )
        )
        register(
            TableSpec(
                model=Invoice,
                description=gettext_lazy("As NFS-e dos pagamentos e a situação de cada uma no emissor nacional."),
                read_fields=(
                    "book",
                    "emitter",
                    "payment",
                    "charge",
                    "desk",
                    "patient",
                    "status",
                    "environment",
                    "amount",
                    "paid_at",
                    "competence",
                    "charge_code",
                    "provider_cnpj",
                    "payer_name",
                    "payer_document",
                    "description",
                    "series",
                    "number",
                    "dps_id",
                    "access_key",
                    "nfse_number",
                    "issued_at",
                    "cancel_requested",
                    "cancelled_at",
                    "attempts",
                    "last_error",
                    "replaces",
                    "replace_reason",
                    "replaced_by",
                ),
                personal_fields=("payer_name", "payer_document", "dps_xml", "nfse_xml", "replace_text"),
                access_parent="book",
            )
        )
        register_all()
