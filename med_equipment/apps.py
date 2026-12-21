"""The Equipamentos app: the inventory of the clinic's equipment, its maintenance and calibration, uses and costs."""

from __future__ import annotations

from django.apps import AppConfig

ATTACHMENT_MAX_BYTES = 10 * 1024 * 1024
ATTACHMENT_TYPES = ("application/pdf", "image/png", "image/jpeg")


class MedEquipmentConfig(AppConfig):
    name = __package__
    label = "med_equipment"
    verbose_name = "Equipamentos"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from pathlib import Path

        from django.utils.translation import gettext_lazy

        from skeleton.system.app_registry import AppManifest, register_app
        from skeleton.system.registry import AttachmentPolicy, SealPolicy, TableSpec, register

        from .integration import register_all
        from .models import (
            Cost,
            Equipment,
            EquipmentBook,
            EquipmentEvent,
            EquipmentUse,
            ExportLog,
            MaintenancePlan,
            ServiceOrder,
        )

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        files = AttachmentPolicy(max_bytes=ATTACHMENT_MAX_BYTES, types=ATTACHMENT_TYPES)
        register(
            TableSpec(
                model=EquipmentBook,
                description=gettext_lazy("O livro dos equipamentos do consultório."),
                label=gettext_lazy("Livro de equipamentos"),
                read_fields=("name", "owner", "visibility"),
                write_fields=(),
                expose_api=True,
            )
        )
        register(
            TableSpec(
                model=Equipment,
                description=gettext_lazy("A ficha de cada equipamento: identificação, local, aquisição e situação."),
                label=gettext_lazy("Equipamentos"),
                read_fields=(
                    "book",
                    "code",
                    "name",
                    "kind",
                    "manufacturer",
                    "model",
                    "serial_number",
                    "anvisa_registration",
                    "risk_class",
                    "location",
                    "responsible",
                    "supplier",
                    "room",
                    "acquired_on",
                    "warranty_until",
                    "acquisition_value",
                    "useful_life_months",
                    "residual_value",
                    "usage_count",
                    "status",
                    "retired_reason",
                ),
                attachments=files,
                access_parent="book",
            )
        )
        register(
            TableSpec(
                model=EquipmentEvent,
                description=gettext_lazy("A linha do tempo de cada equipamento: estado, data, motivo e autor."),
                read_fields=("equipment", "from_status", "to_status", "occurred_on", "reason", "author"),
                access_parent="equipment",
            )
        )
        register(
            TableSpec(
                model=MaintenancePlan,
                description=gettext_lazy("Os planos de manutenção, calibração, segurança elétrica e qualificação."),
                read_fields=(
                    "equipment",
                    "kind",
                    "description",
                    "interval",
                    "unit",
                    "executor",
                    "supplier",
                    "notice",
                    "starts_on",
                    "last_done_on",
                    "last_done_uses",
                    "is_active",
                ),
                access_parent="equipment",
            )
        )
        register(
            TableSpec(
                model=ServiceOrder,
                description=gettext_lazy(
                    "As ordens de serviço: intervenção, resultado, custo e laudo, seladas ao fechar."
                ),
                read_fields=(
                    "equipment",
                    "plan",
                    "code",
                    "kind",
                    "problem",
                    "executor",
                    "supplier",
                    "status",
                    "opened_at",
                    "room_block",
                    "performed_on",
                    "closed_at",
                    "result",
                    "restriction",
                    "parts_cost",
                    "service_cost",
                ),
                attachments=files,
                seal=SealPolicy(attachments="frozen", comments="open"),
                access_parent="equipment",
            )
        )
        register(
            TableSpec(
                model=EquipmentUse,
                description=gettext_lazy("O uso de cada equipamento no atendimento: atendimento, profissional e hora."),
                read_fields=(
                    "equipment",
                    "consumption",
                    "encounter",
                    "professional",
                    "appointment",
                    "label",
                    "used_at",
                    "quantity",
                ),
                access_parent="equipment",
            )
        )
        register(
            TableSpec(
                model=Cost,
                description=gettext_lazy("Os custos enviados às contas a pagar: aquisição e ordens de serviço."),
                read_fields=(
                    "equipment",
                    "label",
                    "origin",
                    "order",
                    "supplier",
                    "category",
                    "amount",
                    "occurred_on",
                    "due_date",
                    "bill",
                    "error",
                ),
                access_parent="equipment",
            )
        )
        register(
            TableSpec(
                model=ExportLog,
                description=gettext_lazy("As exportações do livro: quem, qual lista, de que período e quantas linhas."),
                read_fields=("book", "kind", "period_start", "period_end", "rows", "author"),
                access_parent="book",
            )
        )
        register_all()
