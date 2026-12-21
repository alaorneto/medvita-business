"""The Pacotes app: packages of sessions, recurring plans and quotes of the clinic's patients."""

from __future__ import annotations

from django.apps import AppConfig


class MedPackagesConfig(AppConfig):
    name = __package__
    label = "med_packages"
    verbose_name = "Pacotes"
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
                model=models.PackageBook,
                description=gettext_lazy("O livro dos pacotes, planos e orçamentos da clínica."),
                label=gettext_lazy("Livro dos pacotes"),
                read_fields=("name", "owner", "visibility"),
                write_fields=(),
                expose_api=True,
            )
        )
        derived = (
            (
                models.Product,
                (
                    "book",
                    "kind",
                    "name",
                    "code",
                    "amount",
                    "sessions",
                    "validity_days",
                    "appointment_type",
                    "interval_months",
                    "is_active",
                ),
                "book",
                gettext_lazy("Produtos"),
            ),
            (
                models.PatientPackage,
                (
                    "book",
                    "product",
                    "patient",
                    "name",
                    "sessions_total",
                    "amount",
                    "appointment_type",
                    "purchased_on",
                    "expires_on",
                    "charge",
                    "status",
                ),
                "book",
                gettext_lazy("Pacotes vendidos"),
            ),
            (models.SessionUse, ("package", "appointment", "used_on"), "package", gettext_lazy("Sessões usadas")),
            (
                models.Membership,
                (
                    "book",
                    "product",
                    "patient",
                    "name",
                    "amount",
                    "interval_months",
                    "starts_on",
                    "status",
                    "cancelled_on",
                ),
                "book",
                gettext_lazy("Adesões aos planos"),
            ),
            (
                models.Cycle,
                ("membership", "number", "starts_on", "ends_on", "charge", "error"),
                "membership",
                gettext_lazy("Ciclos dos planos"),
            ),
            (
                models.Quote,
                (
                    "book",
                    "patient",
                    "code",
                    "issued_on",
                    "valid_until",
                    "note",
                    "total",
                    "status",
                    "approved_at",
                    "approved_by",
                    "approval_via",
                    "charge",
                ),
                "book",
                gettext_lazy("Orçamentos"),
            ),
            (
                models.QuoteItem,
                ("quote", "position", "code", "description", "quantity", "unit_amount", "discount_amount"),
                "quote",
                gettext_lazy("Linhas dos orçamentos"),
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
        register_all()
