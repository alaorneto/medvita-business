"""The Convênios app: operators, TUSS price tables and the TISS guides of the visits paid by a health plan."""

from __future__ import annotations

from django.apps import AppConfig


class MedInsuranceConfig(AppConfig):
    name = __package__
    label = "med_insurance"
    verbose_name = "Convênios"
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
                model=models.TussProcedure,
                description=gettext_lazy(
                    "Procedimentos da TUSS (ANS, tabela 22), globais, carregados pelo operador com load_insurance_tuss."
                ),
                label=gettext_lazy("Procedimentos da TUSS"),
                scope="global",
                read_fields=("code", "term", "version", "valid_from", "valid_until", "listed"),
                write_fields=(),
                sensitive_fields=(),
                expose_api=False,
            )
        )
        register(
            TableSpec(
                model=models.InsuranceBook,
                description=gettext_lazy("O livro das operadoras, tabelas de preço e guias de convênio da clínica."),
                label=gettext_lazy("Livro dos convênios"),
                read_fields=("name", "owner", "visibility", "provider_cnpj", "provider_name", "cnes"),
                write_fields=(),
                expose_api=True,
            )
        )
        derived = (
            (
                models.Operator,
                ("book", "ans_code", "name", "cnpj", "payment_days", "provider_code", "is_active"),
                (),
                "book",
                gettext_lazy("Operadoras"),
            ),
            (
                models.PriceTable,
                ("book", "operator", "name", "plan_name", "plan_key", "is_active"),
                (),
                "book",
                gettext_lazy("Tabelas de preço"),
            ),
            (models.PriceItem, ("table", "code", "amount"), (), "table", gettext_lazy("Preços dos procedimentos")),
            (
                models.Guide,
                (
                    "book",
                    "appointment",
                    "patient",
                    "kind",
                    "status",
                    "reason",
                    "procedure_code",
                    "performed_on",
                    "professional_id",
                    "tried_at",
                    "card_chosen_by",
                    "card_chosen_at",
                    "number",
                    "operator",
                    "operator_name",
                    "coverage_id",
                    "card_number",
                    "plan_name",
                    "card_valid_until",
                    "procedure_term",
                    "professional_name",
                    "council_code",
                    "council_number",
                    "council_state",
                    "amount",
                    "charge",
                    "issued_at",
                    "issued_by",
                    "analysis",
                    "released_amount",
                    "glossed_amount",
                    "analysed_on",
                    "received_amount",
                    "authorization_code",
                    "authorized_on",
                    "authorization_valid_until",
                    "operator_guide_number",
                ),
                ("card_number",),
                "book",
                gettext_lazy("Guias de convênio"),
            ),
            (
                models.ProfessionalCode,
                ("book", "professional_id", "cbos"),
                (),
                "book",
                gettext_lazy("CBO-S dos profissionais"),
            ),
            (
                models.Batch,
                (
                    "book",
                    "operator",
                    "kind",
                    "status",
                    "number",
                    "period_start",
                    "period_end",
                    "operator_ans",
                    "provider_code",
                    "provider_cnpj",
                    "provider_name",
                    "cnes",
                    "transaction_date",
                    "transaction_time",
                    "consultation_type",
                    "service_type",
                    "guide_count",
                    "total",
                    "xml_sha256",
                    "tiss_hash",
                    "closed_by",
                    "cancelled_at",
                    "cancelled_by",
                ),
                (),
                "book",
                gettext_lazy("Lotes TISS"),
            ),
            (
                models.BatchGuide,
                ("batch", "guide", "position", "cbos", "live"),
                (),
                "batch",
                gettext_lazy("Guias dos lotes"),
            ),
            (
                models.Statement,
                (
                    "book",
                    "operator",
                    "number",
                    "issued_on",
                    "informed",
                    "processed",
                    "released",
                    "glossed",
                    "guide_count",
                    "unmatched_count",
                    "digest",
                    "imported_by",
                ),
                (),
                "book",
                gettext_lazy("Demonstrativos das operadoras"),
            ),
            (
                models.StatementGuide,
                (
                    "statement",
                    "guide",
                    "protocol",
                    "operator_number",
                    "situation",
                    "informed",
                    "processed",
                    "released",
                    "glossed",
                ),
                (),
                "statement",
                gettext_lazy("Guias dos demonstrativos"),
            ),
            (
                models.Gloss,
                (
                    "statement",
                    "statement_guide",
                    "item",
                    "procedure_code",
                    "code",
                    "amount",
                    "appeal_text",
                    "appealed_at",
                    "appealed_by",
                ),
                (),
                "statement",
                gettext_lazy("Glosas e recursos"),
            ),
            (
                models.GuideReceipt,
                (
                    "guide",
                    "statement",
                    "statement_guide",
                    "amount",
                    "method",
                    "payment_id",
                    "received_by",
                    "reversed_at",
                ),
                (),
                "guide",
                gettext_lazy("Recebimentos das guias"),
            ),
        )
        derived += (
            (
                models.EligibilityCheck,
                (
                    "book",
                    "operator",
                    "appointment",
                    "patient",
                    "coverage_id",
                    "card_number",
                    "status",
                    "reason",
                    "card_valid_until",
                    "requested_by",
                    "answered_at",
                ),
                ("card_number",),
                "book",
                gettext_lazy("Consultas de elegibilidade"),
            ),
            (
                models.Authorization,
                (
                    "book",
                    "operator",
                    "appointment",
                    "patient",
                    "coverage_id",
                    "card_number",
                    "guide_number",
                    "procedure_code",
                    "procedure_term",
                    "professional_name",
                    "council_code",
                    "council_number",
                    "council_state",
                    "cbos",
                    "indication",
                    "status",
                    "reason",
                    "operator_guide_number",
                    "authorization_code",
                    "authorized_on",
                    "valid_until",
                    "requested_by",
                    "asked_at",
                    "answered_at",
                ),
                ("card_number",),
                "book",
                gettext_lazy("Autorizações prévias"),
            ),
        )
        # Apart from the book (#241, ADR 11): private to the professional who wrote it, and closed to
        # the organization's administrator too.
        register(
            TableSpec(
                model=models.ClinicalIndication,
                description=gettext_lazy(
                    "A indicação clínica que o profissional manda à operadora com o pedido de autorização; só ele a lê."
                ),
                label=gettext_lazy("Indicações clínicas"),
                read_fields=("appointment", "patient", "text", "owner", "visibility"),
                write_fields=(),
                personal_fields=("text",),
                expose_api=True,
                admin_reads=False,
            )
        )
        register(
            TableSpec(
                model=models.OperatorWebservice,
                description=gettext_lazy("O webservice TISS de cada operadora: endereços e login; a senha é cifrada."),
                label=gettext_lazy("Webservices das operadoras"),
                read_fields=(
                    "operator",
                    "eligibility_url",
                    "authorization_url",
                    "authorization_status_url",
                    "login",
                    "is_active",
                ),
                write_fields=(),
                sensitive_fields=("password",),
                access_parent="operator",
            )
        )
        for model, fields, personal, parent, label in derived:
            register(
                TableSpec(
                    model=model,
                    description=label,
                    label=label,
                    read_fields=fields,
                    write_fields=(),
                    personal_fields=personal,
                    access_parent=parent,
                )
            )
        register_all()
