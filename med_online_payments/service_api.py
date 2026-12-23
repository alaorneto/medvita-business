"""Service API of the online payments app: the clinic's account at the provider and the payment links of the charges.

Authorization (``docs/spec.md``): the account is the container (``read``/``update``). A link is also
restricted to who reads its charge (``FinanceService.charge``): creating or cancelling one asks for
``update`` on the account. What the provider confirms is registered by the app's jobs, in
``system_context``, through ``FinanceService.register_online_payment``.

No personal data: the links have the charge, the amount and the provider's ids. The credentials are
app secrets and never appear here.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

from django.utils import timezone
from django.utils.translation import gettext

from skeleton.service_api import (
    Conflict,
    Forbidden,
    InvalidInput,
    NotFound,
    ServiceAPI,
    Unavailable,
    as_utc,
    as_uuid,
    service_method,
)

from .dunning import LINK_MESSAGES
from .models import DunningNotice, PaymentAccount, PaymentLink, Prepayment, TerminalCharge
from .reconciliation import BankLineInfo, BankPeriod, LedgerAccountChoice, PeriodLine, StatementInfo, Suggestion

APP_LABEL = "med_online_payments"
ACCOUNT_TABLE = "med_online_payments.paymentaccount"
LINK_JOB = "med_online_payments.create_link"
LIVE = (PaymentLink.Status.PENDING, PaymentLink.Status.OPEN)

__all__ = [
    "AccountInfo",
    "BankLineInfo",
    "BankPeriod",
    "ConnectionInfo",
    "DunningInfo",
    "LedgerAccountChoice",
    "LinkInfo",
    "OnlinePaymentsService",
    "PeriodLine",
    "PortalPrepayment",
    "StatementInfo",
    "Suggestion",
    "TerminalChargeInfo",
    "TerminalInfo",
]


# --------------------------------------------------------------------------------------- DTOs


@dataclass(frozen=True, slots=True)
class AccountInfo:
    sysid: UUID
    name: str
    provider: str
    link_hours: int
    max_installments: int
    writable: bool
    revision: int
    # The prepayment of the online booking (#49): the schedules that ask it and the hours to pay.
    prepaid_schedules: tuple[UUID, ...] = ()
    prepay_hours: int = 24
    # The Point terminals of the clinic (#115), in PDV mode.
    terminals: tuple[TerminalInfo, ...] = ()
    # The dunning scale (#130): days after the due date of each step; empty is off.
    dunning_days: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class TerminalInfo:
    """A Mercado Pago Point terminal of the clinic: the provider's id and the name the reception sees."""

    id: str
    name: str


@dataclass(frozen=True, slots=True)
class TerminalChargeInfo:
    """A charge sent to a terminal (#115); ``reason`` is a code, never the provider's text."""

    sysid: UUID
    charge_id: UUID
    terminal_id: str
    terminal_name: str
    amount: int
    card_type: str
    installments: int
    status: str
    reason: str
    payment_id: UUID | None
    paid_at: datetime | None
    created_at: datetime
    revision: int


@dataclass(frozen=True, slots=True)
class LinkInfo:
    """A payment link; ``expired`` is an open link past ``expires_at``. ``url`` is the provider's page."""

    sysid: UUID
    charge_id: UUID
    amount: int
    methods: str
    max_installments: int
    expires_at: datetime
    status: str
    reason: str
    url: str
    payment_id: UUID | None
    paid_at: datetime | None
    created_at: datetime
    revision: int
    expired: bool


@dataclass(frozen=True, slots=True)
class PortalPrepayment:
    """What the portal shows of a prepayment (#49): the time, the amount, the deadline and the provider's page.

    ``url`` is empty while the provider's page is being made (#227).
    """

    sysid: UUID
    patient_id: UUID
    patient_name: str
    starts_at: datetime
    amount: int
    deadline: datetime
    url: str
    appointment_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class ConnectionInfo:
    """What the provider's answers say of the clinic's keys (#231), without reading any key.

    ``state`` is ``untested`` (it made no page yet), ``connected`` (the last answer accepted the
    keys) or ``refused`` (the last answer refused them); ``last_payment_at`` is when the last
    payment the provider confirmed was made.
    """

    state: str
    last_payment_at: datetime | None


@dataclass(frozen=True, slots=True)
class DunningInfo:
    """One step of the dunning scale already sent of a charge (#231): when, by ``whatsapp`` or ``email``, and which."""

    charge_id: UUID
    step: int
    channel: str
    sent_at: datetime


def account_info(row: PaymentAccount, *, writable: bool) -> AccountInfo:
    return AccountInfo(
        row.pk,
        row.name,
        row.provider,
        row.link_hours,
        row.max_installments,
        writable,
        row.revision,
        tuple(UUID(value) for value in row.prepaid_schedules),
        row.prepay_hours,
        tuple(TerminalInfo(str(item.get("id", "")), str(item.get("name", ""))) for item in row.terminals or ()),
        tuple(row.dunning_days or ()),
    )


def terminal_charge_info(row: TerminalCharge) -> TerminalChargeInfo:
    return TerminalChargeInfo(
        row.pk,
        row.charge_id,
        row.terminal_id,
        row.terminal_name,
        row.amount,
        row.card_type,
        row.installments,
        row.status,
        row.reason,
        row.payment_id,
        as_utc(row.paid_at) if row.paid_at else None,
        as_utc(row.created_at),
        row.revision,
    )


def link_info(row: PaymentLink) -> LinkInfo:
    return LinkInfo(
        row.pk,
        row.charge_id,
        row.amount,
        row.methods,
        row.max_installments,
        as_utc(row.expires_at),
        row.status,
        row.reason,
        row.url,
        row.payment_id,
        as_utc(row.paid_at) if row.paid_at else None,
        as_utc(row.created_at),
        row.revision,
        row.status == PaymentLink.Status.OPEN and row.expires_at <= timezone.now(),
    )


# ------------------------------------------------------------------------------------ helpers


def _key(value: object, field: str = "idempotency_key") -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 200:
        raise InvalidInput({field: [gettext("Use uma chave de 1 a 200 caracteres.")]})
    return value


def _check_revision(row: Any, expected_revision: object) -> None:
    if type(expected_revision) is not int or expected_revision < 1:
        raise InvalidInput({"expected_revision": [gettext("Informe a revisão inteira do registro.")]})
    if row.revision != expected_revision:
        raise Conflict("stale_revision")


def _account(actor: Any, *, write: bool = False) -> PaymentAccount:
    """The organization's account: ``NotFound`` when unreadable (or not set up), ``Forbidden`` when only read."""
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        found = authorized_queryset(PaymentAccount, user=actor, action="update" if write else "read").first()
        if found is None and write and authorized_queryset(PaymentAccount, user=actor, action="read").exists():
            raise Forbidden()
    except PermissionDenied:
        raise NotFound() from None
    if found is None:
        raise NotFound()
    return found


def _writable(actor: Any, account: PaymentAccount) -> bool:
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset

    try:
        return authorized_queryset(PaymentAccount, user=actor, action="update").filter(pk=account.pk).exists()
    except PermissionDenied:  # Who only reads the table is refused, not given an empty list.
        return False


def _charge(actor: Any, charge_id: object) -> Any:
    """The charge as the actor reads it, by the finance service (``NotFound`` when unreadable)."""
    from applications.med_finance.service_api import FinanceService

    return FinanceService().charge(actor=actor, charge_id=as_uuid(charge_id, field="charge_id")).charge


def _int(value: object, field: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise InvalidInput({field: [gettext("Use um número de %(low)s a %(high)s.") % {"low": low, "high": high}]})
    return value


# ------------------------------------------------------------------------------------ service


class OnlinePaymentsService(ServiceAPI):
    """The clinic's account at the payment provider and the payment links of the charges."""

    app_label = APP_LABEL
    # The dunning scale's messages (#130), found by the Mensagens app in the service registry.
    link_messages = LINK_MESSAGES

    # ---------------------------------------------------------------- account

    @service_method(read_only=False, since="0.4.0")
    def setup(
        self,
        *,
        actor: Any,
        writer_group_ids: tuple[UUID, ...] = (),
        reader_group_ids: tuple[UUID, ...] = (),
        idempotency_key: str,
        provider: str = "mercadopago",
    ) -> AccountInfo:
        """Create the organization's account at the provider, share it with groups and open the desks to it.

        ``provider`` is ``mercadopago`` or ``asaas`` (#188), and does not change afterwards.

        The desks the actor writes get the finance app's online account
        (``FinanceService.enable_online_payments``), so the payments confirmed by the provider settle
        there. The credentials are written apart, as app secrets.
        Autorização: a capacidade ``access.manage`` e ``create`` na tabela da conta (e, para os
        caixas, a alteração do caixa e a gestão do livro).
        Erros: Forbidden; InvalidInput para chave, provedor ou grupos inválidos; Conflict("already_set_up") se já
        existe uma conta criada com outra chave; Conflict("ledger_rejected") do financeiro.
        Efeitos: cria a conta, concede leitura (e alteração aos escritores) aos grupos e habilita os
        caixas. A mesma chave devolve a já criada.
        """
        from applications.med_finance.service_api import FinanceService
        from skeleton.access.policies import has_table_permission
        from skeleton.service_api.access import AccessService
        from skeleton.tenancy.context import current_context

        _key(idempotency_key)
        if provider not in PaymentAccount.Provider.values:
            raise InvalidInput({"provider": [gettext("Provedor desconhecido.")]})
        groups: dict[UUID, tuple[str, ...]] = {}
        for field, value, actions in (
            ("writer_group_ids", writer_group_ids, ("read", "update")),
            ("reader_group_ids", reader_group_ids, ("read",)),
        ):
            if not isinstance(value, tuple) or len(value) > 20:
                raise InvalidInput({field: [gettext("Informe até 20 grupos.")]})
            for item in value:
                groups.setdefault(as_uuid(item, field=field), actions)
        access = AccessService()
        if "access.manage" not in access.capabilities(actor=actor):
            raise Forbidden()
        if not has_table_permission(PaymentAccount, user=actor, action="create"):
            raise Forbidden()
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-online-payments:account:{organization}:{idempotency_key}")
        existing = PaymentAccount.objects.order_by("created_at").first()
        if existing is not None:
            if existing.pk != sysid:
                raise Conflict("already_set_up")
            return account_info(existing, writable=True)
        account = PaymentAccount(
            sysid=sysid,
            organization_id=organization,
            owner_id=actor.pk,
            visibility="private",
            name=str(PaymentAccount.Provider(provider).label),
            provider=provider,
        )
        account.save()
        for group, actions in groups.items():
            for action in actions:
                access.grant_record_access(
                    actor=actor, table_key=ACCOUNT_TABLE, record_id=account.pk, action=action, group_id=group
                )
        finance = FinanceService()
        for desk in finance.desks(actor=actor):
            if desk.writable and not desk.online:
                finance.enable_online_payments(actor=actor, desk_id=desk.sysid)
        return account_info(account, writable=True)

    @service_method(read_only=True, since="0.4.0")
    def account(self, *, actor: Any) -> AccountInfo:
        """The organization's account, and whether the actor writes it.

        Autorização: leitura da conta.
        Erros: NotFound sem conta legível (inclusive antes do ``setup``).
        Efeitos: nenhum.
        """
        row = _account(actor)
        return account_info(row, writable=_writable(actor, row))

    @service_method(read_only=True, since="0.6.0")
    def connection(self, *, actor: Any) -> ConnectionInfo:
        """Whether the provider accepts the clinic's keys, and its last payment confirmed (#231).

        It comes from the links and terminal charges already asked: the keys are never read here
        and the provider is never called.
        Autorização: leitura da conta.
        Erros: NotFound sem conta legível.
        Efeitos: nenhum.
        """
        from django.db.models import Max, Q

        account = _account(actor)
        links = PaymentLink.objects.filter(account=account)
        orders = TerminalCharge.objects.filter(account=account)
        answers = [
            links.filter(Q(url__gt="") | Q(reason="not_connected")).order_by("-created_at").first(),
            orders.filter(Q(provider_order_id__gt="") | Q(reason="not_connected")).order_by("-created_at").first(),
        ]
        last = max((row for row in answers if row is not None), key=lambda row: row.created_at, default=None)
        paid = [found for rows in (links, orders) if (found := rows.aggregate(last=Max("paid_at"))["last"])]
        state = "untested" if last is None else "refused" if last.reason == "not_connected" else "connected"
        return ConnectionInfo(state, as_utc(max(paid)) if paid else None)

    @service_method(read_only=True, since="0.4.0")
    def is_set_up(self, *, actor: Any) -> bool:
        """Whether the organization has the account, for the clinic setup assistant.

        Autorização: nenhuma além do contexto (só diz se existe).
        Erros: nenhum além do contrato.
        Efeitos: nenhum.
        """
        return PaymentAccount.objects.exists()

    @service_method(read_only=False, since="0.4.0")
    def configure(self, *, actor: Any, link_hours: int, max_installments: int, expected_revision: int) -> AccountInfo:
        """Change how long a new link stays open (1 to 720 hours) and the installments of a card (1 to 12).

        Autorização: alteração da conta.
        Erros: NotFound; Forbidden se só lê; InvalidInput para valores fora da faixa;
        Conflict("stale_revision").
        Efeitos: grava a conta; os links já gerados não mudam.
        """
        row = _account(actor, write=True)
        hours = _int(link_hours, "link_hours", 1, 720)
        installments = _int(max_installments, "max_installments", 1, 12)
        _check_revision(row, expected_revision)
        row.link_hours, row.max_installments = hours, installments
        row.save(update_fields={"link_hours", "max_installments"})
        return account_info(row, writable=True)

    @service_method(read_only=False, since="0.4.0")
    def configure_prepayment(
        self, *, actor: Any, schedule_ids: tuple[UUID, ...], prepay_hours: int, expected_revision: int
    ) -> AccountInfo:
        """The schedules whose online bookings are paid before they are confirmed, and the hours to pay (#49).

        A schedule the actor does not read is refused, so nobody turns on a prepayment of a schedule
        they do not see; one that already had it may stay in the list. The bookings already made are
        kept as they are.
        Autorização: alteração da conta e leitura de cada agenda.
        Erros: NotFound; Forbidden se só lê; InvalidInput para mais de 50 agendas, agenda ilegível ou
        horas fora de 1 a 168; Conflict("stale_revision").
        Efeitos: grava a conta.
        """
        from applications.med_scheduling.service_api import SchedulingService

        row = _account(actor, write=True)
        hours = _int(prepay_hours, "prepay_hours", 1, 168)
        if not isinstance(schedule_ids, tuple) or len(schedule_ids) > 50:
            raise InvalidInput({"schedule_ids": [gettext("Escolha até 50 agendas.")]})
        chosen = {as_uuid(value, field="schedule_ids") for value in schedule_ids}
        readable = {item.sysid for item in SchedulingService().schedules(actor=actor, active_only=False)}
        if chosen - readable - {UUID(value) for value in row.prepaid_schedules}:
            raise InvalidInput({"schedule_ids": [gettext("Agenda desconhecida.")]})
        _check_revision(row, expected_revision)
        row.prepaid_schedules = sorted(str(value) for value in chosen)
        row.prepay_hours = hours
        row.save(update_fields={"prepaid_schedules", "prepay_hours"})
        return account_info(row, writable=True)

    @service_method(read_only=True, since="0.4.0", allow_external=True)
    def portal_prepayments(self, *, actor: Any) -> tuple[PortalPrepayment, ...]:
        """In the portal (#49): the appointments of the person's patients waiting for the prepayment, with the page.

        Only the ones whose link is open, or still being made (``url`` empty, #227), before the deadline;
        the soonest deadline first.
        Autorização: só no portal, pelo vínculo do paciente com o escopo ``act`` (agir por ele).
        Erros: Forbidden fora do portal; NotFound sem acesso externo ativo.
        Efeitos: nenhum.
        """
        from applications.med_patients.service_api import PatientService

        patients = {item.sysid: item for item in PatientService().portal_patients(actor=actor, scope="act")}
        if not patients:
            return ()
        rows = (
            Prepayment.objects.select_related("link")
            .filter(
                patient_id__in=patients,
                status=Prepayment.Status.WAITING,
                deadline__gt=timezone.now(),
                link__status__in=(PaymentLink.Status.PENDING, PaymentLink.Status.OPEN),
            )
            .order_by("deadline", "sysid")[:20]
        )
        return tuple(
            PortalPrepayment(
                row.pk,
                row.patient_id,
                patients[row.patient_id].display_name,
                as_utc(row.starts_at),
                row.link.amount,
                as_utc(row.deadline),
                row.link.url if row.link.status == PaymentLink.Status.OPEN else "",
                row.appointment_id,
            )
            for row in rows
        )

    # ---------------------------------------------------------------- links

    @service_method(read_only=False, since="0.4.0")
    def create_link(self, *, actor: Any, charge_id: UUID, methods: str, idempotency_key: str) -> LinkInfo:
        """Ask the provider for the payment page of the balance of a charge; a job creates it.

        The link is for the whole balance of the charge, with the account's validity and installments.
        Autorização: alteração da conta e leitura da conta a receber.
        Erros: NotFound para conta ou conta a receber ilegível; Forbidden se só lê a conta;
        InvalidInput para forma desconhecida; Conflict("not_open") para conta a receber que não está
        em aberto; Conflict("link_exists") com outro link vivo e não vencido da mesma conta a receber.
        Efeitos: grava o link (gerando) e enfileira o job que o cria no provedor. A mesma chave devolve
        o já criado.
        """
        from skeleton.service_api.jobs import JobService
        from skeleton.tenancy.context import current_context

        account = _account(actor, write=True)
        key = _key(idempotency_key)
        if methods not in PaymentLink.Methods.values:
            raise InvalidInput({"methods": [gettext("Forma de pagamento desconhecida.")]})
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-online-payments:link:{organization}:{actor.pk}:{key}")
        existing = PaymentLink.objects.filter(pk=sysid).first()
        if existing is not None:
            return link_info(existing)
        charge = _charge(actor, charge_id)
        if charge.status not in ("open", "partially_paid") or charge.balance < 1:
            raise Conflict("not_open", gettext("Só uma conta em aberto recebe link de pagamento."))
        live = PaymentLink.objects.select_for_update().filter(
            charge_id=charge.sysid, status__in=LIVE, expires_at__gt=timezone.now()
        )
        if live.exists():
            raise Conflict("link_exists", gettext("A conta já tem um link aberto. Cancele-o antes de gerar outro."))
        row = PaymentLink(
            sysid=sysid,
            organization_id=organization,
            account=account,
            charge_id=charge.sysid,
            title=gettext("Conta %(code)s") % {"code": charge.code},
            amount=charge.balance,
            methods=methods,
            max_installments=account.max_installments if methods != PaymentLink.Methods.PIX else 1,
            expires_at=timezone.now() + timedelta(hours=account.link_hours),
        )
        row.save()
        JobService().enqueue(
            actor=actor,
            job_type=LINK_JOB,
            payload=(("link_id", str(row.pk)),),
            idempotency_key=f"link:{row.pk}",
        )
        return link_info(row)

    @service_method(read_only=True, since="0.6.0")
    def live_link(self, *, actor: Any, charge_id: UUID) -> LinkInfo | None:
        """The open and not expired link of a charge, for the text of "Cobrar" of the finance (#231).

        Autorização: leitura da conta e da conta a receber.
        Erros: NotFound para conta ou conta a receber ilegível.
        Efeitos: nenhum.
        """
        account = _account(actor)
        charge = _charge(actor, charge_id)
        row = (
            PaymentLink.objects.filter(
                account=account,
                charge_id=charge.sysid,
                status=PaymentLink.Status.OPEN,
                expires_at__gt=timezone.now(),
            )
            .exclude(url="")
            .order_by("-created_at")
            .first()
        )
        return link_info(row) if row is not None else None

    @service_method(read_only=True, since="0.6.0")
    def dunning_sent(self, *, actor: Any, charge_ids: tuple[UUID, ...]) -> tuple[DunningInfo, ...]:
        """The steps of the dunning scale sent of up to 50 charges, newest first, for the finance (#231).

        A message refused on the spot (no consent, no contact) is not here, nor a step sent before
        0.6.0, which did not keep the channel. A charge the actor does not read is left out.
        Autorização: leitura da conta e de cada conta a receber.
        Erros: NotFound sem conta legível; InvalidInput para mais de 50 contas ou identificador inválido.
        Efeitos: nenhum.
        """
        from applications.med_finance.service_api import FinanceService
        from skeleton.access.policies import authorized_queryset

        account = _account(actor)
        wanted = {charge.sysid for charge in FinanceService().charges_by_id(actor=actor, charge_ids=charge_ids)}
        rows = (
            authorized_queryset(DunningNotice, user=actor, action="read")
            .filter(account=account, charge_id__in=wanted, status=DunningNotice.Status.SENT)
            .exclude(channel="")
            .order_by("-updated_at", "-sysid")
        )
        return tuple(DunningInfo(row.charge_id, row.step, row.channel, as_utc(row.updated_at)) for row in rows)

    @service_method(read_only=True, since="0.4.0")
    def links_for_charge(self, *, actor: Any, charge_id: UUID) -> tuple[LinkInfo, ...]:
        """The payment links of a charge, newest first.

        Autorização: leitura da conta e da conta a receber.
        Erros: NotFound para conta ou conta a receber ilegível.
        Efeitos: nenhum.
        """
        from skeleton.access.policies import authorized_queryset

        account = _account(actor)
        charge = _charge(actor, charge_id)
        rows = authorized_queryset(PaymentLink, user=actor, action="read").filter(
            account=account, charge_id=charge.sysid
        )
        return tuple(link_info(row) for row in rows.order_by("-created_at", "sysid")[:20])

    @service_method(read_only=False, since="0.4.0")
    def cancel_link(self, *, actor: Any, link_id: UUID, expected_revision: int) -> LinkInfo:
        """Stop offering a link: the page stays at the provider until it expires.

        A payment the provider still confirms for it is registered: the patient paid.
        Autorização: alteração da conta e leitura da conta a receber.
        Erros: NotFound; Forbidden se só lê; Conflict("stale_revision"); Conflict("not_live") para link
        pago, cancelado, devolvido ou que não foi gerado.
        Efeitos: grava o link como cancelado.
        """
        from skeleton.access.policies import authorized_queryset

        account = _account(actor, write=True)
        row = (
            authorized_queryset(PaymentLink, user=actor, action="read")
            .select_for_update()
            .filter(pk=as_uuid(link_id, field="link_id"), account=account)
            .first()
        )
        if row is None:
            raise NotFound()
        _charge(actor, row.charge_id)
        _check_revision(row, expected_revision)
        if row.status not in LIVE:
            raise Conflict("not_live", gettext("Este link não está aberto."))
        row.status = PaymentLink.Status.CANCELLED
        row.save(update_fields={"status"})
        return link_info(row)

    # -------------------------------------------------------------- reconciliation (#116)

    @service_method(read_only=True, since="0.4.0")
    def reconciliation_accounts(self, *, actor: Any) -> tuple[LedgerAccountChoice, ...]:
        """The ledger accounts a bank statement can be reconciled with: active assets, the clinic's bank first.

        Empty for who does not read the clinic's ledger.
        Autorização: leitura da conta de pagamento online e do livro.
        Erros: NotFound para conta ilegível.
        Efeitos: nenhum.
        """
        from . import reconciliation

        _account(actor)
        return reconciliation.ledger_accounts(actor)

    @service_method(read_only=False, since="0.4.0")
    def import_statement(self, *, actor: Any, ledger_account_id: UUID, data: bytes) -> StatementInfo:
        """Import a bank statement in OFX for a ledger account: only the lines not yet here.

        The file is read and never kept (only its SHA-256): the same file again changes nothing
        (``again``); a line already imported, by the bank's id or by day, amount and text, is
        counted as repeated.
        Autorização: alteração da conta de pagamento online e leitura do livro.
        Erros: NotFound (conta ou conta do livro); Forbidden se só lê; InvalidInput para arquivo que
        não é um extrato OFX legível (o motivo, nunca o conteúdo).
        Efeitos: grava a importação e as linhas novas, a conciliar.
        """
        from . import reconciliation

        account = _account(actor, write=True)
        return reconciliation.import_statement(actor, account, ledger_account_id=ledger_account_id, data=data)

    @service_method(read_only=True, since="0.6.0")
    def can_reconcile(self, *, actor: Any) -> bool:
        """Whether the actor has something to reconcile: writes the account and reads the clinic's ledger (#231).

        Autorização: nenhuma além do contexto (só responde sobre o próprio ator).
        Erros: nenhum além do contrato.
        Efeitos: nenhum.
        """
        from . import reconciliation

        try:
            _account(actor, write=True)
            reconciliation.ledger_service().account_keys(actor=actor)
        except (NotFound, Forbidden, Unavailable):
            return False
        return True

    @service_method(read_only=True, since="0.6.0")
    def imported_until(self, *, actor: Any, ledger_account_id: UUID) -> date | None:
        """The last day covered by the statements imported for the ledger account; ``None`` before the first (#231).

        Autorização: leitura da conta de pagamento online e do livro.
        Erros: NotFound (conta ou conta do livro).
        Efeitos: nenhum.
        """
        from . import reconciliation

        return reconciliation.imported_until(actor, _account(actor), ledger_account_id=ledger_account_id)

    @service_method(read_only=True, since="0.6.0")
    def bank_period(self, *, actor: Any, start: date, end: date) -> tuple[BankPeriod, ...]:
        """The bank lines of the days ``start`` to ``end`` by ledger account: how many, and how many without a pair (#231).

        Only the accounts with a line in the period, the clinic's bank first; empty for who does not read
        the ledger.
        Autorização: leitura da conta de pagamento online e do livro.
        Erros: NotFound para conta ilegível; InvalidInput para período invertido ou de mais de um ano.
        Efeitos: nenhum.
        """
        from . import reconciliation

        return reconciliation.period_accounts(actor, _account(actor), start=start, end=end)

    @service_method(read_only=True, since="0.6.0")
    def bank_period_lines(self, *, actor: Any, start: date, end: date) -> tuple[PeriodLine, ...]:
        """The bank lines of the days ``start`` to ``end`` with the ledger entry of each pair, for the accountant (#231).

        Without the bank's text, which may name who paid.
        Autorização: leitura da conta de pagamento online e do livro.
        Erros: NotFound para conta ilegível; InvalidInput para período inválido ou com mais de 5.000 lançamentos.
        Efeitos: nenhum.
        """
        from . import reconciliation

        return reconciliation.period_lines(actor, _account(actor), start=start, end=end)

    @service_method(read_only=True, since="0.4.0")
    def open_bank_lines(self, *, actor: Any, ledger_account_id: UUID) -> tuple[BankLineInfo, ...]:
        """The bank lines still to reconcile, oldest first (at most 100), each with the ledger lines that may be its pair.

        A suggestion has the same amount on the right side (money in is a debit of the account), at
        most 3 days apart, the nearest first, and is not the pair of another line.
        Autorização: leitura da conta de pagamento online e do livro.
        Erros: NotFound (conta ou conta do livro).
        Efeitos: nenhum.
        """
        from . import reconciliation

        account = _account(actor)
        return reconciliation.open_lines(actor, account, ledger_account_id=ledger_account_id)

    @service_method(read_only=True, since="0.4.0")
    def decided_bank_lines(self, *, actor: Any, ledger_account_id: UUID) -> tuple[BankLineInfo, ...]:
        """The latest bank lines paired or set aside, newest decision first (at most 50).

        Autorização: leitura da conta de pagamento online e do livro.
        Erros: NotFound (conta ou conta do livro).
        Efeitos: nenhum.
        """
        from . import reconciliation

        account = _account(actor)
        return reconciliation.decided_lines(actor, account, ledger_account_id=ledger_account_id)

    @service_method(read_only=False, since="0.4.0")
    def confirm_bank_pair(
        self, *, actor: Any, line_id: UUID, ledger_line_id: UUID, expected_revision: int
    ) -> BankLineInfo:
        """Confirm the pair of a bank line: one of its suggestions, checked again against the ledger.

        Autorização: alteração da conta de pagamento online e leitura do livro.
        Erros: NotFound; Forbidden se só lê; InvalidInput para lançamento que não é sugestão;
        Conflict("stale_revision", "decided", "taken").
        Efeitos: grava o par (a linha e o lançamento do livro), quem decidiu e quando.
        """
        from . import reconciliation

        account = _account(actor, write=True)
        return reconciliation.confirm(
            actor, account, line_id=line_id, ledger_line_id=ledger_line_id, expected_revision=expected_revision
        )

    @service_method(read_only=False, since="0.4.0")
    def set_bank_line_aside(self, *, actor: Any, line_id: UUID, expected_revision: int) -> BankLineInfo:
        """Mark a bank line as without a pair in the ledger (a fee not posted yet, for example).

        Autorização: alteração da conta de pagamento online e leitura do livro.
        Erros: NotFound; Forbidden se só lê; Conflict("stale_revision", "decided").
        Efeitos: grava a decisão, quem decidiu e quando.
        """
        from . import reconciliation

        account = _account(actor, write=True)
        return reconciliation.set_aside(actor, account, line_id=line_id, expected_revision=expected_revision)

    @service_method(read_only=False, since="0.4.0")
    def reopen_bank_line(self, *, actor: Any, line_id: UUID, expected_revision: int) -> BankLineInfo:
        """Undo a pair or a setting aside: the line is open again, and its ledger line free.

        Autorização: alteração da conta de pagamento online e leitura do livro.
        Erros: NotFound; Forbidden se só lê; Conflict("stale_revision", "not_decided").
        Efeitos: reabre a linha; grava quem decidiu e quando.
        """
        from . import reconciliation

        account = _account(actor, write=True)
        return reconciliation.reopen(actor, account, line_id=line_id, expected_revision=expected_revision)

    # ------------------------------------------------------------------ terminal (#115)

    @service_method(read_only=False, since="0.4.0")
    def configure_terminals(
        self, *, actor: Any, terminals: tuple[TerminalInfo, ...], expected_revision: int
    ) -> AccountInfo:
        """The clinic's Mercado Pago Point terminals in PDV mode (at most 20): the id and a name.

        The id is the provider's (``NEWLAND_N950__<série>``, in Mercado Pago › Seu negócio ›
        Point); the terminal must be in PDV mode there. Charges already sent keep their terminal.
        Autorização: alteração da conta.
        Erros: NotFound; Forbidden se só lê; InvalidInput para id fora do formato, repetido, nome
        acima de 60 caracteres ou mais de 20; Conflict("stale_revision").
        Efeitos: grava a conta.
        """
        from .backends.mercadopago import TERMINAL_ID

        row = _account(actor, write=True)
        if not isinstance(terminals, tuple) or len(terminals) > 20:
            raise InvalidInput({"terminals": [gettext("Informe até 20 maquininhas.")]})
        seen: set[str] = set()
        values = []
        for item in terminals:
            if not isinstance(item, TerminalInfo) or not TERMINAL_ID.match(item.id or "") or item.id in seen:
                raise InvalidInput(
                    {"terminals": [gettext("Use o id da maquininha do Mercado Pago, como NEWLAND_N950__A1B2C3D4.")]}
                )
            if not isinstance(item.name, str) or len(item.name.strip()) > 60:
                raise InvalidInput({"terminals": [gettext("Use um nome de até 60 caracteres.")]})
            seen.add(item.id)
            values.append({"id": item.id, "name": item.name.strip()})
        _check_revision(row, expected_revision)
        row.terminals = values
        row.save(update_fields={"terminals"})
        return account_info(row, writable=True)

    @service_method(read_only=False, since="0.4.0")
    def charge_on_terminal(
        self,
        *,
        actor: Any,
        charge_id: UUID,
        terminal_id: str,
        card_type: str,
        installments: int,
        idempotency_key: str,
    ) -> TerminalChargeInfo:
        """Send the balance of a charge to one of the clinic's terminals; a job creates the provider's order.

        The patient has 15 minutes to pay on the terminal. Installments only on credit, up to the
        account's maximum, without interest for the patient.
        Autorização: alteração da conta e leitura da conta a receber.
        Erros: NotFound para conta ou conta a receber ilegível; Forbidden se só lê a conta;
        InvalidInput para maquininha, tipo ou parcelas inválidos; Conflict("not_open") para conta a
        receber que não está em aberto; Conflict("terminal_charge_exists") com outra cobrança viva na
        maquininha para a mesma conta a receber.
        Efeitos: grava a cobrança (enviando) e enfileira o job que cria a order no provedor. A mesma
        chave devolve a já criada.
        """
        from skeleton.service_api.jobs import JobService
        from skeleton.tenancy.context import current_context

        from . import terminals as flow

        account = _account(actor, write=True)
        key = _key(idempotency_key)
        terminal = next((item for item in account.terminals or () if item.get("id") == terminal_id), None)
        if terminal is None:
            raise InvalidInput({"terminal_id": [gettext("Escolha uma maquininha da clínica.")]})
        if card_type not in TerminalCharge.CardType.values:
            raise InvalidInput({"card_type": [gettext("Tipo de cartão desconhecido.")]})
        high = account.max_installments if card_type == TerminalCharge.CardType.CREDIT else 1
        count = _int(installments, "installments", 1, high)
        organization = current_context().organization_id
        sysid = uuid.uuid5(uuid.NAMESPACE_URL, f"med-online-payments:terminal:{organization}:{actor.pk}:{key}")
        existing = TerminalCharge.objects.filter(pk=sysid).first()
        if existing is not None:
            return terminal_charge_info(existing)
        charge = _charge(actor, charge_id)
        if charge.status not in ("open", "partially_paid") or charge.balance < 1:
            raise Conflict("not_open", gettext("Só uma conta em aberto vai para a maquininha."))
        if TerminalCharge.objects.select_for_update().filter(charge_id=charge.sysid, status__in=flow.LIVE).exists():
            raise Conflict(
                "terminal_charge_exists",
                gettext("A conta já está na maquininha. Cancele a cobrança antes de enviar outra."),
            )
        row = TerminalCharge(
            sysid=sysid,
            organization_id=organization,
            account=account,
            charge_id=charge.sysid,
            terminal_id=terminal["id"],
            terminal_name=str(terminal.get("name") or "")[:60],
            amount=charge.balance,
            card_type=card_type,
            installments=count,
            requested_by=actor.pk,
        )
        row.save()
        JobService().enqueue(
            actor=actor,
            job_type=flow.ORDER_JOB,
            payload=(("terminal_charge_id", str(row.pk)),),
            idempotency_key=f"terminal:{row.pk}",
        )
        return terminal_charge_info(row)

    @service_method(read_only=True, since="0.4.0")
    def terminal_charges_for_charge(self, *, actor: Any, charge_id: UUID) -> tuple[TerminalChargeInfo, ...]:
        """The charges sent to a terminal for a charge, newest first.

        Autorização: leitura da conta e da conta a receber.
        Erros: NotFound para conta ou conta a receber ilegível.
        Efeitos: nenhum.
        """
        from skeleton.access.policies import authorized_queryset

        account = _account(actor)
        charge = _charge(actor, charge_id)
        rows = authorized_queryset(TerminalCharge, user=actor, action="read").filter(
            account=account, charge_id=charge.sysid
        )
        return tuple(terminal_charge_info(row) for row in rows.order_by("-created_at", "sysid")[:20])

    @service_method(read_only=False, since="0.4.0")
    def cancel_terminal_charge(
        self, *, actor: Any, terminal_charge_id: UUID, expected_revision: int
    ) -> TerminalChargeInfo:
        """Stop a charge on the terminal: at once before the order exists, or by asking the provider.

        With the order already on the terminal, the cancellation is confirmed by the provider's
        notice; a payment the terminal still completes is registered: the patient paid.
        Autorização: alteração da conta e leitura da conta a receber.
        Erros: NotFound; Forbidden se só lê; Conflict("stale_revision"); Conflict("not_on_terminal") para
        cobrança paga, recusada, cancelada ou vencida.
        Efeitos: grava a cobrança como cancelada (ou cancelando) e enfileira o job que pede o
        cancelamento ao provedor.
        """
        from skeleton.access.policies import authorized_queryset
        from skeleton.service_api.jobs import JobService

        from . import terminals as flow

        account = _account(actor, write=True)
        row = (
            authorized_queryset(TerminalCharge, user=actor, action="read")
            .select_for_update()
            .filter(pk=as_uuid(terminal_charge_id, field="terminal_charge_id"), account=account)
            .first()
        )
        if row is None:
            raise NotFound()
        _charge(actor, row.charge_id)
        _check_revision(row, expected_revision)
        if row.status not in (TerminalCharge.Status.PENDING, TerminalCharge.Status.AT_TERMINAL):
            raise Conflict("not_on_terminal", gettext("Esta cobrança não está na maquininha."))
        if row.status == TerminalCharge.Status.PENDING or not row.provider_order_id:
            row.status, row.reason = TerminalCharge.Status.CANCELLED, "canceled_here"
            row.save(update_fields={"status", "reason"})
            return terminal_charge_info(row)
        row.status = TerminalCharge.Status.CANCELLING
        row.save(update_fields={"status"})
        JobService().enqueue(
            actor=actor,
            job_type=flow.CANCEL_JOB,
            payload=(("terminal_charge_id", str(row.pk)),),
            idempotency_key=f"terminal-cancel:{row.pk}:{row.revision}",
        )
        return terminal_charge_info(row)

    # ------------------------------------------------------------------ dunning (#130)

    @service_method(read_only=False, since="0.4.0")
    def configure_dunning(self, *, actor: Any, days: tuple[int, ...], expected_revision: int) -> AccountInfo:
        """The dunning scale: up to three steps, in days after the due date (1 to 90, increasing); empty turns it off.

        Each step sends the charge's payment link by the Mensagens app, with the step's template
        there. A daily job reads the overdue charges as this actor, so the scale reaches the charges
        the actor reads; setting it again moves it to the new actor.
        Autorização: alteração da conta.
        Erros: NotFound; Forbidden se só lê; InvalidInput para passos fora da regra;
        Conflict("stale_revision").
        Efeitos: grava a régua e enfileira a primeira leitura (agora); o aviso já enviado não se repete.
        """
        from . import dunning

        row = _account(actor, write=True)
        values = dunning.check_days(days)
        _check_revision(row, expected_revision)
        row.dunning_days = list(values)
        row.dunning_generation = uuid.uuid4() if values else None
        row.dunned_on = None
        row.save(update_fields={"dunning_days", "dunning_generation", "dunned_on"})
        if values:
            dunning.schedule(actor, row.dunning_generation, timezone.now())
        return account_info(row, writable=True)
