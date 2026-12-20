"""The Pré-consulta app: the clinic's pre-visit forms, answered by the patient before the appointment."""

from __future__ import annotations

from django.apps import AppConfig


class MedIntakeConfig(AppConfig):
    name = __package__
    label = "med_intake"
    verbose_name = "Pré-consulta"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from pathlib import Path

        from django.utils.translation import gettext_lazy

        from skeleton.system.app_registry import AppManifest, register_app
        from skeleton.system.registry import SealPolicy, TableSpec, register

        from .integration import register_all
        from .models import (
            AppointmentTypeForm,
            IntakeAnswer,
            IntakeCenter,
            IntakeForm,
            IntakeFormVersion,
            IntakeRequest,
        )

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        register(
            TableSpec(
                model=IntakeCenter,
                description=gettext_lazy("A central dos formulários de pré-consulta da organização."),
                label=gettext_lazy("Central de pré-consulta"),
                read_fields=("name", "owner", "visibility"),
                write_fields=(),
                expose_api=True,
            )
        )
        register(
            TableSpec(
                model=IntakeForm,
                description=gettext_lazy("Formulários de pré-consulta da clínica e o rascunho de cada um."),
                read_fields=("center", "name", "description", "published_version", "draft_changed", "is_active"),
                access_parent="center",
            )
        )
        register(
            TableSpec(
                model=IntakeFormVersion,
                description=gettext_lazy("Versões publicadas de cada formulário, que nunca mudam."),
                read_fields=("form", "number", "name"),
                access_parent="form",
            )
        )
        register(
            TableSpec(
                model=AppointmentTypeForm,
                description=gettext_lazy("O formulário de cada tipo de consulta e com quantos dias de antecedência."),
                read_fields=("center", "appointment_type", "form", "days_before", "is_active"),
                access_parent="center",
            )
        )
        register(
            TableSpec(
                model=IntakeRequest,
                description=gettext_lazy(
                    "Pedidos de preenchimento: um paciente, um formulário e uma consulta; o rascunho do "
                    "paciente é dado de saúde e só a página pública o lê."
                ),
                label=gettext_lazy("Pedidos de pré-consulta"),
                read_fields=(
                    "center",
                    "appointment",
                    "patient",
                    "form",
                    "version",
                    "status",
                    "deadline",
                    "answered_at",
                    "cancelled_at",
                ),
                write_fields=(),
                sensitive_fields=("draft", "birth_check", "registry_review", "imports"),
                access_parent="center",
            )
        )
        register(
            TableSpec(
                model=IntakeAnswer,
                description=gettext_lazy("As respostas enviadas pelo paciente, seladas: dado de saúde."),
                label=gettext_lazy("Respostas de pré-consulta"),
                read_fields=("request",),
                write_fields=(),
                sensitive_fields=("answers",),
                access_parent="request",
                seal=SealPolicy(attachments="frozen", comments="frozen"),
            )
        )
        register_all()
