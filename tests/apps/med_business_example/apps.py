"""The reference app of the Business tests: it reaches Medvita Core only through its public surfaces."""

from __future__ import annotations

from django.apps import AppConfig


class MedBusinessExampleConfig(AppConfig):
    name = __package__
    label = "med_business_example"
    verbose_name = "Exemplo do Business"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from pathlib import Path

        from skeleton.system.app_registry import AppManifest, register_app
        from skeleton.system.slots import contribute

        from .portal import contributions

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        for contribution in contributions():
            contribute(contribution)
