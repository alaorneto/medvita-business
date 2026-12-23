"""How the Repasse e rateio app plugs into Medvita Core: event consumers, registries and the charge's panel.

Consumers run in the system context of the event's organization, without an actor: they only keep
the facts of the events (a payment, a reversal, a use or a cost of an equipment) and never read
another app's data; the closing reads the charges as the manager who closes. The events of the
optional Equipamentos app are taken by a consumer of every event that accepts only theirs, so
nothing here imports that app and nothing breaks while it is not installed (#159).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from django.utils.translation import gettext, gettext_lazy

APP_LABEL = "med_payout"
BILL_DOMAIN = "med_payout.bill"
MEMBER_DOMAIN = "med_payout.member"
USED_EVENT = "med_equipment.equipment_used"
COST_EVENT = "med_equipment.cost_recorded"
EQUIPMENT_EVENTS = (USED_EVENT, COST_EVENT)


def _book() -> Any:
    from .models import PayoutBook

    return PayoutBook.objects.order_by("created_at").first()


def _uuid(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def _notice(envelope: Any, kind: str) -> None:
    from .models import PaymentNotice

    book = _book()
    data = dict(envelope.data)
    charge, amount = _uuid(data.get("charge")), data.get("amount")
    if book is None or charge is None or type(amount) is not int or amount <= 0:
        return
    if PaymentNotice.objects.filter(payment_id=envelope.record_sysid, kind=kind).exists():
        return
    PaymentNotice(
        organization_id=envelope.organization_id,
        book=book,
        payment_id=envelope.record_sysid,
        charge_id=charge,
        kind=kind,
        amount=amount,
        occurred_at=envelope.occurred_at,
    ).save()


def on_payment_registered(envelope: Any) -> None:
    """``med_finance.payment_registered``: keep the payment for the next closing; a repeated event changes nothing."""
    _notice(envelope, "payment")


def on_payment_reversed(envelope: Any) -> None:
    """``med_finance.payment_reversed``: keep the reversal, which falls in the closing of when it happened."""
    _notice(envelope, "reversal")


def accepts_equipment(event_type: Any) -> bool:
    return event_type.code in EQUIPMENT_EVENTS


def on_equipment_event(envelope: Any) -> None:
    """The Equipamentos app's use and cost: their ``sysid``, the equipment and its label, never the patient."""
    from .models import CostFact, UseFact

    book = _book()
    data = dict(envelope.data)
    equipment = _uuid(data.get("equipment"))
    if book is None or equipment is None:
        return
    label = str(data.get("label", ""))[:160]
    if envelope.event_type == USED_EVENT:
        if UseFact.objects.filter(use_id=envelope.record_sysid).exists():
            return
        quantity = data.get("quantity")
        try:
            used_at = datetime.fromisoformat(str(data.get("used_at", "")))
        except ValueError:
            used_at = envelope.occurred_at
        UseFact(
            organization_id=envelope.organization_id,
            book=book,
            use_id=envelope.record_sysid,
            equipment_id=equipment,
            label=label,
            appointment_id=_uuid(data.get("appointment")),
            professional_id=_uuid(data.get("professional")),
            quantity=quantity if type(quantity) is int and quantity > 0 else 1,
            used_at=used_at,
        ).save()
    elif envelope.event_type == COST_EVENT:
        if CostFact.objects.filter(cost_id=envelope.record_sysid).exists():
            return
        amount = data.get("amount")
        CostFact(
            organization_id=envelope.organization_id,
            book=book,
            cost_id=envelope.record_sysid,
            equipment_id=equipment,
            label=label,
            category=str(data.get("category", ""))[:60],
            amount=amount if type(amount) is int and amount > 0 else 0,
        ).save()


def setup_done(*, actor: Any) -> bool:
    from .service_api import PayoutService

    return PayoutService().is_set_up(actor=actor)


def charge_panel(*, actor: Any, charge_id: UUID, request: Any = None) -> dict[str, Any] | None:
    """Panel of the charge (#59): who takes what by the rules in force; only for who manages the sharing."""
    from skeleton.service_api import NotFound

    from .service_api import PayoutService

    try:
        lines = PayoutService().charge_split(actor=actor, charge_id=charge_id)
    except NotFound:
        return None
    if not lines:
        return None
    return {"lines": list(lines)}


# ------------------------------------------------------------------------------------ menu and home (#232)


def _book_use(actor: Any) -> str:
    """What the book is to the person, once per request: ``writes``, ``reads``, ``sets_up`` or empty."""
    from skeleton.service_api import NotFound, request_memo
    from skeleton.service_api.access import AccessService

    from .service_api import PayoutService

    def load() -> str:
        try:
            return "writes" if PayoutService().book(actor=actor).writable else "reads"
        except NotFound:
            return "sets_up" if "access.manage" in AccessService().capabilities(actor=actor) else ""

    return request_memo("med_payout.book_use", actor.pk, load)


def manages(*, actor: Any) -> bool:
    return bool(_book_use(actor))


def takes_part(*, actor: Any) -> bool:
    """ "Meu repasse" is for the professional: who has a statement or is in the sharing."""
    from .service_api import PayoutService

    return PayoutService().takes_part(actor=actor)


def closes(*, actor: Any, organization_id: Any = None) -> bool:
    return _book_use(actor) == "writes"


def home_rows(*, request: Any, actor: Any, organization_id: Any) -> dict[str, Any] | None:
    """ "Precisa de você": the bills of the last closing that were not created; counts only, never a name."""
    from django.urls import reverse
    from django.utils.translation import ngettext

    from .service_api import PayoutService

    found = PayoutService().refused_bills(actor=actor)
    if not found:
        return None
    count = len(found)
    title = ngettext(
        "%(count)d conta do repasse não foi criada", "%(count)d contas do repasse não foram criadas", count
    )
    return {
        "rows": [
            {
                "title": title % {"count": count},
                "detail": gettext("O fechamento diz o motivo e tenta de novo."),
                "icon": "billing",
                "tone": "warning",
                "action": {
                    "label": gettext("Ver fechamento"),
                    "url": reverse("med_payout:closing", args=(organization_id, found[0])),
                },
            }
        ]
    }


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        SlotContribution(
            slot="med_patients.home_pending",
            name="med_payout.home_payout",
            owner_app=APP_LABEL,
            label=gettext_lazy("Repasse"),
            order=410,
            visible=closes,
            context=home_rows,
            template="skeleton/web/components/action-list.html",
        ),
        SlotContribution(
            slot="med_finance.charge_panels",
            name="med_payout.split",
            owner_app=APP_LABEL,
            label=gettext("Repasse e rateio"),
            order=52,
            context=charge_panel,
            template="med_payout/_charge_panel.html",
        ),
    )


def register_all() -> None:
    """Called in ``ready()``: the consumers, the registries of Medvita Core and the charge's panel."""
    from applications.med_finance.service_api import BillOrigin, register_bill_origin
    from applications.med_patients.service_api import SetupStep, register_setup_step
    from skeleton.events.registry import register_consumer
    from skeleton.sequences.registry import SequenceSpec, register_sequence
    from skeleton.system.navigation_visibility import register_navigation_visibility
    from skeleton.system.slots import contribute
    from skeleton.web.vocabulary import register_status

    from .service_api import CLOSING_SEQUENCE

    register_consumer(
        "med_finance.payment_registered", "med_payout.notice_on_payment", on_payment_registered, owner_app=APP_LABEL
    )
    register_consumer(
        "med_finance.payment_reversed", "med_payout.notice_on_reversal", on_payment_reversed, owner_app=APP_LABEL
    )
    register_consumer(
        "*", "med_payout.equipment_facts", on_equipment_event, owner_app=APP_LABEL, accepts=accepts_equipment
    )
    register_sequence(SequenceSpec(key=CLOSING_SEQUENCE, period="none", template="RP{number:06d}", owner_app=APP_LABEL))
    register_bill_origin(BillOrigin(APP_LABEL, gettext_lazy("Repasse e rateio")))
    register_status(
        BILL_DOMAIN,
        {
            "paid": (gettext_lazy("Paga"), "success"),
            "open": (gettext_lazy("Em aberto"), "warning"),
            "refused": (gettext_lazy("Não criada"), "danger"),
            "cancelled": (gettext_lazy("Cancelada"), "neutral"),
            "unknown": (gettext_lazy("Criada"), "neutral"),
            "carried": (gettext_lazy("A compensar"), "warning"),
            "zero": (gettext_lazy("Sem conta"), "neutral"),
        },
    )
    register_status(
        MEMBER_DOMAIN,
        {
            "active": (gettext_lazy("Ativo"), "success"),
            "inactive": (gettext_lazy("Inativo"), "neutral"),
            "ended": (gettext_lazy("Encerrada"), "neutral"),
            "closed": (gettext_lazy("Fechado"), "success"),
        },
    )
    register_setup_step(
        SetupStep(
            "med_payout.book",
            gettext("Repasse e rateio"),
            "med_payout:setup",
            setup_done,
            62,
            description=gettext_lazy("Quanto cada profissional recebe, com a conta a pagar no fechamento."),
        )
    )
    register_navigation_visibility("med_payout:home", manages)
    register_navigation_visibility("med_payout:mine", takes_part)
    for item in contributions():
        contribute(item)
