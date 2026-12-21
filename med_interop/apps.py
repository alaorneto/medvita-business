"""The Interoperabilidade app: the RIA-R of each dose of vaccine applied in the clinic, sent to the RNDS."""

from __future__ import annotations

from django.apps import AppConfig


class MedInteropConfig(AppConfig):
    name = __package__
    label = "med_interop"
    verbose_name = "Interoperabilidade"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from pathlib import Path

        from django.utils.translation import gettext_lazy

        from skeleton.system.app_registry import AppManifest, register_app
        from skeleton.system.registry import SealPolicy, TableSpec, register

        from .integration import register_all
        from .models import InteropBook, LabOrderIndex, LabSource, ReceivedResult, RndsSettings, Vaccine, VaccineRecord

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        register(
            TableSpec(
                model=InteropBook,
                description=gettext_lazy("O livro dos registros enviados à RNDS."),
                label=gettext_lazy("Livro da Interoperabilidade"),
                read_fields=("name", "owner", "visibility"),
                write_fields=(),
                expose_api=True,
            )
        )
        register(
            TableSpec(
                model=RndsSettings,
                description=gettext_lazy("O estabelecimento na RNDS: CNES, identificador do solicitante e ambiente."),
                read_fields=("book", "cnes", "requester_id", "environment", "uf", "certificate_id"),
                access_parent="book",
            )
        )
        register(
            TableSpec(
                model=Vaccine,
                description=gettext_lazy("As vacinas da clínica, com os códigos das tabelas da RNDS."),
                read_fields=("book", "name", "immunobiological_code", "manufacturer_code", "active"),
                access_parent="book",
            )
        )
        register(
            TableSpec(
                model=VaccineRecord,
                description=gettext_lazy("As doses de vacina aplicadas e o envio de cada uma à RNDS: dado de saúde."),
                label=gettext_lazy("Doses aplicadas"),
                read_fields=("book", "status", "attempts", "queued_at", "sent_at", "code", "replaces", "replaced_by"),
                write_fields=(),
                sensitive_fields=(
                    "vaccine_name",
                    "lot",
                    "expiry",
                    "dose",
                    "route",
                    "site",
                    "strategy",
                    "group",
                    "maternal",
                    "leprosy_contact",
                    "applied_at",
                    "vaccine_code",
                    "manufacturer_code",
                    "patient_identifier",
                    "professional_cns",
                    "rnds_id",
                ),
                personal_fields=("patient_identifier", "professional_cns"),
                access_parent="book",
                seal=SealPolicy(attachments="frozen", comments="frozen"),
            )
        )
        register(
            TableSpec(
                model=LabSource,
                description=gettext_lazy("Os laboratórios que enviam resultados, com o segredo de cada um, cifrado."),
                label=gettext_lazy("Laboratórios"),
                read_fields=("book", "name", "key", "active", "rotated_at"),
                write_fields=(),
                sensitive_fields=("secret",),
                access_parent="book",
            )
        )
        register(
            TableSpec(
                model=LabOrderIndex,
                description=gettext_lazy(
                    "Os pedidos de exame emitidos no Prontuário: o código, o prontuário e o paciente."
                ),
                read_fields=("book", "order_id", "code", "chart_id", "patient_id"),
                write_fields=(),
                access_parent="book",
            )
        )
        register(
            TableSpec(
                model=ReceivedResult,
                description=gettext_lazy(
                    "Os resultados de exame recebidos dos laboratórios, até alguém lançar no prontuário: dado de saúde."
                ),
                label=gettext_lazy("Resultados recebidos"),
                read_fields=("book", "source", "received_at", "status", "decided_at"),
                write_fields=(),
                sensitive_fields=(
                    "reasons",
                    "cpf",
                    "birth_date",
                    "patient_name",
                    "patient_id",
                    "order_code",
                    "order_id",
                    "chart_id",
                    "collected_on",
                    "results",
                    "pdf",
                    "attachment_id",
                    "result_set_id",
                ),
                personal_fields=("cpf", "birth_date", "patient_name"),
                access_parent="book",
            )
        )
        register_all()
