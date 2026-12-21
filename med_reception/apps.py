"""The Recepção app: the call panel of the waiting room, the kiosk and the check-in before the appointment."""

from __future__ import annotations

from django.apps import AppConfig


class MedReceptionConfig(AppConfig):
    name = __package__
    label = "med_reception"
    verbose_name = "Recepção"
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
                model=models.Desk,
                description=gettext_lazy("A recepção da clínica: os painéis, o totem, as chamadas e os check-ins."),
                label=gettext_lazy("Recepção"),
                read_fields=("name", "send_check_in_link", "owner", "visibility"),
                write_fields=(),
                expose_api=True,
            )
        )
        derived = (
            (
                models.Device,
                ("desk", "kind", "name", "room_id", "is_active", "revoked_at"),
                gettext_lazy("Dispositivos da recepção"),
            ),
            (
                models.Call,
                ("desk", "appointment_id", "room_id", "room_name", "label", "called_at", "called_by", "times"),
                gettext_lazy("Chamadas do painel"),
            ),
            (
                models.CheckIn,
                ("desk", "appointment_id", "patient_id", "starts_at", "sent_at", "arrived_at", "via"),
                gettext_lazy("Check-ins das consultas"),
            ),
        )
        for model, fields, label in derived:
            register(
                TableSpec(
                    model=model,
                    description=label,
                    label=label,
                    read_fields=fields,
                    write_fields=(),
                    access_parent="desk",
                )
            )
        register_all()
