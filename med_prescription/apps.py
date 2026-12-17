"""The Prescription app: the structured prescription of the chart, issued as a clinical document and signed with ICP-Brasil."""

from __future__ import annotations

from django.apps import AppConfig


class MedPrescriptionConfig(AppConfig):
    name = __package__
    label = "med_prescription"
    verbose_name = "Prescrição"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from pathlib import Path

        from django.db.models.signals import post_migrate
        from django.utils.translation import gettext_lazy

        from skeleton.system.app_registry import AppManifest, register_app
        from skeleton.system.registry import TableSpec, register

        from .integration import register_all
        from .models import MedicationProduct, Prescription, PrescriptionPad
        from .reference_data import load_after_migrate

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        register(
            TableSpec(
                model=MedicationProduct,
                description=gettext_lazy(
                    "Catálogo de medicamentos com registro ativo na Anvisa, global, carregado na instalação."
                ),
                label=gettext_lazy("Catálogo de medicamentos"),
                scope="global",
                read_fields=(
                    "product",
                    "active_ingredient",
                    "registration",
                    "category",
                    "therapeutic_class",
                    "forms",
                    "restriction",
                    "hospital_only",
                    "listed",
                    "version",
                ),
                write_fields=(),
                expose_api=False,
            )
        )
        register(
            TableSpec(
                model=PrescriptionPad,
                description=gettext_lazy("O receituário da organização: quem prescreve e quem lê as receitas."),
                label=gettext_lazy("Receituário"),
                read_fields=("name", "owner", "visibility"),
                write_fields=(),
                expose_api=True,
            )
        )
        register(
            TableSpec(
                model=Prescription,
                description=gettext_lazy("Receitas estruturadas dos prontuários; os itens são dado de saúde."),
                label=gettext_lazy("Receitas"),
                read_fields=("pad", "chart", "patient", "author", "status", "items", "document", "issued_at"),
                write_fields=(),
                sensitive_fields=("items",),
                expose_api=False,
                access_parent="pad",
            )
        )
        register_all()
        # The medication catalog comes with the installation (docs/adr.md).
        post_migrate.connect(load_after_migrate, sender=self, dispatch_uid="med_prescription.reference_data")
