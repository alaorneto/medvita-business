"""How the online payments app plugs into Medvita Core: the jobs, the webhook, the setup step and the charge's panel."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from django.utils.translation import gettext, gettext_lazy

APP_LABEL = "med_online_payments"
# The states of a payment link in the base's five tones; "expired" is an open link past its validity.
LINK_STATUS = "med_online_payments.link"
BANK_LINE_STATUS = "med_online_payments.bank_line"
TERMINAL_STATUS = "med_online_payments.terminal"
PREPAYMENT_STATUS = "med_online_payments.prepayment"
CONNECTION_STATUS = "med_online_payments.connection"


def setup_done(*, actor: Any) -> bool:
    from .service_api import OnlinePaymentsService

    return OnlinePaymentsService().is_set_up(actor=actor)


# What the panel says of a link's reason (a code of the link or of the backend).
REASONS = {
    "not_connected": gettext_lazy("O Mercado Pago recusou as credenciais da clínica. Confira-as em Configurações."),
    "provider_error": gettext_lazy("O Mercado Pago recusou o pedido."),
    "invalid_answer": gettext_lazy("O Mercado Pago respondeu algo inesperado."),
    "charge_not_open": gettext_lazy(
        "Pago no Mercado Pago, mas a conta já não estava em aberto: devolva ou registre à mão."
    ),
    "above_balance": gettext_lazy(
        "Pago no Mercado Pago acima do saldo da conta: devolva a diferença ou registre à mão."
    ),
    "amount_mismatch": gettext_lazy("Pago no Mercado Pago com outro valor: confira e registre à mão."),
    "method_not_supported": gettext_lazy(
        "Pago no Mercado Pago por uma forma que o caixa não registra: registre à mão."
    ),
    "refunded": gettext_lazy("Devolvido ao paciente no Mercado Pago."),
    "terminal_busy": gettext_lazy("A maquininha já tem uma cobrança na fila. Conclua ou cancele no aparelho."),
    "cannot_cancel": gettext_lazy("A maquininha já processa o pagamento: cancele no aparelho, se for o caso."),
    "canceled_here": gettext_lazy("Cancelada antes de chegar à maquininha."),
    "canceled_by_api": gettext_lazy("Cancelada pelo sistema."),
    "canceled_on_terminal": gettext_lazy("Cancelada na maquininha."),
    "expired": gettext_lazy("Ninguém pagou em 15 minutos."),
    "charged_back": gettext_lazy("Contestado no cartão do paciente."),
}


def charge_panel(*, actor: Any, charge_id: UUID, request: Any = None) -> dict[str, Any] | None:
    """Panel "Pagamento online" of the charge: its links and, for who writes the account, a new one.

    Hidden for who does not read the account. The charge page already requires reading the desk;
    the service reads the charge again.
    """
    from applications.med_finance.service_api import FinanceService
    from skeleton.service_api import NotFound

    from .models import PaymentLink, TerminalCharge
    from .service_api import OnlinePaymentsService

    service = OnlinePaymentsService()
    try:
        account = service.account(actor=actor)
        links = service.links_for_charge(actor=actor, charge_id=charge_id)
        on_terminal = service.terminal_charges_for_charge(actor=actor, charge_id=charge_id)
        charge = FinanceService().charge(actor=actor, charge_id=charge_id).charge
    except NotFound:
        return None
    open_charge = charge.status in ("open", "partially_paid") and bool(charge.balance)
    terminal_live = next((row for row in on_terminal if row.status in ("pending", "at_terminal", "cancelling")), None)
    can_send = account.writable and bool(account.terminals) and open_charge and terminal_live is None
    labels = dict(PaymentLink.Methods.choices)
    live = next((link for link in links if link.status in ("pending", "open") and not link.expired), None)
    can_create = account.writable and live is None and charge.status in ("open", "partially_paid") and charge.balance
    if not links and not can_create and not on_terminal and not can_send:
        return None
    return {
        "rows": [
            (link, "expired" if link.expired else link.status, REASONS.get(link.reason, ""), labels[link.methods])
            for link in links
        ],
        "live": live,
        "can_create": bool(can_create),
        # The last link ended without a payment: the same button makes it again.
        "redo": bool(links) and (links[0].expired or links[0].status in ("cancelled", "failed")),
        "writable": account.writable,
        "balance": charge.balance,
        "charge_id": charge_id,
        "methods": PaymentLink.Methods.choices,
        "status_domain": LINK_STATUS,
        "reasons": REASONS,
        # The terminal (#115): its charges, and for who writes the account, a new one.
        "terminal_rows": [(row, REASONS.get(row.reason, "")) for row in on_terminal],
        "terminal_domain": TERMINAL_STATUS,
        "terminals": account.terminals,
        "can_send": bool(can_send),
        "card_types": TerminalCharge.CardType.choices,
        "max_installments": range(1, account.max_installments + 1),
    }


def reconciles(*, actor: Any, organization_id: Any = None) -> bool:
    """Whether "Conciliação" is for the person: who writes the account and reads the clinic's ledger."""
    from skeleton.service_api import request_memo
    from skeleton.tenancy.context import current_context

    from .service_api import OnlinePaymentsService

    # The tab of the finance names the organization; only the one of the request has an answer.
    if organization_id is not None and organization_id != current_context().organization_id:
        return False
    return request_memo(
        "med_online_payments.reconciles", actor.pk, lambda: OnlinePaymentsService().can_reconcile(actor=actor)
    )


def live_link(*, actor: Any, charge_id: UUID) -> Any:
    """The open link of a charge, for the reminder of the finance (``register_payment_link``, medvita-core#465)."""
    from applications.med_finance import service_api as finance

    from .service_api import OnlinePaymentsService

    link = OnlinePaymentsService().live_link(actor=actor, charge_id=charge_id)
    return finance.PaymentLink(url=link.url, expires_at=link.expires_at) if link is not None else None


def dunning_notices(*, actor: Any, charge_ids: tuple[UUID, ...]) -> tuple[Any, ...]:
    """The steps of the dunning scale already sent, for the history of "Cobrar" (``register_charge_notices``)."""
    from applications.med_finance import service_api as finance

    from .service_api import OnlinePaymentsService

    return tuple(
        finance.SentNotice(
            charge_id=item.charge_id,
            sent_at=item.sent_at,
            channel=item.channel,
            label=gettext("Aviso automático %(step)d") % {"step": item.step},
        )
        for item in OnlinePaymentsService().dunning_sent(actor=actor, charge_ids=charge_ids)
    )


# ------------------------------------------------------------------------------------ the month (medvita-core#466)


def _period(actor: Any, start: date, end: date) -> tuple[Any, ...]:
    """The bank lines of the period by account, once per request: the checks and the files both read them."""
    from skeleton.service_api import request_memo

    from .service_api import OnlinePaymentsService

    return request_memo(
        "med_online_payments.bank_period",
        (actor.pk, start, end),
        lambda: OnlinePaymentsService().bank_period(actor=actor, start=start, end=end),
    )


def month_checks(*, actor: Any, start: date, end: date) -> tuple[Any, ...]:
    """ "Falta conferir antes de enviar": the bank lines of each account still without a pair; counts only."""
    from django.urls import reverse
    from django.utils.translation import ngettext

    from applications.med_finance.service_api import MonthCheck
    from skeleton.tenancy.context import current_context

    page = reverse("med_online_payments:reconciliation", args=(current_context().organization_id,))
    checks = []
    for item in _period(actor, start, end):
        if not item.open:
            continue
        text = ngettext("%(count)d linha do banco sem par", "%(count)d linhas do banco sem par", item.open)
        detail = item.account_name
        if item.imported_until is not None:
            detail = gettext("%(account)s · extrato importado até %(day)s") % {
                "account": item.account_name,
                "day": item.imported_until.strftime("%d/%m/%Y"),
            }
        checks.append(
            MonthCheck(
                label=text % {"count": item.open},
                url=f"{page}?conta={item.ledger_account_id}",
                detail=detail,
                action=gettext("Conciliar"),
            )
        )
    return tuple(checks)


def month_files(*, actor: Any, start: date, end: date) -> tuple[Any, ...]:
    """The reconciliation of the period for the accountant, when a bank statement was imported for it."""
    from django.utils.translation import ngettext

    from applications.med_finance.service_api import MonthFile

    count = sum(item.lines for item in _period(actor, start, end))
    if not count:
        return ()

    def read() -> bytes:
        from .exports import reconciliation_csv
        from .service_api import OnlinePaymentsService

        return reconciliation_csv(OnlinePaymentsService().bank_period_lines(actor=actor, start=start, end=end))

    return (
        MonthFile(
            f"conciliacao-{start.isoformat()}-a-{end.isoformat()}.csv",
            gettext("Conciliação bancária"),
            read,
            detail=ngettext("%(count)d linha do banco", "%(count)d linhas do banco", count) % {"count": count},
        ),
    )


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        # "Conciliação", between "Contas a pagar" and "Recibos de pagamento" (medvita-core#465).
        SlotContribution(
            slot="med_finance.tabs",
            name="med_online_payments.reconciliation",
            owner_app=APP_LABEL,
            label=gettext_lazy("Conciliação"),
            order=10,
            visible=reconciles,
            url_name="med_online_payments:reconciliation",
        ),
        SlotContribution(
            slot="med_finance.charge_panels",
            name="med_online_payments.link",
            owner_app=APP_LABEL,
            label=gettext_lazy("Pagamento online"),
            order=40,
            context=charge_panel,
            template="med_online_payments/_charge_panel.html",
        ),
        SlotContribution(
            slot="med_portal.home_tasks",
            name="med_online_payments.prepayments",
            owner_app=APP_LABEL,
            label=gettext_lazy("Pagamento antecipado"),
            order=5,
            context=portal_tasks,
            template="skeleton/web/components/action-list.html",
        ),
    )


def register_jobs() -> None:
    from skeleton.events.registry import register_consumer
    from skeleton.jobs.registry import JobType, register_job_type
    from skeleton.service_api.inbound_webhooks import register_inbound_webhook

    from . import dunning, payments, terminals
    from .backends.asaas import WebhookVerifier as AsaasVerifier
    from .backends.mercadopago import WebhookVerifier

    register_job_type(
        JobType(
            code=payments.LINK_JOB,
            handler=payments.create_link_job,
            payload_schema={"link_id": "uuid"},
            run_as="system",
            owner_app=APP_LABEL,
            queue="default",
        )
    )
    register_job_type(
        JobType(
            code=payments.NOTICE_JOB,
            handler=payments.notice_job,
            payload_schema={"delivery_id": "uuid"},
            run_as="system",
            owner_app=APP_LABEL,
            queue="default",
        )
    )
    register_inbound_webhook(f"{APP_LABEL}.{payments.WEBHOOK_CODE}", WebhookVerifier(), payments.NOTICE_JOB)
    register_inbound_webhook(f"{APP_LABEL}.asaas", AsaasVerifier(), payments.NOTICE_JOB)  # #188
    # The dunning scale (#130): the daily scan runs as who set it; the message goes in the system.
    register_job_type(
        JobType(
            code=dunning.SCAN_JOB,
            handler=dunning.scan,
            payload_schema={"generation": "uuid"},
            run_as="actor",
            owner_app=APP_LABEL,
            queue="default",
        )
    )
    register_job_type(
        JobType(
            code=dunning.SEND_JOB,
            handler=dunning.send_job,
            payload_schema={"notice_id": "uuid"},
            run_as="system",
            owner_app=APP_LABEL,
            queue="default",
        )
    )
    for event, name in (
        ("med_finance.charge_paid", "dunning_on_paid"),
        ("med_finance.charge_cancelled", "dunning_on_cancelled"),
        ("med_finance.charge_written_off", "dunning_on_written_off"),
    ):
        register_consumer(event, f"{APP_LABEL}.{name}", dunning.on_charge_closed, owner_app=APP_LABEL)
    register_consumer(
        "med_finance.payment_registered",
        f"{APP_LABEL}.dunning_on_payment",
        dunning.on_payment_registered,
        owner_app=APP_LABEL,
    )
    for code, handler in ((terminals.ORDER_JOB, terminals.order_job), (terminals.CANCEL_JOB, terminals.cancel_job)):
        register_job_type(
            JobType(
                code=code,
                handler=handler,
                payload_schema={"terminal_charge_id": "uuid"},
                run_as="system",
                owner_app=APP_LABEL,
                queue="default",
            )
        )


def register_prepayments() -> None:
    """The prepayment of the online booking (#49): the charge origin, the agenda's consumers and the deadline job."""
    from applications.med_finance.service_api import ChargeOrigin, register_charge_origin
    from skeleton.events.registry import register_consumer
    from skeleton.jobs.registry import JobType, register_job_type

    from . import prepayments

    register_charge_origin(ChargeOrigin(APP_LABEL, gettext_lazy("Pagamento antecipado do agendamento online")))
    register_consumer(
        "med_scheduling.appointment_booked",
        "med_online_payments.prepay_on_booked",
        prepayments.on_appointment_booked,
        owner_app=APP_LABEL,
    )
    register_consumer(
        "med_scheduling.appointment_cancelled",
        "med_online_payments.prepay_on_cancelled",
        prepayments.on_appointment_cancelled,
        owner_app=APP_LABEL,
    )
    register_job_type(
        JobType(
            code=prepayments.DEADLINE_JOB,
            handler=prepayments.deadline_job,
            payload_schema={"prepayment_id": "uuid"},
            run_as="system",
            owner_app=APP_LABEL,
            queue="default",
        )
    )


def portal_tasks(*, request: Any, actor: Any, organization_id: UUID) -> dict[str, Any] | None:
    """The prepayments on the portal's home (#49, #227): what to pay, until when, and the provider's page.

    ``lead`` is what the home says on top of the appointment. While the provider's page is being made
    the row has no action, and the sentence says so.
    """
    from zoneinfo import ZoneInfo

    from applications.med_patients.service_api import clinic_timezone

    from .service_api import OnlinePaymentsService
    from .templatetags.med_online_payments_format import reais

    found = OnlinePaymentsService().portal_prepayments(actor=actor)
    if not found:
        return None
    zone = ZoneInfo(clinic_timezone(actor=actor).name)
    rows: list[dict[str, Any]] = []
    for item in found:
        until, day = _deadline_text(item.deadline, zone), item.starts_at.astimezone(zone).strftime("%d/%m")
        words = {"amount": reais(item.amount), "until": until, "day": day}
        row: dict[str, Any] = {
            "title": gettext("Pagar a consulta de %(day)s") % words,
            "detail": gettext("%(amount)s · pague até %(until)s, para não perder o horário") % words,
            "icon": "billing",
            "tone": "warning",
            "appointment_id": item.appointment_id,
            "patient_id": item.patient_id,
            "lead": {
                "holds": True,
                "eyebrow": gettext("Falta pagar para confirmar"),
                "detail": gettext(
                    "%(amount)s, até %(until)s. Sem o pagamento, o horário volta para a agenda. "
                    "O pagamento abre no Mercado Pago."
                )
                % words,
                "notice": gettext("Horário reservado. Pague até %(until)s, para confirmar.") % words,
            },
        }
        if item.url:
            row["action"] = {"label": gettext("Pagar agora"), "url": item.url, "subject": row["title"]}
        else:
            row["lead"]["detail"] = (
                gettext(
                    "%(amount)s, até %(until)s. Estamos preparando a página do pagamento: "
                    "atualize esta página em alguns segundos."
                )
                % words
            )
        rows.append(row)
    return {"rows": rows}


def _deadline_text(deadline: Any, zone: Any) -> str:
    """ "hoje, às 18:00" or "22/12, às 18:00", on the clinic's clock."""
    from django.utils import timezone

    local = deadline.astimezone(zone)
    today = timezone.now().astimezone(zone).date()
    day = gettext("hoje") if local.date() == today else local.strftime("%d/%m")
    return gettext("%(day)s, às %(hour)s") % {"day": day, "hour": local.strftime("%H:%M")}


def register_all() -> None:
    """Called in ``ready()``: the jobs, the webhook, the setup step and the charge's panel."""
    from applications.med_finance import service_api as finance
    from applications.med_patients.service_api import SetupStep, register_setup_step
    from skeleton.system.navigation_visibility import register_navigation_visibility
    from skeleton.system.slots import contribute
    from skeleton.web.vocabulary import register_status

    register_jobs()
    register_prepayments()
    register_status(
        PREPAYMENT_STATUS,
        {
            "waiting": (gettext_lazy("Aguardando pagamento"), "brand"),
            "paid": (gettext_lazy("Pago"), "success"),
            "expired": (gettext_lazy("Prazo vencido"), "warning"),
            "cancelled": (gettext_lazy("Cancelado"), "neutral"),
            "failed": (gettext_lazy("Não gerado"), "danger"),
        },
    )
    register_status(
        LINK_STATUS,
        {
            "pending": (gettext_lazy("Gerando"), "brand"),
            "open": (gettext_lazy("Aberto"), "brand"),
            "expired": (gettext_lazy("Vencido"), "neutral"),
            "paid": (gettext_lazy("Pago"), "success"),
            "cancelled": (gettext_lazy("Cancelado"), "neutral"),
            "failed": (gettext_lazy("Não gerado"), "danger"),
            "returned": (gettext_lazy("Devolvido"), "warning"),
        },
    )
    register_status(
        TERMINAL_STATUS,
        {
            "pending": (gettext_lazy("Enviando"), "brand"),
            "at_terminal": (gettext_lazy("Na maquininha"), "brand"),
            "paid": (gettext_lazy("Pago"), "success"),
            "cancelling": (gettext_lazy("Cancelando"), "warning"),
            "cancelled": (gettext_lazy("Cancelado"), "neutral"),
            "failed": (gettext_lazy("Recusado"), "danger"),
            "expired": (gettext_lazy("Tempo esgotado"), "warning"),
            "returned": (gettext_lazy("Devolvido"), "warning"),
        },
    )
    register_status(
        BANK_LINE_STATUS,
        {
            "open": (gettext_lazy("A conciliar"), "warning"),
            "matched": (gettext_lazy("Conciliada"), "success"),
            "ignored": (gettext_lazy("Sem par no livro"), "neutral"),
        },
    )
    register_setup_step(
        SetupStep(
            "med_online_payments.account",
            gettext("Pagamento online"),
            "med_online_payments:setup",
            setup_done,
            47,
            description=gettext_lazy("O paciente paga por Pix ou cartão, pelo link ou no portal, e o caixa registra."),
        )
    )
    register_status(
        CONNECTION_STATUS,
        {
            "untested": (gettext_lazy("Falta ligar a conta"), "warning"),
            "connected": (gettext_lazy("Conta ligada"), "success"),
            "refused": (gettext_lazy("Chaves recusadas"), "danger"),
        },
    )
    register_navigation_visibility("med_online_payments:reconciliation", reconciles)
    for contribution in contributions():
        contribute(contribution)
    finance.register_payment_link("med_online_payments.link", live_link)
    finance.register_charge_notices("med_online_payments.dunning", dunning_notices)
    finance.register_month_checks("med_online_payments.month", month_checks)
    finance.register_month_files("med_online_payments.month", month_files)
