"""The Assistente app: the transcription of the consultation into drafts, and the summary of the history."""

from __future__ import annotations

from django.apps import AppConfig

# The recorded audio: MediaRecorder's WebM or Ogg (Opus) and Safari's MP4 (AAC). About 50 minutes at
# 24 kbit/s; the core's ``FileService.content`` reads up to 16 MiB.
AUDIO_TYPES = ("audio/webm", "audio/ogg", "audio/mp4")
AUDIO_MAX_BYTES = 12 * 1024 * 1024


class MedAssistantConfig(AppConfig):
    name = __package__
    label = "med_assistant"
    verbose_name = "Assistente"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from pathlib import Path

        from django.utils.translation import gettext_lazy

        from skeleton.system.app_registry import AppManifest, register_app
        from skeleton.system.registry import AttachmentPolicy, TableSpec, register

        from . import models
        from .integration import register_all

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        register(
            TableSpec(
                model=models.Assistant,
                description=gettext_lazy("O assistente de IA da clínica e o aceite do termo de uso."),
                label=gettext_lazy("Assistente"),
                read_fields=(
                    "name",
                    "terms_version",
                    "risk_class",
                    "technical_director_name",
                    "technical_director_council",
                    "accepted_by",
                    "accepted_at",
                    "owner",
                    "visibility",
                ),
                write_fields=(),
                personal_fields=("technical_director_name", "technical_director_council"),
                expose_api=True,
                # The administrator manages the access but never reads the physicians' requests (#1083).
                admin_reads=False,
            )
        )
        register(
            TableSpec(
                model=models.Recording,
                description=gettext_lazy("Consultas gravadas para o rascunho do atendimento"),
                label=gettext_lazy("Gravações"),
                read_fields=(
                    "assistant",
                    "author",
                    "patient_id",
                    "chart_id",
                    "encounter_id",
                    "status",
                    "failure",
                    "media_format",
                    "audio_removed_at",
                    "transcribed_at",
                    "drafted_at",
                    "redacted_at",
                ),
                write_fields=(),
                sensitive_fields=("transcript",),
                attachments=AttachmentPolicy(max_bytes=AUDIO_MAX_BYTES, types=AUDIO_TYPES),
                access_parent="assistant",
            )
        )
        register(
            TableSpec(
                model=models.Draft,
                description=gettext_lazy("Rascunhos das seções do atendimento, para o médico revisar"),
                label=gettext_lazy("Rascunhos"),
                read_fields=("recording", "target", "position", "status", "decided_at", "redacted_at"),
                write_fields=(),
                sensitive_fields=("text", "source"),
                access_parent="recording",
            )
        )
        register(
            TableSpec(
                model=models.Summary,
                description=gettext_lazy("Resumos do histórico pedidos pelo médico"),
                label=gettext_lazy("Resumos do histórico"),
                read_fields=(
                    "assistant",
                    "author",
                    "patient_id",
                    "status",
                    "failure",
                    "encounters",
                    "ready_at",
                    "shown_at",
                    "redacted_at",
                ),
                write_fields=(),
                sensitive_fields=("excerpt", "summary"),
                access_parent="assistant",
            )
        )
        register_all()
