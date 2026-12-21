"""The Indicadores app: the clinic's management indicators by schedule, professional and period."""

from __future__ import annotations

from django.apps import AppConfig


class MedInsightsConfig(AppConfig):
    name = __package__
    label = "med_insights"
    verbose_name = "Indicadores"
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
                model=models.InsightsBoard,
                description=gettext_lazy("Os indicadores de gestão da clínica, dos gestores."),
                label=gettext_lazy("Indicadores"),
                read_fields=("name", "owner", "visibility"),
                write_fields=(),
                expose_api=True,
            )
        )
        register(
            TableSpec(
                model=models.AppointmentFact,
                description=gettext_lazy("O que os eventos da agenda disseram de cada consulta, sem o paciente."),
                label=gettext_lazy("Fatos das consultas"),
                read_fields=(
                    "board",
                    "appointment_id",
                    "schedule_id",
                    "appointment_type_id",
                    "mode",
                    "modality",
                    "status",
                    "starts_at",
                    "ends_at",
                    "booked_at",
                    "cancelled_at",
                    "cancel_reason",
                    "cancelled_via",
                    "source",
                ),
                write_fields=(),
                access_parent="board",
            )
        )
        register(
            TableSpec(
                model=models.InsuranceFact,
                description=gettext_lazy("O que os eventos do Convênios disseram de cada guia, sem o paciente."),
                label=gettext_lazy("Fatos das guias"),
                read_fields=(
                    "board",
                    "guide_id",
                    "operator_id",
                    "operator_name",
                    "performed_on",
                    "billed",
                    "paid",
                    "denied",
                    "is_cancelled",
                ),
                write_fields=(),
                access_parent="board",
            )
        )
        register(
            TableSpec(
                model=models.Goal,
                description=gettext_lazy("As metas de cada profissional por mês."),
                label=gettext_lazy("Metas"),
                read_fields=("board", "professional", "month", "metric", "target", "is_active"),
                write_fields=(),
                access_parent="board",
            )
        )
        register_all()
