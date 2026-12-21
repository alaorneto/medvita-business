"""The Estoque app: materials, medications and vaccines by location and lot, with entries, consumption, alerts and counts."""

from __future__ import annotations

from django.apps import AppConfig


class MedInventoryConfig(AppConfig):
    name = __package__
    label = "med_inventory"
    verbose_name = "Estoque"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from pathlib import Path

        from django.utils.translation import gettext_lazy

        from skeleton.system.app_registry import AppManifest, register_app
        from skeleton.system.registry import SealPolicy, TableSpec, register

        from . import models
        from .integration import register_all

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        register(
            TableSpec(
                model=models.StockBook,
                description=gettext_lazy("O livro do estoque da clínica: itens, locais, lotes e movimentações."),
                label=gettext_lazy("Livro do estoque"),
                read_fields=("name", "owner", "visibility"),
                write_fields=(),
                expose_api=True,
            )
        )
        derived = (
            (
                models.Item,
                ("book", "code", "name", "kind", "unit", "tracks_lots", "is_active"),
                "book",
                gettext_lazy("Itens do estoque"),
            ),
            (models.Location, ("book", "name", "is_active"), "book", gettext_lazy("Locais do estoque")),
            (models.Lot, ("item", "number", "expires_on", "expiry_alerted_at"), "item", gettext_lazy("Lotes")),
            (models.Minimum, ("item", "location", "quantity", "alerted_at"), "item", gettext_lazy("Mínimos por local")),
            (
                models.Movement,
                (
                    "book",
                    "item",
                    "location",
                    "lot",
                    "kind",
                    "quantity",
                    "occurred_on",
                    "reason",
                    "author",
                    "supplier",
                    "amount",
                    "bill",
                    "error",
                    "consumption_id",
                    "encounter_id",
                    "origin_app",
                    "origin_key",
                    "count",
                ),
                "book",
                gettext_lazy("Movimentações do estoque"),
            ),
            (
                models.CountLine,
                ("count", "item", "lot", "expected", "counted"),
                "count",
                gettext_lazy("Linhas dos inventários"),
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
                model=models.Count,
                description=gettext_lazy("Os inventários periódicos de cada local, selados no fechamento."),
                label=gettext_lazy("Inventários"),
                read_fields=("book", "location", "code", "status", "opened_by", "opened_at", "closed_by", "closed_at"),
                write_fields=(),
                seal=SealPolicy(attachments="frozen", comments="open"),
                access_parent="book",
            )
        )
        register_all()
