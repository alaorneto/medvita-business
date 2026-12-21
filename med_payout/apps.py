"""The Repasse e rateio app: the sharing of the revenue and the expenses among the professionals, by period."""

from __future__ import annotations

from django.apps import AppConfig


class MedPayoutConfig(AppConfig):
    name = __package__
    label = "med_payout"
    verbose_name = "Repasse e rateio"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from pathlib import Path

        from django.utils.translation import gettext_lazy

        from skeleton.system.app_registry import AppManifest, register_app
        from skeleton.system.registry import DocumentPolicy, SealPolicy, TableSpec, register

        from . import models
        from .integration import register_all
        from .service_api import STATEMENT_TEMPLATE

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        register(
            TableSpec(
                model=models.PayoutBook,
                description=gettext_lazy("O livro do repasse e do rateio da clínica, dos gestores."),
                label=gettext_lazy("Livro do repasse"),
                read_fields=("name", "owner", "visibility"),
                write_fields=(),
                expose_api=True,
            )
        )
        derived = (
            (
                models.Member,
                ("book", "professional", "supplier", "is_active"),
                "book",
                gettext_lazy("Profissionais do repasse"),
            ),
            (models.ShareGroup, ("book", "name", "is_active"), "book", gettext_lazy("Grupos de partilha")),
            (models.GroupMember, ("group", "member", "is_active"), "group", gettext_lazy("Membros dos grupos")),
            (
                models.RevenueRule,
                (
                    "book",
                    "professional",
                    "item_code",
                    "equipment_id",
                    "equipment_label",
                    "basis",
                    "starts_on",
                    "ends_on",
                    "is_active",
                ),
                "book",
                gettext_lazy("Regras de receita"),
            ),
            (
                models.RevenueShare,
                ("rule", "member", "kind", "value"),
                "rule",
                gettext_lazy("Beneficiários das regras"),
            ),
            (
                models.ExpenseRule,
                (
                    "book",
                    "group",
                    "category",
                    "equipment_id",
                    "equipment_label",
                    "method",
                    "starts_on",
                    "ends_on",
                    "is_active",
                ),
                "book",
                gettext_lazy("Regras de despesa"),
            ),
            (
                models.ExpenseShare,
                ("rule", "member", "value"),
                "rule",
                gettext_lazy("Percentuais das regras de despesa"),
            ),
            (
                models.PaymentNotice,
                ("book", "payment", "charge", "kind", "amount", "occurred_at", "closing"),
                "book",
                gettext_lazy("Pagamentos e estornos avisados"),
            ),
            (
                models.UseFact,
                ("book", "use_id", "equipment_id", "label", "appointment_id", "professional_id", "quantity", "used_at"),
                "book",
                gettext_lazy("Usos de equipamento"),
            ),
            (
                models.CostFact,
                ("book", "cost_id", "equipment_id", "label", "category", "amount"),
                "book",
                gettext_lazy("Custos de equipamento"),
            ),
            (
                models.Settlement,
                (
                    "closing",
                    "member",
                    "revenue",
                    "expense",
                    "carried_in",
                    "balance",
                    "carried_out",
                    "lines",
                    "bill",
                    "error",
                ),
                "closing",
                gettext_lazy("Acertos dos fechamentos"),
            ),
        )
        for model, fields, parent, label in derived:
            register(
                TableSpec(
                    model=model,
                    description=label,
                    label=label,
                    read_fields=fields,
                    write_fields=(),
                    access_parent=parent,
                )
            )
        register(
            TableSpec(
                model=models.Closing,
                description=gettext_lazy("Os fechamentos do repasse, selados."),
                label=gettext_lazy("Fechamentos"),
                read_fields=models.Closing.seal_fields,
                write_fields=(),
                access_parent="book",
                seal=SealPolicy(attachments="frozen", comments="open"),
            )
        )
        register(
            TableSpec(
                model=models.Statement,
                description=gettext_lazy("O demonstrativo de cada profissional num fechamento; só o dono o lê."),
                label=gettext_lazy("Demonstrativos"),
                read_fields=(
                    "settlement",
                    "professional",
                    "code",
                    "start",
                    "end",
                    "revenue",
                    "expense",
                    "carried_in",
                    "balance",
                    "carried_out",
                    "lines",
                    "owner",
                    "visibility",
                ),
                write_fields=(),
                expose_api=True,
                documents=DocumentPolicy(templates=(STATEMENT_TEMPLATE,), issue_action="read"),
            )
        )
        register_all()
