"""The Telemedicina app: the video room of each teleconsultation, the term, the record and the documents."""

from __future__ import annotations

from django.apps import AppConfig


class MedTelehealthConfig(AppConfig):
    name = __package__
    label = "med_telehealth"
    verbose_name = "Telemedicina"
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
                model=models.Telehealth,
                description=gettext_lazy("A teleconsulta da clínica: as salas e os documentos enviados."),
                label=gettext_lazy("Telemedicina"),
                read_fields=("name", "send_link", "owner", "visibility"),
                write_fields=(),
                expose_api=True,
            )
        )
        register(
            TableSpec(
                model=models.Room,
                description=gettext_lazy("Salas das teleconsultas"),
                label=gettext_lazy("Salas das teleconsultas"),
                read_fields=(
                    "telehealth",
                    "appointment_id",
                    "patient_id",
                    "schedule_id",
                    "starts_at",
                    "ends_at",
                    "status",
                    "closed_reason",
                    "sent_at",
                    "consented_at",
                    "term_version",
                    "professional_joined_at",
                    "patient_joined_at",
                    "encounter_id",
                    "recorded_at",
                ),
                write_fields=(),
                access_parent="telehealth",
            )
        )
        register(
            TableSpec(
                model=models.SentDocument,
                description=gettext_lazy("Documentos enviados depois da teleconsulta"),
                label=gettext_lazy("Documentos enviados"),
                read_fields=("room", "document_id", "expires_at", "signed", "sent_at", "channel", "sent_by"),
                write_fields=(),
                access_parent="room",
            )
        )
        register_all()
