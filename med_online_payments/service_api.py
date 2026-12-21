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
from datetime import datetime, timedelta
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
    as_utc,
    as_uuid,
    service_method,
)

from .models import PaymentAccount, PaymentLink, Prepayment

APP_LABEL = "med_online_payments"
ACCOUNT_TABLE = "med_online_payments.paymentaccount"
LINK_JOB = "med_online_payments.create_link"
LIVE = (PaymentLink.Status.PENDING, PaymentLink.Status.OPEN)

__all__ = ["AccountInfo", "LinkInfo", "OnlinePaymentsService", "PortalPrepayment"]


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
    """What the portal shows of a prepayment (#49): the time, the amount, the deadline and the provider's page."""

    sysid: UUID
    patient_id: UUID
    patient_name: str
    starts_at: datetime
    amount: int
    deadline: datetime
    url: str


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
    from skeleton.access.policies import authorized_queryset

    return authorized_queryset(PaymentAccount, user=actor, action="update").filter(pk=account.pk).exists()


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

    # ---------------------------------------------------------------- account

    @service_method(read_only=False, since="0.4.0")
    def setup(
        self,
        *,
        actor: Any,
        writer_group_ids: tuple[UUID, ...] = (),
        reader_group_ids: tuple[UUID, ...] = (),
        idempotency_key: str,
    ) -> AccountInfo:
        """Create the organization's account at Mercado Pago, share it with groups and open the desks to it.

        The desks the actor writes get the finance app's online account
        (``FinanceService.enable_online_payments``), so the payments confirmed by the provider settle
        there. The credentials are written apart, as app secrets.
        Autorização: a capacidade ``access.manage`` e ``create`` na tabela da conta (e, para os
        caixas, a alteração do caixa e a gestão do livro).
        Erros: Forbidden; InvalidInput para chave ou grupos inválidos; Conflict("already_set_up") se já
        existe uma conta criada com outra chave; Conflict("ledger_rejected") do financeiro.
        Efeitos: cria a conta, concede leitura (e alteração aos escritores) aos grupos e habilita os
        caixas. A mesma chave devolve a já criada.
        """
        from applications.med_finance.service_api import FinanceService
        from skeleton.access.policies import has_table_permission
        from skeleton.service_api.access import AccessService
        from skeleton.tenancy.context import current_context

        _key(idempotency_key)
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
            name=gettext("Mercado Pago"),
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
        they do not see. The bookings already made are kept as they are.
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
        if chosen - readable:
            raise InvalidInput({"schedule_ids": [gettext("Agenda desconhecida.")]})
        _check_revision(row, expected_revision)
        row.prepaid_schedules = sorted(str(value) for value in chosen)
        row.prepay_hours = hours
        row.save(update_fields={"prepaid_schedules", "prepay_hours"})
        return account_info(row, writable=True)

    @service_method(read_only=True, since="0.4.0", allow_external=True)
    def portal_prepayments(self, *, actor: Any) -> tuple[PortalPrepayment, ...]:
        """In the portal (#49): the appointments of the person's patients waiting for the prepayment, with the page.

        Only the ones whose link is open before the deadline; the soonest deadline first.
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
                link__status=PaymentLink.Status.OPEN,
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
                row.link.url,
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
