"""The Receita Saúde app: the receipt of each consultation paid by an individual, from the payment to the issuance."""

from __future__ import annotations

from django.apps import AppConfig


class MedHealthReceiptConfig(AppConfig):
    name = __package__
    label = "med_health_receipt"
    verbose_name = "Receita Saúde"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from pathlib import Path

        from django.utils.translation import gettext_lazy

        from skeleton.system.app_registry import AppManifest, register_app
        from skeleton.system.registry import TableSpec, register

        from .integration import register_all
        from .models import HealthReceipt, HealthReceiptBook, IssuerSettings, PaymentNotice

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        register(
            TableSpec(
                model=HealthReceiptBook,
                description=gettext_lazy("O livro dos recibos do Receita Saúde da organização."),
                label=gettext_lazy("Livro do Receita Saúde"),
                read_fields=("name", "owner", "visibility"),
                write_fields=(),
                expose_api=True,
            )
        )
        register(
            TableSpec(
                model=IssuerSettings,
                description=gettext_lazy("Se e como sai o recibo do Receita Saúde de cada profissional."),
                read_fields=(
                    "book",
                    "professional",
                    "enabled",
                    "mode",
                    "default_description",
                    "occupation",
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
                model=HealthReceipt,
                description=gettext_lazy("Recibos do Receita Saúde e a situação da emissão de cada um."),
                read_fields=(
                    "book",
                    "payment",
                    "charge",
                    "desk",
                    "patient",
                    "professional",
                    "status",
                    "mode",
                    "amount",
                    "paid_at",
                    "method",
                    "charge_code",
                    "issuer_name",
                    "issuer_cpf",
                    "issuer_council",
                    "payer_name",
                    "payer_cpf",
                    "beneficiary_name",
                    "beneficiary_cpf",
                    "description",
                    "protocol",
                    "issued_at",
                    "issued_by",
                    "cancelled_at",
                    "batch_key",
                    "attempts",
                    "last_error",
                ),
                personal_fields=(
                    "issuer_name",
                    "issuer_cpf",
                    "payer_name",
                    "payer_cpf",
                    "beneficiary_name",
                    "beneficiary_cpf",
                ),
                access_parent="book",
            )
        )
        register_all()
