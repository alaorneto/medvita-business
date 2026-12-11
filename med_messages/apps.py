"""The Messages app: messages to patients by the channel and the contact consent of Medvita Core."""

from __future__ import annotations

from django.apps import AppConfig


class MedMessagesConfig(AppConfig):
    name = __package__
    label = "med_messages"
    verbose_name = "Mensagens"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from pathlib import Path

        from django.utils.translation import gettext_lazy

        from skeleton.system.app_registry import AppManifest, register_app
        from skeleton.system.registry import TableSpec, register

        from .integration import register_all
        from .models import Message, MessageCenter

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        register(
            TableSpec(
                model=MessageCenter,
                description=gettext_lazy("A central das mensagens aos pacientes da organização."),
                label=gettext_lazy("Central de mensagens"),
                read_fields=("name", "owner", "visibility"),
                write_fields=(),
                expose_api=True,
            )
        )
        register(
            TableSpec(
                model=Message,
                description=gettext_lazy("Mensagens aos pacientes e a situação de cada uma, sem contato nem texto."),
                read_fields=(
                    "center",
                    "patient",
                    "kind",
                    "purpose",
                    "channel",
                    "status",
                    "reason",
                    "subject_id",
                ),
                access_parent="center",
            )
        )
        register_all()
