"""The online payments app: the payment link of a charge by Pix or card, registered when the provider confirms it."""

from __future__ import annotations

from django.apps import AppConfig


class MedOnlinePaymentsConfig(AppConfig):
    name = __package__
    label = "med_online_payments"
    verbose_name = "Pagamento online"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from pathlib import Path

        from django.utils.translation import gettext_lazy

        from skeleton.system.app_registry import AppManifest, register_app
        from skeleton.system.registry import TableSpec, register

        from .integration import register_all
        from .models import (
            BankLine,
            BankStatement,
            DunningNotice,
            PaymentAccount,
            PaymentLink,
            Prepayment,
            TerminalCharge,
        )

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        register(
            TableSpec(
                model=PaymentAccount,
                description=gettext_lazy("A conta da clínica no provedor de pagamento online."),
                label=gettext_lazy("Conta de pagamento online"),
                read_fields=(
                    "name",
                    "owner",
                    "visibility",
                    "provider",
                    "link_hours",
                    "max_installments",
                    "prepaid_schedules",
                    "prepay_hours",
                    "terminals",
                    "dunning_days",
                    "dunned_on",
                ),
                write_fields=(),
                expose_api=True,
            )
        )
        register(
            TableSpec(
                model=PaymentLink,
                description=gettext_lazy("Links de pagamento das contas e a situação de cada um, sem dado do pagador."),
                read_fields=(
                    "account",
                    "charge",
                    "title",
                    "amount",
                    "methods",
                    "max_installments",
                    "expires_at",
                    "status",
                    "reason",
                    "provider_ref",
                    "url",
                    "provider_payment_id",
                    "payment",
                    "paid_at",
                ),
                access_parent="account",
            )
        )
        register(
            TableSpec(
                model=Prepayment,
                description=gettext_lazy(
                    "Os pagamentos antecipados das consultas marcadas no portal, do pedido ao pagamento ou ao prazo."
                ),
                read_fields=(
                    "account",
                    "appointment_id",
                    "patient_id",
                    "starts_at",
                    "deadline",
                    "charge",
                    "link",
                    "status",
                    "reason",
                ),
                access_parent="account",
            )
        )
        register(
            TableSpec(
                model=DunningNotice,
                description=gettext_lazy(
                    "Os avisos da régua de cobrança de cada conta vencida, com o link e a mensagem pedida."
                ),
                read_fields=(
                    "account",
                    "charge",
                    "patient_id",
                    "step",
                    "days_overdue",
                    "link",
                    "status",
                    "reason",
                    "message_id",
                    "channel",
                ),
                access_parent="account",
            )
        )
        register(
            TableSpec(
                model=TerminalCharge,
                description=gettext_lazy(
                    "As cobranças enviadas à maquininha Point e a situação de cada uma, sem dado do cartão."
                ),
                read_fields=(
                    "account",
                    "charge",
                    "terminal_id",
                    "terminal_name",
                    "amount",
                    "card_type",
                    "installments",
                    "status",
                    "reason",
                    "provider_order_id",
                    "provider_payment_id",
                    "payment",
                    "paid_at",
                    "requested_by",
                ),
                access_parent="account",
            )
        )
        register(
            TableSpec(
                model=BankStatement,
                description=gettext_lazy(
                    "Os extratos bancários importados para a conciliação, sem o arquivo: a conta do livro, o período e as contagens."
                ),
                read_fields=(
                    "account",
                    "ledger_account_id",
                    "account_hint",
                    "start",
                    "end",
                    "new_lines",
                    "repeated_lines",
                    "imported_by",
                ),
                access_parent="account",
            )
        )
        register(
            TableSpec(
                model=BankLine,
                description=gettext_lazy(
                    "Os lançamentos dos extratos bancários e o par que o gestor confirmou no livro; o texto do banco pode nomear o pagador."
                ),
                read_fields=(
                    "account",
                    "statement",
                    "ledger_account_id",
                    "posted_on",
                    "amount",
                    "kind",
                    "description",
                    "status",
                    "ledger_line_id",
                    "ledger_entry_id",
                    "decided_by",
                    "decided_at",
                ),
                access_parent="account",
            )
        )
        register_all()
