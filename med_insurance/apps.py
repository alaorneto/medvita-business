"""The Convênios app: operators, TUSS price tables and the TISS guides of the visits paid by a health plan."""

from __future__ import annotations

from django.apps import AppConfig


class MedInsuranceConfig(AppConfig):
    name = __package__
    label = "med_insurance"
    verbose_name = "Convênios"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from pathlib import Path

        from django.utils.translation import gettext_lazy

        from skeleton.system.app_registry import AppManifest, register_app
        from skeleton.system.registry import TableSpec, register

        from . import models
        from .integration import register_all

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        register(
            TableSpec(
                model=models.TussProcedure,
                description=gettext_lazy(
                    "Procedimentos da TUSS (ANS, tabela 22), globais, carregados pelo operador com load_insurance_tuss."
                ),
                label=gettext_lazy("Procedimentos da TUSS"),
                scope="global",
                read_fields=("code", "term", "version", "valid_from", "valid_until", "listed"),
                write_fields=(),
                sensitive_fields=(),
                expose_api=False,
            )
        )
        register(
            TableSpec(
                model=models.InsuranceBook,
                description=gettext_lazy("O livro das operadoras, tabelas de preço e guias de convênio da clínica."),
                label=gettext_lazy("Livro dos convênios"),
                read_fields=("name", "owner", "visibility"),
                write_fields=(),
                expose_api=True,
            )
        )
        derived = (
            (
                models.Operator,
                ("book", "ans_code", "name", "cnpj", "payment_days", "is_active"),
                (),
                "book",
                gettext_lazy("Operadoras"),
            ),
            (
                models.PriceTable,
                ("book", "operator", "name", "plan_name", "plan_key", "is_active"),
                (),
                "book",
                gettext_lazy("Tabelas de preço"),
            ),
            (models.PriceItem, ("table", "code", "amount"), (), "table", gettext_lazy("Preços dos procedimentos")),
            (
                models.Guide,
                (
                    "book",
                    "appointment",
                    "patient",
                    "kind",
                    "status",
                    "reason",
                    "procedure_code",
                    "performed_on",
                    "professional_id",
                    "tried_at",
                    "number",
                    "operator",
                    "coverage_id",
                    "card_number",
                    "plan_name",
                    "card_valid_until",
                    "procedure_term",
                    "professional_name",
                    "council_code",
                    "council_number",
                    "council_state",
                    "amount",
                    "charge",
                    "issued_at",
                    "issued_by",
                ),
                ("card_number",),
                "book",
                gettext_lazy("Guias de convênio"),
            ),
        )
        for model, fields, personal, parent, label in derived:
            register(
                TableSpec(
                    model=model,
                    description=label,
                    label=label,
                    read_fields=fields,
                    write_fields=(),
                    personal_fields=personal,
                    access_parent=parent,
                )
            )
        register_all()
